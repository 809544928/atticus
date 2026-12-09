"""API routes for agent_config CRUD (unified system + custom agents)."""

import asyncio
import json
import logging
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from atticus.business.parsers import STATUS_PENDING
from atticus.infra.agent_config_store import AgentConfigStore
from atticus.infra.auth import CurrentUser, get_current_user
from atticus.infra.business_lines import (
    BusinessLineValidationError,
    TagValidationError,
    validate_business_line,
    validate_tags,
)
from atticus.infra.builtin_mcp import (
    BUILTIN_MCP_REGISTRY,
    check_builtin_mcp_conflict,
    is_builtin_mcp_available,
)
from atticus.infra.business_lines import (
    BusinessLineValidationError,
    TagValidationError,
    validate_business_line,
    validate_tags,
)
from atticus.infra.config import get_config_value
from atticus.infra.mcp_verify_service import schedule_mcp_verify
from atticus.models.common_schemas import BizCode, StatusInfo
from atticus.models.response_schemas import (
    AgentConfigBody,
    AgentConfigCreateUpdateResponse,
    AgentConfigValidateBody,
    AgentConfigValidateResponse,
    AgentConfigValidationIssue,
    AgentTypesBody,
    AgentTypesResponse,
    BuiltinMCPsBody,
    BuiltinMCPsResponse,
    DeleteAgentConfigBody,
    DeleteAgentConfigResponse,
    ListAgentConfigsBody,
    ListAgentConfigsResponse,
    ReverifyMCPBody,
    ReverifyMCPResponse,
    SingleAgentConfigBody,
    SingleAgentConfigResponse,
    SystemEditorsBody,
    SystemEditorsResponse,
)
from atticus.models.schemas import (
    AgentConfigCreate,
    AgentConfigResponse,
    AgentConfigUpdate,
    BuiltinMCPItem,
    DataSourceConfig,
    DisabledMCPInfo,
    ExternalSkillRef,
)
from atticus.services.external_skill_diff import sync_external_skills_diff
from atticus.services.external_skill_verify_service import schedule_skill_verify

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/atticus/agent/config", tags=["agent-config"])

AGENT_RUN_PREFIX = "/atticus/agent"


def _ensure_db(store: AgentConfigStore) -> None:
    if store.db is None:
        raise HTTPException(status_code=503, detail="MongoDB not configured")


def _get_system_editor_ids() -> list[str]:
    raw = get_config_value("agent_config_system_editors", "[]")
    if isinstance(raw, list):
        return [str(x) for x in raw]
    if isinstance(raw, str):
        try:
            arr = json.loads(raw)
            return [str(x) for x in arr] if isinstance(arr, list) else []
        except json.JSONDecodeError:
            return []
    return []


def _employee_id(user: CurrentUser) -> str:
    """工号，用于与配置中心 system editors 列表匹配。"""
    return (user.employee_number or "").strip()


def _audit_actor_mail(user: CurrentUser) -> str:
    """写入 Mongo 的 created_by / updated_by，使用邮箱。"""
    return (user.mail or "").strip()


def _can_edit_system(employee_id: str | None) -> bool:
    if not employee_id:
        return False
    return employee_id in _get_system_editor_ids()


def _effective_operators(doc: dict) -> list[str]:
    """Return operators list with created_by always included."""
    operators = list(doc.get("operators") or [])
    created_by = (doc.get("created_by") or "").strip()
    if created_by and created_by not in operators:
        operators.append(created_by)
    return operators


def _can_operate(doc: dict, user_mail: str, employee_id: str | None = None) -> bool:
    """Check if user can operate on this agent config.

    - system_editors can always operate on any agent.
    - created_by is always treated as an operator.
    """
    if employee_id and _can_edit_system(employee_id):
        return True
    return user_mail in _effective_operators(doc)


def _normalize_table(t: Any) -> dict[str, Any] | None:
    if not isinstance(t, dict):
        return None
    name = t.get("name")
    if not name:
        return None
    out: dict[str, Any] = {
        "name": name,
        "description": t.get("description") or t.get("desc", ""),
        "columns": t.get("columns") if isinstance(t.get("columns"), list) else [],
    }
    db = t.get("database")
    if db is not None:
        out["database"] = db if isinstance(db, str) else str(db)
    rp = (
        t.get("retention_policy")
        if t.get("retention_policy") is not None
        else t.get("retentionPolicy")
    )
    if rp is not None:
        out["retention_policy"] = rp if isinstance(rp, str) else str(rp)
    return out


def _normalize_metrics_sources(raw: Any) -> list[dict]:
    if not isinstance(raw, list):
        return []
    result = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = item.get("name") or item.get("dataSourceName")
        dtype = item.get("type") or item.get("dbType")
        if not name or not dtype:
            continue
        normalized: dict[str, Any] = {
            "name": name,
            "type": dtype,
            "description": item.get("description") or item.get("desc", ""),
        }
        if "tables" in item and isinstance(item["tables"], list):
            normalized["tables"] = [t for t in (_normalize_table(x) for x in item["tables"]) if t]
        if "metrics" in item:
            normalized["metrics"] = item["metrics"]
        result.append(normalized)
    return result


def _ensure_mcp_list(raw: Any) -> list:
    """确保 mcp_servers 为 list 以便 Mongo 存储，不解析内容。"""
    if raw is None:
        return []
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        return [raw]
    return []


_VERIFICATION_PRESERVED_FIELDS = (
    "verification_status",
    "verified_at",
    "disabled_reason",
    "tool_classifications",
    "llm_verdict",
    "verify_error",
)

# 用于判断 MCP 是否"完全没变"的关键连接字段；只要这些字段都相同，就认为
# 校验结果仍然可信，无需重跑 LLM。name 不参与（重命名不改变能力）。
_MCP_IDENTITY_FIELDS = ("url", "type", "command", "args", "env", "headers")

# 只有以下终态可以继承；中间态和失败态都强制重跑
_INHERITABLE_STATUSES = frozenset(
    {
        "verified_no_duplicate",
        "disabled_by_dedup",
    }
)


def _mcp_identity_snapshot(item: dict[str, Any]) -> dict[str, Any]:
    """取出用于"是否变更"对比的关键字段子集。"""
    return {k: item.get(k) for k in _MCP_IDENTITY_FIELDS if item.get(k) is not None}


def _apply_verification_metadata(
    new_list: list[Any],
    existing_list: list[Any] | None = None,
) -> tuple[list[Any], list[str]]:
    """为入库前的 mcp_servers 补齐校验相关字段，返回 (新列表, 需异步校验的 mcp name 列表)。

    策略：
    - 若 existing_list 中存在同 name 条目，且关键连接字段（url/type/command/args/env/headers）
      完全一致，且原有 verification_status 属于终态（verified_no_duplicate / disabled_by_dedup）
      → **继承**原有校验结果，不重跑。
    - 其他情况（新增、关键字段变化、原状态为失败/中间态、删除后加回）→ 清空历史结果 +
      置 pending，加入 pending_names，异步重新跑 LLM。
    - 嵌套 mcpServers dict / 无 name 条目 → 原样放行，不参与校验流程。
    """
    existing_by_name: dict[str, dict[str, Any]] = {}
    for item in existing_list or []:
        if isinstance(item, dict) and item.get("name"):
            existing_by_name[item["name"]] = item

    pending_names: list[str] = []
    out: list[Any] = []
    for item in new_list:
        if not isinstance(item, dict) or not item.get("name"):
            out.append(item)
            continue
        if "mcpServers" in item and isinstance(item.get("mcpServers"), dict):
            out.append(item)
            continue

        name = item["name"]
        prev = existing_by_name.get(name)
        inherit = (
            prev is not None
            and _mcp_identity_snapshot(prev) == _mcp_identity_snapshot(item)
            and prev.get("verification_status") in _INHERITABLE_STATUSES
        )

        merged = {k: v for k, v in item.items() if k not in _VERIFICATION_PRESERVED_FIELDS}
        if inherit:
            for k in _VERIFICATION_PRESERVED_FIELDS:
                if k in prev:  # type: ignore[operator]
                    merged[k] = prev[k]  # type: ignore[index]
        else:
            merged["verification_status"] = STATUS_PENDING
            merged["verified_at"] = None
            merged["disabled_reason"] = None
            merged["tool_classifications"] = None
            merged["llm_verdict"] = None
            merged["verify_error"] = None
            pending_names.append(name)
        out.append(merged)

    return out, pending_names


def _extract_mcp_name_set(raw: Any) -> set[str]:
    """从 agent_config.mcp_servers 抽出 name 集合（用于 skill 重校 diff 比对）。"""
    out: set[str] = set()
    if not isinstance(raw, list):
        return out
    for item in raw:
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            n = item["name"].strip()
            if n:
                out.add(n)
    return out


def _compute_skill_verify_targets(
    *,
    new_skills: list[dict],
    old_skills: list[dict] | None,
    old_mcp_names: set[str],
    new_mcp_names: set[str],
) -> list[tuple[str, str]]:
    """决定哪些 skill 需要重投 LLM 校验，并在 new_skills 上原地把命中条目状态重置为 verifying。

    规则（diff-aware）：
    1. mcp_servers 集合（按 name）变化 → 重校 new_skills 全部条目
    2. 否则仅重校：
       - 新增的 (item_id, sha)（old 中没有）
       - 同 item_id 但 sha 变化的
       - 任何当前已是 verifying 的（让历史中间态也借机重投）
    3. 其它条目（本次没动、agent.mcp_servers 也没动）保留原状态。

    Returns:
        [(item_id, commit_sha)] ─ 调用方逐个投递 ``schedule_skill_verify``。
    """
    # old_index: (item_id, sha) → 完整 old entry，用于继承校验态字段
    # （因为 _normalize_external_skills 已剥离客户端 payload 里的 verification_*）
    old_index: dict[tuple[str, str], dict] = {
        (str(s["item_id"]), str(s["commit_sha"])): s
        for s in (old_skills or [])
        if isinstance(s, dict) and s.get("item_id") and s.get("commit_sha")
    }
    mcp_changed = old_mcp_names != new_mcp_names
    inherit_keys = (
        "verification_status",
        "verification_reason",
        "verification_issues",
        "mcp_resolved",
        "mcp_missing",
        "verified_at",
    )

    targets: list[tuple[str, str]] = []
    for entry in new_skills:
        if not isinstance(entry, dict):
            continue
        iid = entry.get("item_id")
        sha = entry.get("commit_sha")
        if not iid or not sha:
            continue
        key = (str(iid), str(sha))
        old_entry = old_index.get(key)
        # 重校条件：mcp_set 变 / 新增 (item_id, sha) / 旧条目还在 verifying
        if mcp_changed or old_entry is None or old_entry.get("verification_status") == "verifying":
            entry["verification_status"] = "verifying"
            entry["verification_reason"] = ""
            entry["verification_issues"] = []
            entry["mcp_resolved"] = []
            entry["mcp_missing"] = []
            entry["verified_at"] = None
            entry["verify_attempts"] = 0
            targets.append(key)
        else:
            # 未变化条目：从 old_entry 继承校验态字段（防止客户端伪造 verified 绕过校验）
            for k in inherit_keys:
                if k in old_entry:
                    entry[k] = old_entry[k]
    return targets


def _fire_skill_schedule(agent_config_id: str, targets: list[tuple[str, str]]) -> None:
    """对每个 (item_id, sha) fire-and-forget 投递异步校验。"""
    for item_id, sha in targets:
        asyncio.create_task(schedule_skill_verify(agent_config_id, item_id, sha))


def _fire_schedule(agent_config_id: str, pending_names: list[str]) -> None:
    """对新 pending 的 MCP fire-and-forget 投递异步校验；不阻塞响应。

    ``asyncio.create_task`` 仅在 event loop 已关闭时会抛 ``RuntimeError``，
    而本函数总是由 route handler 在运行中的 loop 内同步调用，不需要兜底。
    ``schedule_mcp_verify`` 内部对抢锁/提交过程自带 try/except。
    """
    for name in pending_names:
        asyncio.create_task(schedule_mcp_verify(agent_config_id, name))


def _sanitize_mcp_for_response(
    mcp_list: list[Any],
) -> tuple[list[Any], list[DisabledMCPInfo]]:
    """剥离 mcp_servers 条目中的内部校验元数据，并单独抽出失效 MCP 清单。

    - 仅对 flat dict 条目（有 name 的）处理；非 dict / 嵌套 mcpServers 条目原样返回。
    - 返回 (clean_mcp_servers, disabled_mcps_info)，前者是回显给用户的原始输入，
      后者仅包含 verification_status == 'disabled_by_dedup' 的条目，供前端渲染失效提示。
    """
    clean: list[Any] = []
    disabled: list[DisabledMCPInfo] = []
    for item in mcp_list:
        if not isinstance(item, dict):
            clean.append(item)
            continue
        status = item.get("verification_status")
        if status == "disabled_by_dedup":
            disabled.append(
                DisabledMCPInfo(
                    mcp_name=str(item.get("name") or ""),
                    disabled_reason=str(item.get("disabled_reason") or ""),
                    verified_at=item.get("verified_at"),
                )
            )
        cleaned = {k: v for k, v in item.items() if k not in _VERIFICATION_PRESERVED_FIELDS}
        clean.append(cleaned)
    return clean, disabled


_SKILL_VERIFICATION_FIELDS = (
    "verification_status",
    "verification_reason",
    "verification_issues",
    "mcp_resolved",
    "mcp_missing",
    "verified_at",
)


def _normalize_external_skills(
    raw: Any,
    *,
    preserve_verification: bool = False,
) -> list[dict]:
    """确保 external_skills 是约定形态。

    校验态字段（verification_status / verification_reason / verification_issues /
    mcp_resolved / mcp_missing / verified_at）由后端 LLM 校验流程独占写入，**绝不**
    透传客户端 payload，避免前端伪造 verification_status="verified" 绕过 LLM 校验。
    保留这些字段需走 _compute_skill_verify_targets 的"未变化条目继承旧状态"分支。

    `preserve_verification=True` 仅供读路径（_doc_to_response）调用——此时数据来自
    MongoDB，是后端自己写入的可信值，需要回传给前端展示真实校验状态。
    """
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        item_id = item.get("item_id")
        sha = item.get("commit_sha")
        if not item_id or not sha:
            continue
        entry: dict[str, Any] = {
            "item_id": str(item_id),
            "commit_sha": str(sha),
            "name": str(item.get("name") or ""),
            "description": str(item.get("description") or ""),
            "mcp_servers_snapshot": [
                str(x)
                for x in (item.get("mcp_servers_snapshot") or [])
                if isinstance(x, (str, int, float))
            ],
        }
        if isinstance(item.get("mcp_tools"), list):
            entry["mcp_tools"] = [
                str(x) for x in item["mcp_tools"] if isinstance(x, (str, int, float))
            ]
        if item.get("body_size") is not None:
            try:
                entry["body_size"] = int(item["body_size"])
            except (TypeError, ValueError):
                pass
        if preserve_verification:
            for k in _SKILL_VERIFICATION_FIELDS:
                if k in item:
                    entry[k] = item[k]
        out.append(entry)
    return out


def _doc_to_response(doc: dict) -> AgentConfigResponse:
    from atticus.infra.builtin_mcp import filter_builtin_mcp_dicts

    agent_name = doc.get("agent_name") or ""
    copy_path = f"{AGENT_RUN_PREFIX}/{agent_name}/run" if agent_name else ""
    metrics = doc.get("metrics_sources") or []
    mcp = filter_builtin_mcp_dicts(doc.get("mcp_servers") or [])
    clean_mcp, disabled_mcps = _sanitize_mcp_for_response(mcp)
    external_skills_raw = _normalize_external_skills(
        doc.get("external_skills") or [],
        preserve_verification=True,
    )
    external_skills = [ExternalSkillRef(**s) for s in external_skills_raw]
    doc_id = doc.get("_id") or doc.get("id")
    return AgentConfigResponse(
        id=str(doc_id) if doc_id else None,
        agent_name=agent_name,
        agent_type=doc.get("agent_type", "custom"),
        description=doc.get("description", ""),
        feishu_root_link=doc.get("feishu_root_link"),
        metrics_sources=[DataSourceConfig(**s) for s in metrics if s.get("name") and s.get("type")],
        mcp_servers=clean_mcp,
        external_skills=external_skills,
        disabled_mcps=disabled_mcps,
        prompt=doc.get("prompt"),
        operators=_effective_operators(doc),
        business_line=doc.get("business_line"),
        tags=doc.get("tags") or [],
        created_at=doc.get("created_at"),
        updated_at=doc.get("updated_at"),
        created_by=doc.get("created_by"),
        updated_by=doc.get("updated_by"),
        copyPath=copy_path,
    )


# ---------- Meta endpoints ----------


@router.get("/types", response_model=AgentTypesResponse)
async def list_agent_types() -> AgentTypesResponse:
    """Return available agent types: system, custom."""
    return AgentTypesResponse(
        status=StatusInfo.success(),
        body=AgentTypesBody(agentTypes=["system", "custom"]),
    )


@router.get("/system-editors", response_model=SystemEditorsResponse)
async def list_system_editors() -> SystemEditorsResponse:
    """Return employee numbers (工号) who can create/edit system-type agents (from config center)."""
    ids = _get_system_editor_ids()
    return SystemEditorsResponse(
        status=StatusInfo.success(),
        body=SystemEditorsBody(userIds=ids),
    )


@router.get("/builtin-mcps", response_model=BuiltinMCPsResponse)
async def list_builtin_mcps() -> BuiltinMCPsResponse:
    """返回系统内置的 MCP 列表，前端用于展示只读项和冲突校验。"""
    items: list[BuiltinMCPItem] = []
    for defn in BUILTIN_MCP_REGISTRY:
        items.append(
            BuiltinMCPItem(
                name=defn.name,
                description=defn.description,
                url_base_path=defn.url_base_path,
                enabled=is_builtin_mcp_available(defn),
            )
        )
    return BuiltinMCPsResponse(
        status=StatusInfo.success(),
        body=BuiltinMCPsBody(items=items),
    )


# ---------- SOP config query (rag /sop 命令消费；无鉴权) ----------


class SopConfigBody(BaseModel):
    """rag /sop 命令返回体。

    - ``enabled``：agent 是否已配置飞书 SOP 存放目录（即 ``feishu_root_link`` 非空）。
    - ``hint``：``enabled=false`` 时给用户看的引导文案；``enabled=true`` 时保持 null，
      rag 侧走自己的默认目录提示文案。
    """

    enabled: bool = False
    hint: Optional[str] = None


class SopConfigResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[SopConfigBody] = None


@router.get(
    "/{agent_name}/sop",
    response_model=SopConfigResponse,
    summary="查询指定 agent 是否配置了飞书 SOP 链接（无鉴权，供 rag 企微机器人 /sop 命令使用）",
)
async def get_agent_sop_config(agent_name: str) -> SopConfigResponse:
    """Read-only：判断 agent 是否已配置 ``feishu_root_link``（即 SOP 存放目录）。

    对齐 rag 侧 ``AtticusAdminClient.querySopConfig`` 的解析契约：
    - 顶层 ``status.code=0`` 表示查询成功；
    - ``body.enabled=true``：agent 已配置飞书目录，rag 可进入多轮 SOP 建文档流程；
    - ``body.enabled=false``：未配置或 agent 不存在，rag 直接把 ``body.hint`` 展示给用户。

    刻意不加鉴权：本接口仅返回"配没配 + 引导文案"，不返回 ``feishu_root_link`` 本身，
    也不涉及任何写操作，暴露面可控；rag 侧调用时也不需要携带 chat service token。
    """
    name = (agent_name or "").strip()
    if not name:
        return SopConfigResponse(
            status=StatusInfo.error("agent_name is required", BizCode.PARAM_ERROR),
        )

    store = AgentConfigStore()
    if store.db is None:
        return SopConfigResponse(
            status=StatusInfo.error(
                "Atticus MongoDB 未配置，无法查询 SOP 状态",
                BizCode.INTERNAL_ERROR,
            ),
        )

    try:
        config = await store.get_config(name)
    except Exception:  # noqa: BLE001 — 收敛底层异常为业务错误码，避免 rag 侧看到 5xx
        # 完整错误信息由 logger.exception 落到日志（含 stack trace）；
        # 响应体只保留固定文案，避免把 MongoDB 连接串 / 内部路径等敏感
        # 基础设施信息通过 detail 泄露给调用方。
        logger.exception("get_agent_sop_config failed: agent=%s", name)
        return SopConfigResponse(
            status=StatusInfo.error("SOP 查询失败，请稍后重试", BizCode.INTERNAL_ERROR),
        )

    if not config:
        return SopConfigResponse(
            status=StatusInfo.success(),
            body=SopConfigBody(
                enabled=False,
                hint=(f"Atticus 侧未找到 agent '{name}'，请确认企微机器人绑定的 agent 是否存在"),
            ),
        )

    feishu_root_link = str(config.get("feishu_root_link") or "").strip()
    if not feishu_root_link:
        return SopConfigResponse(
            status=StatusInfo.success(),
            body=SopConfigBody(
                enabled=False,
                hint=(
                    f"Agent '{name}' 尚未在 Atticus 后台配置飞书 SOP 链接，"
                    "请到 Atticus agent 配置里补充 feishu_root_link 后重试"
                ),
            ),
        )

    return SopConfigResponse(
        status=StatusInfo.success(),
        body=SopConfigBody(enabled=True, hint=None),
    )


# ---------- CRUD ----------


@router.get("/list", response_model=ListAgentConfigsResponse)
async def list_agent_configs(
    skip: int = Query(0, ge=0),
    limit: int = Query(12, ge=1, le=500),
    agent_type: str | None = Query(None, description="Filter by agentType"),
    search: str | None = Query(
        None,
        description=(
            "Substring match on agent_name / description / operators / "
            "created_by / updated_by / tags / business_line"
        ),
    ),
) -> ListAgentConfigsResponse:
    store = AgentConfigStore()
    _ensure_db(store)
    total = await store.count_configs(agent_type=agent_type, search=search)
    configs = await store.list_configs(skip=skip, limit=limit, agent_type=agent_type, search=search)
    items = []
    for c in configs:
        raw_id = c.get("_id")
        c_with_id = {**c, "_id": raw_id} if raw_id else c
        items.append(_doc_to_response(c_with_id))
    return ListAgentConfigsResponse(
        status=StatusInfo.success(),
        body=ListAgentConfigsBody(data=items, total=total),
    )


@router.get("/get/{config_id}", response_model=SingleAgentConfigResponse)
async def get_agent_config(config_id: str) -> SingleAgentConfigResponse:
    store = AgentConfigStore()
    _ensure_db(store)
    config = await store.get_config_by_id(config_id)
    if not config:
        return SingleAgentConfigResponse(
            status=StatusInfo.success(),
            body=SingleAgentConfigBody(found=False),
        )
    doc = {**config, "_id": config.get("_id")}
    return SingleAgentConfigResponse(
        status=StatusInfo.success(),
        body=SingleAgentConfigBody(found=True, config=_doc_to_response(doc)),
    )


@router.post("/create", response_model=AgentConfigCreateUpdateResponse)
async def create_agent_config(
    payload: AgentConfigCreate,
    current_user: CurrentUser = Depends(get_current_user),
) -> AgentConfigCreateUpdateResponse:
    store = AgentConfigStore()
    _ensure_db(store)
    if payload.agent_type == "system" and not _can_edit_system(_employee_id(current_user)):
        return AgentConfigCreateUpdateResponse(
            status=StatusInfo.error("Only system editors can create system-type agents"),
            body=AgentConfigBody(data=None),
        )
    agent_name = (payload.agent_name or "").strip()
    if not agent_name:
        return AgentConfigCreateUpdateResponse(
            status=StatusInfo.error("agent_name is required"),
            body=AgentConfigBody(data=None),
        )
    existing = await store.get_config(agent_name)
    if existing:
        return AgentConfigCreateUpdateResponse(
            status=StatusInfo.error("Agent config already exists"),
            body=AgentConfigBody(data=_doc_to_response({**existing, "_id": existing.get("_id")})),
        )
    mcp_list = _ensure_mcp_list(payload.mcp_servers)
    conflicts = check_builtin_mcp_conflict(mcp_list)
    if conflicts:
        return AgentConfigCreateUpdateResponse(
            status=StatusInfo.error(f"以下 MCP 已由系统内置，无需手动配置: {', '.join(conflicts)}"),
            body=AgentConfigBody(data=None),
        )
    # 业务线业务必填 + 枚举校验；自由标签仅格式校验
    try:
        business_line = validate_business_line(payload.business_line)
    except BusinessLineValidationError as e:
        return AgentConfigCreateUpdateResponse(
            status=StatusInfo.error(str(e)),
            body=AgentConfigBody(data=None),
        )
    try:
        tags = validate_tags(payload.tags)
    except TagValidationError as e:
        return AgentConfigCreateUpdateResponse(
            status=StatusInfo.error(str(e)),
            body=AgentConfigBody(data=None),
        )
    mcp_list, pending_mcp_names = _apply_verification_metadata(mcp_list, existing_list=None)
    creator_mail = _audit_actor_mail(current_user)
    operators = (
        list(payload.operators) if payload.operators else [creator_mail] if creator_mail else []
    )
    external_skills = _normalize_external_skills(
        [s.model_dump() for s in payload.external_skills] if payload.external_skills else []
    )
    # create 路径：全部 skill 视作"新增"，要触发 LLM 校验（即便前端预填了 verified）
    new_mcp_names = _extract_mcp_name_set(mcp_list)
    skill_verify_targets = _compute_skill_verify_targets(
        new_skills=external_skills,
        old_skills=None,
        old_mcp_names=set(),
        new_mcp_names=new_mcp_names,
    )
    config_data: dict[str, Any] = {
        "agent_name": agent_name,
        "agent_type": payload.agent_type or "custom",
        "description": payload.description or "",
        "feishu_root_link": payload.feishu_root_link,
        "metrics_sources": _normalize_metrics_sources(
            [s.model_dump() for s in payload.metrics_sources] if payload.metrics_sources else []
        ),
        "mcp_servers": mcp_list,
        "external_skills": external_skills,
        "prompt": payload.prompt,
        "operators": operators,
        "business_line": business_line,
        "tags": tags,
        "created_by": creator_mail,
    }
    config_id = await store.create_config(config_data)
    if not config_id:
        return AgentConfigCreateUpdateResponse(
            status=StatusInfo.error("Failed to create config"),
            body=AgentConfigBody(data=None),
        )
    # 设计 §9.4：入库成功后对 diff 调 ref_count（create 场景 existing=空）
    await sync_external_skills_diff(external_skills, existing_external_skills=None)
    _fire_schedule(config_id, pending_mcp_names)
    _fire_skill_schedule(config_id, skill_verify_targets)
    created = await store.get_config_by_id(config_id)
    doc = {**(created or {}), "_id": created.get("_id") if created else config_id}
    return AgentConfigCreateUpdateResponse(
        status=StatusInfo.success(),
        body=AgentConfigBody(
            data=_doc_to_response(doc),
            verify_scheduled=len(skill_verify_targets),
        ),
    )


@router.put("/update/{config_id}", response_model=AgentConfigCreateUpdateResponse)
async def update_agent_config(
    config_id: str,
    payload: AgentConfigUpdate,
    current_user: CurrentUser = Depends(get_current_user),
) -> AgentConfigCreateUpdateResponse:
    store = AgentConfigStore()
    _ensure_db(store)
    existing = await store.get_config_by_id(config_id)
    if not existing:
        return AgentConfigCreateUpdateResponse(
            status=StatusInfo.error("Agent config not found"),
            body=AgentConfigBody(data=None),
        )
    if existing.get("agent_type") == "system" and not _can_edit_system(_employee_id(current_user)):
        return AgentConfigCreateUpdateResponse(
            status=StatusInfo.error("Only system editors can update system-type agents"),
            body=AgentConfigBody(data=None),
        )
    actor_mail = _audit_actor_mail(current_user)
    if existing.get("agent_type") != "system" and not _can_operate(
        existing, actor_mail, _employee_id(current_user)
    ):
        return AgentConfigCreateUpdateResponse(
            status=StatusInfo.error("您不在该 Agent 的可操作成员中，无法编辑"),
            body=AgentConfigBody(data=None),
        )
    updates = payload.model_dump(exclude_none=True)
    updates["updated_by"] = actor_mail
    # 业务线：仅当本次 payload 显式传入时才校验并写入（partial 更新语义）。
    # 不回退校验 existing——否则存量 business_line 为空/非法的 Agent 连改
    # description 等无关字段都会因「业务线必填」失败，破坏向后兼容。
    if "business_line" in updates:
        try:
            updates["business_line"] = validate_business_line(updates["business_line"])
        except BusinessLineValidationError as e:
            return AgentConfigCreateUpdateResponse(
                status=StatusInfo.error(str(e)),
                body=AgentConfigBody(data=None),
            )
    if "tags" in updates:
        try:
            updates["tags"] = validate_tags(updates["tags"])
        except TagValidationError as e:
            return AgentConfigCreateUpdateResponse(
                status=StatusInfo.error(str(e)),
                body=AgentConfigBody(data=None),
            )
    if "metrics_sources" in updates:
        updates["metrics_sources"] = _normalize_metrics_sources(updates["metrics_sources"])
    pending_mcp_names: list[str] = []
    # 即便 payload 没改 mcp_servers，也需要 new_mcp_names 计算 skill diff
    effective_mcp_list: list[Any] = list(existing.get("mcp_servers") or [])
    if "mcp_servers" in updates:
        mcp_list = _ensure_mcp_list(updates["mcp_servers"])
        conflicts = check_builtin_mcp_conflict(mcp_list)
        if conflicts:
            return AgentConfigCreateUpdateResponse(
                status=StatusInfo.error(
                    f"以下 MCP 已由系统内置，无需手动配置: {', '.join(conflicts)}"
                ),
                body=AgentConfigBody(data=None),
            )
        mcp_list, pending_mcp_names = _apply_verification_metadata(
            mcp_list,
            existing_list=existing.get("mcp_servers") or [],
        )
        updates["mcp_servers"] = mcp_list
        effective_mcp_list = mcp_list

    # 设计 §9.4：external_skills 入库前 normalize，入库后按 diff 调 ref_count + schedule LLM 校验
    new_external_skills: list[dict] | None = None
    skill_verify_targets: list[tuple[str, str]] = []
    if "external_skills" in updates:
        new_external_skills = _normalize_external_skills(updates["external_skills"])
        skill_verify_targets = _compute_skill_verify_targets(
            new_skills=new_external_skills,
            old_skills=existing.get("external_skills") or [],
            old_mcp_names=_extract_mcp_name_set(existing.get("mcp_servers") or []),
            new_mcp_names=_extract_mcp_name_set(effective_mcp_list),
        )
        updates["external_skills"] = new_external_skills
    elif "mcp_servers" in updates:
        # 用户只改了 MCP 没碰 external_skills，但 mcp_servers 变化也得重校全部历史 skill
        existing_skills = _normalize_external_skills(existing.get("external_skills") or [])
        skill_verify_targets = _compute_skill_verify_targets(
            new_skills=existing_skills,
            old_skills=existing.get("external_skills") or [],
            old_mcp_names=_extract_mcp_name_set(existing.get("mcp_servers") or []),
            new_mcp_names=_extract_mcp_name_set(effective_mcp_list),
        )
        if skill_verify_targets:
            new_external_skills = existing_skills
            updates["external_skills"] = existing_skills

    success = await store.update_config_by_id(config_id, updates)
    if not success:
        return AgentConfigCreateUpdateResponse(
            status=StatusInfo.error("Failed to update config"),
            body=AgentConfigBody(data=None),
        )
    if new_external_skills is not None:
        await sync_external_skills_diff(
            new_external_skills,
            existing_external_skills=existing.get("external_skills") or [],
        )
    _fire_schedule(config_id, pending_mcp_names)
    _fire_skill_schedule(config_id, skill_verify_targets)
    updated = await store.get_config_by_id(config_id)
    doc = {**(updated or {}), "_id": updated.get("_id") if updated else config_id}
    return AgentConfigCreateUpdateResponse(
        status=StatusInfo.success(),
        body=AgentConfigBody(
            data=_doc_to_response(doc),
            verify_scheduled=len(skill_verify_targets),
        ),
    )


@router.post("/validate", response_model=AgentConfigValidateResponse)
async def validate_agent_config_endpoint(
    payload: AgentConfigCreate,
    current_user: CurrentUser = Depends(get_current_user),
) -> AgentConfigValidateResponse:
    """对一个 AgentConfigCreate 形态的草稿做三档预校验（不落库）。

    - 不需要预先创建 agent；前端在保存前调用以发现问题、获取 auto_fix patch。
    - 入参与 /create 完全相同，便于前端直接把表单序列化复用。
    """
    del current_user  # 仅用于鉴权，校验本身不依赖用户身份
    from atticus.services.agent_config_validator import validate_agent_config

    payload_dict: dict[str, Any] = payload.model_dump(by_alias=False)
    if payload_dict.get("metrics_sources") is not None:
        payload_dict["metrics_sources"] = _normalize_metrics_sources(
            payload_dict["metrics_sources"]
        )
    if payload_dict.get("mcp_servers") is not None:
        payload_dict["mcp_servers"] = _ensure_mcp_list(payload_dict["mcp_servers"])
    if payload_dict.get("external_skills") is not None:
        payload_dict["external_skills"] = _normalize_external_skills(
            payload_dict["external_skills"]
        )

    try:
        result = await validate_agent_config(payload_dict)
    except Exception as e:
        logger.exception("validate_agent_config failed")
        return AgentConfigValidateResponse(
            status=StatusInfo.error(f"validate failed: {e}"),
            body=AgentConfigValidateBody(issues=[]),
        )

    issues = [AgentConfigValidationIssue(**i.to_dict()) for i in result.issues]
    return AgentConfigValidateResponse(
        status=StatusInfo.success(),
        body=AgentConfigValidateBody(issues=issues),
    )


@router.post(
    "/{config_id}/mcp/{mcp_name}/reverify",
    response_model=ReverifyMCPResponse,
)
async def reverify_mcp(
    config_id: str,
    mcp_name: str,
    current_user: CurrentUser = Depends(get_current_user),
) -> ReverifyMCPResponse:
    """将某个 MCP 重新置为 pending 并触发异步 LLM 去重校验。"""
    store = AgentConfigStore()
    _ensure_db(store)
    existing = await store.get_config_by_id(config_id)
    if not existing:
        return ReverifyMCPResponse(
            status=StatusInfo.error("Agent config not found"),
            body=ReverifyMCPBody(scheduled=False, mcp_name=mcp_name),
        )
    if existing.get("agent_type") == "system" and not _can_edit_system(_employee_id(current_user)):
        return ReverifyMCPResponse(
            status=StatusInfo.error("Only system editors can operate on system-type agents"),
            body=ReverifyMCPBody(scheduled=False, mcp_name=mcp_name),
        )
    actor_mail = _audit_actor_mail(current_user)
    if existing.get("agent_type") != "system" and not _can_operate(
        existing, actor_mail, _employee_id(current_user)
    ):
        return ReverifyMCPResponse(
            status=StatusInfo.error("您不在该 Agent 的可操作成员中，无法触发校验"),
            body=ReverifyMCPBody(scheduled=False, mcp_name=mcp_name),
        )

    mcp_list = existing.get("mcp_servers") or []
    target = next(
        (m for m in mcp_list if isinstance(m, dict) and m.get("name") == mcp_name),
        None,
    )
    if target is None:
        return ReverifyMCPResponse(
            status=StatusInfo.error(f"MCP '{mcp_name}' not found in this agent"),
            body=ReverifyMCPBody(scheduled=False, mcp_name=mcp_name),
        )

    reset_fields = {
        "verification_status": STATUS_PENDING,
        "verify_error": None,
        "disabled_reason": None,
        "llm_verdict": None,
        "tool_classifications": None,
        "verified_at": None,
    }
    await store.update_mcp_verification_fields(config_id, mcp_name, reset_fields)

    asyncio.create_task(schedule_mcp_verify(config_id, mcp_name))
    return ReverifyMCPResponse(
        status=StatusInfo.success(),
        body=ReverifyMCPBody(scheduled=True, mcp_name=mcp_name),
    )


@router.delete("/delete/{config_id}", response_model=DeleteAgentConfigResponse)
async def delete_agent_config(
    config_id: str,
    current_user: CurrentUser = Depends(get_current_user),
) -> DeleteAgentConfigResponse:
    store = AgentConfigStore()
    _ensure_db(store)
    existing = await store.get_config_by_id(config_id)
    if not existing:
        return DeleteAgentConfigResponse(
            status=StatusInfo.error("Agent config not found"),
            body=DeleteAgentConfigBody(success=False, agent_name=""),
        )
    agent_name = existing.get("agent_name", "")
    if existing.get("agent_type") == "system" and not _can_edit_system(_employee_id(current_user)):
        return DeleteAgentConfigResponse(
            status=StatusInfo.error("Only system editors can delete system-type agents"),
            body=DeleteAgentConfigBody(success=False, agent_name=agent_name),
        )
    actor_mail = _audit_actor_mail(current_user)
    if existing.get("agent_type") != "system" and not _can_operate(
        existing, actor_mail, _employee_id(current_user)
    ):
        return DeleteAgentConfigResponse(
            status=StatusInfo.error("您不在该 Agent 的可操作成员中，无法删除"),
            body=DeleteAgentConfigBody(success=False, agent_name=agent_name),
        )
    success = await store.delete_config_by_id(config_id, operator=actor_mail)
    if not success:
        return DeleteAgentConfigResponse(
            status=StatusInfo.error("Failed to delete config"),
            body=DeleteAgentConfigBody(success=False, agent_name=agent_name),
        )
    # 软删除后 decr 该 agent 持有的 external_skill 引用，归 0 触发 OSS + 版本表 GC。
    # 失败只 log，不阻断响应（删除主流程已成功，refcount 漂移可由后台 draft GC 兜底）。
    try:
        await sync_external_skills_diff(
            new_external_skills=[],
            existing_external_skills=existing.get("external_skills") or [],
        )
    except Exception:
        logger.exception("delete_agent_config: external_skills GC failed (config=%s)", config_id)
    return DeleteAgentConfigResponse(
        status=StatusInfo.success(),
        body=DeleteAgentConfigBody(success=True, agent_name=agent_name),
    )
