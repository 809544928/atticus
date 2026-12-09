"""异步 external skill LLM 校验调度（与 mcp_verify_service 同构）。

save 或 Pod 扫描触发 → redis 锁 → LLMTaskPool 投递 → 加载 OSS + agent.mcp_servers →
validate_skill_for_agent → 写回 verified/rejected；LLM 异常保留 verifying 等扫描重投。
"""

from __future__ import annotations

import logging
from typing import Any

from atticus.infra.agent_config_store import AgentConfigStore
from atticus.infra.llm_task_pool import PRIORITY_BACKGROUND_CHECK, get_task_pool
from atticus.infra.mcp_verify_lock import LOCK_TTL_SECONDS, release, try_acquire
from atticus.infra.oss_storage import read_external_skill
from atticus.infra.timezone import now_utc
from atticus.infra.trace_heartbeat import get_pod_id
from atticus.services.external_skill_llm_validator import (
    SkillValidationResult,
    validate_skill_for_agent,
)

logger = logging.getLogger(__name__)


_LOCK_PREFIX = "atticus:external_skill_verify_lock"

# 连续 N 次未预期异常后写 rejected，避免 LLM 永久畸形输出导致 verifying 死循环
_MAX_INTERNAL_ERROR_ATTEMPTS = 3


def _lock_key(agent_config_id: str, item_id: str, commit_sha: str) -> str:
    return f"{_LOCK_PREFIX}:{agent_config_id}:{item_id}:{commit_sha}"


# ── 调度入口 ──────────────────────────────────────────────────────────


async def schedule_skill_verify(
    agent_config_id: str,
    item_id: str,
    commit_sha: str,
) -> bool:
    """抢锁成功即投递到 llm_task_pool（非阻塞）；其他 Pod 持锁返回 False。"""
    if not agent_config_id or not item_id or not commit_sha:
        return False
    key = _lock_key(agent_config_id, item_id, commit_sha)
    pod_id = get_pod_id()
    acquired = await try_acquire(key, pod_id, ttl_sec=LOCK_TTL_SECONDS)
    if not acquired:
        logger.info(
            "external_skill_verify skipped: lock held (agent=%s item=%s sha=%s)",
            agent_config_id, item_id, commit_sha[:7],
        )
        return False

    trace_id = f"external_skill_verify:{agent_config_id}:{item_id}:{commit_sha[:7]}"
    try:
        await get_task_pool().submit(
            trace_id=trace_id,
            coro_factory=lambda: _run_verify(agent_config_id, item_id, commit_sha, key),
            priority=PRIORITY_BACKGROUND_CHECK,
        )
        return True
    except Exception:
        logger.exception("external_skill_verify submit failed, releasing lock")
        await release(key)
        return False


# ── 单次校验 ──────────────────────────────────────────────────────────


def _find_skill_entry(
    external_skills: list[Any], item_id: str, commit_sha: str
) -> dict[str, Any] | None:
    for item in external_skills or []:
        if not isinstance(item, dict):
            continue
        if item.get("item_id") == item_id and item.get("commit_sha") == commit_sha:
            return item
    return None


async def _run_verify(
    agent_config_id: str,
    item_id: str,
    commit_sha: str,
    lock: str,
) -> None:
    store = AgentConfigStore()
    try:
        doc = await store.get_config_by_id(agent_config_id)
        if not doc:
            logger.info(
                "external_skill_verify: config missing (id=%s), skip",
                agent_config_id,
            )
            return

        skill_entry = _find_skill_entry(
            doc.get("external_skills") or [], item_id, commit_sha
        )
        if skill_entry is None:
            # 调度返回前用户已移除该 skill
            logger.info(
                "external_skill_verify: skill missing (agent=%s item=%s sha=%s), skip",
                agent_config_id, item_id, commit_sha[:7],
            )
            return

        skill_md = read_external_skill(item_id, commit_sha)
        if skill_md is None:
            await _writeback_rejected(
                store, agent_config_id, item_id, commit_sha,
                reason="OSS 中找不到该版本的 SKILL.md（可能已被清理），请回到列表点击刷新。",
                issues=[{"type": "other", "evidence": "oss_miss"}],
                mcp_resolved=[],
                mcp_missing=[],
            )
            return

        skill_mcp_tools = [
            str(x) for x in (skill_entry.get("mcp_tools") or []) if isinstance(x, (str, int, float))
        ]
        result: SkillValidationResult = await validate_skill_for_agent(
            skill_md=skill_md,
            skill_mcp_tools=skill_mcp_tools,
            agent_mcp_servers=list(doc.get("mcp_servers") or []),
        )

        if result.passed:
            await _writeback_verified(
                store, agent_config_id, item_id, commit_sha,
                issues=result.content_issues,
                mcp_resolved=result.mcp_resolved,
            )
        else:
            reason_parts: list[str] = []
            if result.content_verdict == "reject" and result.content_reason:
                reason_parts.append(result.content_reason)
            if result.mcp_missing:
                reason_parts.append(
                    f"以下依赖 MCP 在当前 agent 中找不到提供方：{', '.join(result.mcp_missing)}"
                )
            reason = "；".join(reason_parts) or "LLM 校验未通过"
            await _writeback_rejected(
                store, agent_config_id, item_id, commit_sha,
                reason=reason,
                issues=result.content_issues,
                mcp_resolved=result.mcp_resolved,
                mcp_missing=result.mcp_missing,
            )

    except Exception as e:
        # 未预期异常计数累积；连续超过 _MAX_INTERNAL_ERROR_ATTEMPTS 次则写 rejected，
        # 避免 LLM 持续返回畸形输出导致 verifying 永远不收敛。
        attempts = 0
        try:
            attempts = int(skill_entry.get("verify_attempts") or 0) + 1 if skill_entry else 1
        except (TypeError, ValueError):
            attempts = 1
        if attempts >= _MAX_INTERNAL_ERROR_ATTEMPTS:
            logger.warning(
                "external_skill_verify rejected after %d internal errors "
                "agent=%s item=%s sha=%s last_error=%s",
                attempts, agent_config_id, item_id, commit_sha[:7], e,
                exc_info=True,
            )
            try:
                await _writeback_rejected(
                    store, agent_config_id, item_id, commit_sha,
                    reason=f"LLM 校验连续 {attempts} 次内部错误，已停止重试。点击刷新可重新校验。",
                    issues=[{"type": "other", "evidence": f"internal_error: {str(e)[:100]}"}],
                    mcp_resolved=[],
                    mcp_missing=[],
                )
            except Exception:
                logger.exception("external_skill_verify writeback rejected failed")
        else:
            logger.warning(
                "external_skill_verify internal_error agent=%s item=%s sha=%s attempts=%d: %s "
                "(state kept for startup rescheduling)",
                agent_config_id, item_id, commit_sha[:7], attempts, e, exc_info=True,
            )
            try:
                await store.update_external_skill_verification_fields(
                    agent_config_id, item_id, commit_sha,
                    {"verify_attempts": attempts},
                )
            except Exception:
                logger.exception("external_skill_verify update attempts failed")
    finally:
        await release(lock)


async def _writeback_verified(
    store: AgentConfigStore,
    agent_config_id: str,
    item_id: str,
    commit_sha: str,
    *,
    issues: list[dict],
    mcp_resolved: list[dict],
) -> None:
    await store.update_external_skill_verification_fields(
        agent_config_id, item_id, commit_sha,
        {
            "verification_status": "verified",
            "verification_reason": "",
            "verification_issues": issues or [],
            "mcp_resolved": mcp_resolved or [],
            "mcp_missing": [],
            "verified_at": now_utc(),
            "verify_attempts": 0,
        },
    )


async def _writeback_rejected(
    store: AgentConfigStore,
    agent_config_id: str,
    item_id: str,
    commit_sha: str,
    *,
    reason: str,
    issues: list[dict],
    mcp_resolved: list[dict],
    mcp_missing: list[str],
) -> None:
    await store.update_external_skill_verification_fields(
        agent_config_id, item_id, commit_sha,
        {
            "verification_status": "rejected",
            "verification_reason": reason[:500],
            "verification_issues": issues or [],
            "mcp_resolved": mcp_resolved or [],
            "mcp_missing": mcp_missing or [],
            "verified_at": now_utc(),
            "verify_attempts": 0,
        },
    )


# ── Pod 启动扫描 ──────────────────────────────────────────────────────


async def scan_pending_and_reschedule() -> int:
    """扫描所有活跃 agent_config 把 verifying 的 skill 重投。锁保证幂等。"""
    store = AgentConfigStore()
    try:
        docs = await store.list_configs_with_pending_external_skill()
    except Exception:
        logger.exception("external_skill scan_pending: list failed")
        return 0

    scheduled = 0
    for doc in docs:
        config_id = doc.get("_id") or doc.get("id")
        if not config_id:
            continue
        config_id = str(config_id)
        for entry in doc.get("external_skills") or []:
            if not isinstance(entry, dict):
                continue
            if entry.get("verification_status") != "verifying":
                continue
            item_id = entry.get("item_id")
            sha = entry.get("commit_sha")
            if not item_id or not sha:
                continue
            try:
                ok = await schedule_skill_verify(config_id, str(item_id), str(sha))
                if ok:
                    scheduled += 1
            except Exception:
                logger.exception(
                    "external_skill scan_pending: schedule failed (config=%s item=%s sha=%s)",
                    config_id, item_id, sha,
                )

    if scheduled:
        logger.info("external_skill scan_pending: scheduled %d task(s)", scheduled)
    else:
        logger.debug("external_skill scan_pending: nothing to schedule")
    return scheduled


__all__ = [
    "schedule_skill_verify",
    "scan_pending_and_reschedule",
]
