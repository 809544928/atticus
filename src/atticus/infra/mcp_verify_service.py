"""异步 MCP 去重校验调度服务。

调用路径：
  - 保存（create/update）时对 pending 的 MCP 调 ``schedule_mcp_verify``
  - 用户点"重新校验"时走同一路径
  - Pod 启动扫描残留 pending/verifying 幂等重投

原则：
  - 默认可用（fail-open）。只有 LLM 明确判定为 duplicate 才会 disabled_by_dedup。
  - 中间状态（pending/verifying/verify_failed）一律保持 MCP 可用。
  - **失败分两类**，落库状态不同：
      1. ``McpUnreachableError``（MCP server 本身不可达 / handshake 失败 / URL 非法 /
         list_tools 超时）→ 标记 ``verify_failed``，**不**自动重试，仅在用户保存或
         手动点"重新校验"时再跑。
      2. 其他异常（我们自己的 DB / LLM 超时报错 / 未预期 bug）→ **保持原 pending/
         verifying 中间态**，交由 Pod 重启时的 ``scan_pending_and_reschedule`` 自愈。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Iterable

from atticus.infra.agent_config_store import AgentConfigStore
from atticus.infra.builtin_capability import (
    ToolInfo,
    classify_mcp_tools,
    judge_mcp_duplicate,
)
from atticus.infra.llm_task_pool import PRIORITY_BACKGROUND_CHECK, get_task_pool
from atticus.infra.mcp_verify_lock import lock_key, release, try_acquire
from atticus.infra.timezone import now_utc
from atticus.infra.trace_heartbeat import get_pod_id
from atticus.business.parsers import (
    STATUS_DISABLED_BY_DEDUP,
    STATUS_PENDING,
    STATUS_VERIFIED_NO_DUPLICATE,
    STATUS_VERIFY_FAILED,
    STATUS_VERIFYING,
)

logger = logging.getLogger(__name__)

# list_tools 整体超时（含 MCP handshake）
_LIST_TOOLS_TIMEOUT_SEC = 15.0


class McpUnreachableError(Exception):
    """MCP server 本身不可达（URL 非法 / 网络失败 / handshake 超时 / tool 列举异常）。

    与"我们自己的 DB 或 LLM 异常"在语义上区分开：前者标记 ``verify_failed`` 交给用户，
    后者不动 DB 中间态由 startup scan 自愈。
    """


# ── 调度入口 ──────────────────────────────────────────────────────────

async def schedule_mcp_verify(
    agent_config_id: str,
    mcp_name: str,
) -> None:
    """抢锁成功即投递到 llm_task_pool（非阻塞）。锁被占则跳过。"""
    if not agent_config_id or not mcp_name:
        return
    key = lock_key(agent_config_id, mcp_name)
    pod_id = get_pod_id()
    acquired = await try_acquire(key, pod_id)
    if not acquired:
        logger.info(
            "mcp_verify skipped: another Pod holds the lock (agent_config_id=%s mcp=%s)",
            agent_config_id, mcp_name,
        )
        return

    trace_id = f"mcp_verify:{agent_config_id}:{mcp_name}"
    try:
        await get_task_pool().submit(
            trace_id=trace_id,
            coro_factory=lambda: _run_verify(agent_config_id, mcp_name, key),
            priority=PRIORITY_BACKGROUND_CHECK,
        )
    except Exception:
        logger.exception("mcp_verify submit failed, releasing lock")
        await release(key)


# ── 单次校验 ──────────────────────────────────────────────────────────

async def _run_verify(
    agent_config_id: str,
    mcp_name: str,
    key: str,
) -> None:
    store = AgentConfigStore()
    try:
        doc = await store.get_config_by_id(agent_config_id)
        if not doc:
            logger.info("mcp_verify: config missing, skip (id=%s)", agent_config_id)
            return

        mcp_entry = _find_mcp_entry(doc.get("mcp_servers") or [], mcp_name)
        if mcp_entry is None:
            logger.info("mcp_verify: mcp missing, skip (id=%s name=%s)", agent_config_id, mcp_name)
            return

        await store.update_mcp_verification_fields(
            agent_config_id,
            mcp_name,
            {"verification_status": STATUS_VERIFYING, "verify_error": None},
        )

        tools = await _list_mcp_tools(mcp_entry)
        if not tools:
            # 没有 tool → 没什么可判定的；视为"不重复"让 MCP 正常可用
            await _writeback(
                store, agent_config_id, mcp_name,
                status=STATUS_VERIFIED_NO_DUPLICATE,
                tool_classifications=[],
                disabled_reason=None,
                llm_verdict="no tools exposed",
                verify_error=None,
            )
            return

        classifications = await classify_mcp_tools(tools)
        verdict = await judge_mcp_duplicate(mcp_name, tools, classifications)

        if verdict.duplicate:
            await _writeback(
                store, agent_config_id, mcp_name,
                status=STATUS_DISABLED_BY_DEDUP,
                tool_classifications=[c.model_dump() for c in classifications],
                disabled_reason=verdict.reason,
                llm_verdict=verdict.reason,
                verify_error=None,
            )
            logger.info(
                "mcp_dedup disabled agent=%s mcp=%s", doc.get("agent_name"), mcp_name,
            )
        else:
            await _writeback(
                store, agent_config_id, mcp_name,
                status=STATUS_VERIFIED_NO_DUPLICATE,
                tool_classifications=[c.model_dump() for c in classifications],
                disabled_reason=None,
                llm_verdict=verdict.reason,
                verify_error=None,
            )

    except McpUnreachableError as e:
        # MCP 本身不可达 → 标记 verify_failed（用户可在前端手动重试，startup scan 不拾起）
        logger.warning(
            "mcp_unreachable agent_config_id=%s mcp=%s: %s",
            agent_config_id, mcp_name, e,
        )
        try:
            await store.update_mcp_verification_fields(
                agent_config_id,
                mcp_name,
                {
                    "verification_status": STATUS_VERIFY_FAILED,
                    "verify_error": str(e)[:500],
                    "verified_at": now_utc(),
                },
            )
        except Exception:
            logger.exception("mcp_verify: failed to write verify_failed status")
    except Exception as e:
        # 我们自己的 DB / LLM / 未预期异常 → 保留 pending/verifying 中间态，
        # 让下次 Pod 启动时的 scan_pending_and_reschedule 自动重投。
        logger.warning(
            "mcp_verify internal_error agent_config_id=%s mcp=%s: %s "
            "(state kept for startup rescheduling)",
            agent_config_id, mcp_name, e, exc_info=True,
        )
    finally:
        await release(key)


async def _list_mcp_tools(mcp_entry: dict[str, Any]) -> list[ToolInfo]:
    """用 MultiServerMCPClient 列出 tool。

    连接 / 列表相关的任何异常都归为 :class:`McpUnreachableError`（见模块 docstring 的
    失败分类原则），由上层写入 ``verify_failed``。
    """
    from langchain_mcp_adapters.client import MultiServerMCPClient

    from atticus.business.parsers import parse_mcp_server_config
    from atticus.tools.mcp_client import _build_mcp_client_config

    try:
        cfg = parse_mcp_server_config(mcp_entry)
        configs = _build_mcp_client_config([cfg])
    except Exception as e:
        raise McpUnreachableError(f"invalid MCP config: {e}") from e

    if not configs:
        return []

    async def _inner() -> list[ToolInfo]:
        client = MultiServerMCPClient(configs)
        try:
            tools = list(await client.get_tools())
        finally:
            close = getattr(client, "aclose", None)
            if callable(close):
                try:
                    await close()
                except Exception:
                    pass
        out: list[ToolInfo] = []
        for t in tools:
            name = getattr(t, "name", "") or ""
            desc = getattr(t, "description", "") or ""
            if name:
                out.append(ToolInfo(name=str(name), description=str(desc)))
        return out

    try:
        return await asyncio.wait_for(_inner(), timeout=_LIST_TOOLS_TIMEOUT_SEC)
    except asyncio.TimeoutError as e:
        raise McpUnreachableError(
            f"MCP list_tools timeout after {_LIST_TOOLS_TIMEOUT_SEC}s"
        ) from e
    except Exception as e:
        raise McpUnreachableError(f"MCP list_tools failed: {e}") from e


async def _writeback(
    store: AgentConfigStore,
    agent_config_id: str,
    mcp_name: str,
    *,
    status: str,
    tool_classifications: list[dict[str, Any]],
    disabled_reason: str | None,
    llm_verdict: str | None,
    verify_error: str | None,
) -> None:
    fields: dict[str, Any] = {
        "verification_status": status,
        "tool_classifications": tool_classifications,
        "disabled_reason": disabled_reason,
        "llm_verdict": llm_verdict,
        "verify_error": verify_error,
        "verified_at": now_utc(),
    }
    await store.update_mcp_verification_fields(agent_config_id, mcp_name, fields)


def _find_mcp_entry(mcp_servers: Iterable[Any], mcp_name: str) -> dict[str, Any] | None:
    for item in mcp_servers or []:
        if isinstance(item, dict) and item.get("name") == mcp_name:
            return item
    return None


# ── Pod 启动扫描 ──────────────────────────────────────────────────────

async def scan_pending_and_reschedule() -> None:
    """扫描所有活跃配置中需要（再）校验的 MCP，幂等重投调度。

    覆盖三类条目：
    - ``pending`` / ``verifying``：正常调度路径上的中间态（verifying 可能是上次
      Pod 崩溃遗留，交由抢锁决定是否接管）。
    - ``verification_status`` 为 ``None`` 或字段缺失：功能上线前的历史 MCP 数据
      一次性补校验，之后进入 pending → 正常流转。

    依赖 Redis 锁保证幂等：若当前有 Pod 在跑，这边抢锁失败直接跳过。
    """
    store = AgentConfigStore()
    try:
        docs = await store.list_configs_with_pending_mcp()
    except Exception:
        logger.exception("scan_pending_and_reschedule: list failed")
        return

    _SCANNABLE_STATUSES = (STATUS_PENDING, STATUS_VERIFYING, None)

    scheduled = 0
    for doc in docs:
        config_id = doc.get("_id") or doc.get("id")
        if not config_id:
            continue
        config_id = str(config_id)
        for entry in doc.get("mcp_servers") or []:
            if not isinstance(entry, dict):
                continue
            # 跳过嵌套 mcpServers dict 这种非 flat 条目
            if "mcpServers" in entry and isinstance(entry.get("mcpServers"), dict):
                continue
            name = entry.get("name")
            if not name:
                continue
            if entry.get("verification_status") not in _SCANNABLE_STATUSES:
                continue
            try:
                await schedule_mcp_verify(config_id, name)
                scheduled += 1
            except Exception:
                logger.exception(
                    "scan_pending_and_reschedule: schedule failed id=%s mcp=%s",
                    config_id, name,
                )

    if scheduled:
        logger.info("scan_pending_and_reschedule: scheduled %d mcp verification task(s)", scheduled)
    else:
        logger.debug("scan_pending_and_reschedule: nothing to schedule")


__all__ = [
    "schedule_mcp_verify",
    "scan_pending_and_reschedule",
    "McpUnreachableError",
]
