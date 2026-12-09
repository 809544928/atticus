"""External skill add / refresh / content endpoints。

add / refresh 走相同的拉取-校验-写入流程，refresh 多一个 already_latest 判定。
ref_count 不在这里调整（统一在 /create / /update 入库时调整）。
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, Field

from atticus.infra.auth import CurrentUser, get_current_user
from atticus.models.common_schemas import StatusInfo
from atticus.services.external_skill_service import (
    AddSkillResult,
    SkillAddRefreshError,
    add_or_refresh_skill,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/atticus/agent/config/skill", tags=["agent-external-skill"])


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class _McpServerSnapshot(BaseModel):
    name: str = Field(..., description="MCP server name")


class AddSkillRequest(BaseModel):
    item_id: str = Field(..., description="ai-hub plaza item id (ps-xxx)")
    mcp_servers: list[_McpServerSnapshot] = Field(
        default_factory=list,
        description="当前表单中的 mcp_servers name 列表（用于契约校验）",
    )


class RefreshSkillRequest(BaseModel):
    item_id: str = Field(..., description="ai-hub plaza item id")
    current_commit_sha: Optional[str] = Field(
        None,
        description="表单当前 commit_sha；与上游新 sha 一致时回 already_latest",
    )
    mcp_servers: list[_McpServerSnapshot] = Field(
        default_factory=list,
        description="当前表单中的 mcp_servers name 列表（用于契约校验）",
    )


class SkillResultBody(BaseModel):
    """add / refresh 成功 body。"""

    item_id: str
    commit_sha: str
    name: str
    description: str
    mcp_tools: list[str]
    mcp_servers_snapshot: list[str]
    oss_uri: str
    body_size: int
    warnings: list[str] = Field(default_factory=list)
    already_latest: bool = Field(False, description="refresh 专用：上游 sha 未变化时为 True")


class SkillResultResponse(BaseModel):
    status: StatusInfo
    body: Optional[SkillResultBody] = None


class SkillErrorBody(BaseModel):
    """失败结构化错误，前端按 code 分类展示。"""

    code: str
    message: str
    detail: dict[str, Any] = Field(default_factory=dict)


class SkillErrorResponse(BaseModel):
    status: StatusInfo
    body: Optional[SkillErrorBody] = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


HEADER_UPSTREAM_COOKIE = "X-Prod-Admin-Cookie"


def _resolve_cookie(request: Request, x_prod_admin_cookie: Optional[str]) -> Optional[str]:
    if x_prod_admin_cookie and x_prod_admin_cookie.strip():
        return x_prod_admin_cookie.strip()
    return request.headers.get("cookie") or request.headers.get("Cookie")


def _to_success(result: AddSkillResult, *, already_latest: bool = False) -> SkillResultResponse:
    return SkillResultResponse(
        status=StatusInfo.success(),
        body=SkillResultBody(
            item_id=result.item_id,
            commit_sha=result.commit_sha,
            name=result.name,
            description=result.description,
            mcp_tools=result.mcp_tools,
            mcp_servers_snapshot=result.mcp_servers_snapshot,
            oss_uri=result.oss_uri,
            body_size=result.body_size,
            warnings=result.warnings,
            already_latest=already_latest,
        ),
    )


def _to_error(e: SkillAddRefreshError) -> SkillErrorResponse:
    return SkillErrorResponse(
        status=StatusInfo.error(e.message),
        body=SkillErrorBody(code=e.code, message=e.message, detail=e.detail),
    )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


async def _do_add_or_refresh(
    *,
    op: str,
    item_id: str,
    mcp_servers: list[_McpServerSnapshot],
    cookie: Optional[str],
    operator: Optional[str],
    expected_sha: Optional[str] = None,
) -> Any:
    try:
        result = await add_or_refresh_skill(
            item_id=item_id,
            current_mcp_servers=[s.model_dump() for s in mcp_servers],
            cookie=cookie,
            operator=operator,
        )
    except SkillAddRefreshError as e:
        logger.info("%s rejected: item=%s code=%s", op, item_id, e.code)
        return _to_error(e)
    except Exception as e:
        logger.exception("%s unexpected error: item=%s", op, item_id)
        return SkillErrorResponse(
            status=StatusInfo.error(str(e)),
            body=SkillErrorBody(code="internal_error", message=str(e)),
        )
    already_latest = bool(
        expected_sha and expected_sha.strip() == result.commit_sha
    )
    return _to_success(result, already_latest=already_latest)


@router.post("/add")
async def add_skill(
    payload: AddSkillRequest,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    x_prod_admin_cookie: Optional[str] = Header(None, alias=HEADER_UPSTREAM_COOKIE),
) -> Any:
    return await _do_add_or_refresh(
        op="add_skill",
        item_id=payload.item_id,
        mcp_servers=payload.mcp_servers,
        cookie=_resolve_cookie(request, x_prod_admin_cookie),
        operator=(current_user.mail or "").strip() or None,
    )


@router.post("/refresh")
async def refresh_skill(
    payload: RefreshSkillRequest,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    x_prod_admin_cookie: Optional[str] = Header(None, alias=HEADER_UPSTREAM_COOKIE),
) -> Any:
    return await _do_add_or_refresh(
        op="refresh_skill",
        item_id=payload.item_id,
        mcp_servers=payload.mcp_servers,
        cookie=_resolve_cookie(request, x_prod_admin_cookie),
        operator=(current_user.mail or "").strip() or None,
        expected_sha=payload.current_commit_sha,
    )


@router.get("/content")
async def get_skill_content(
    item_id: str,
    commit_sha: str,
    agent_config_id: Optional[str] = None,
    current_user: CurrentUser = Depends(get_current_user),
) -> Any:
    """读取指定版本 SKILL.md 全文。从 OSS 读 add 时锁定的版本，不会回源 GitLab。

    可选 agent_config_id：附带该 (agent, skill) 的 verification_status / reason / mcp_missing / mcp_resolved。
    """
    _ = current_user

    item_id = (item_id or "").strip()
    commit_sha = (commit_sha or "").strip()
    if not item_id or not commit_sha:
        return SkillErrorResponse(
            status=StatusInfo.error("item_id / commit_sha 必填"),
            body=SkillErrorBody(
                code="invalid_param", message="item_id / commit_sha 必填"
            ),
        )

    from atticus.infra.external_skill_store import get_external_skill_store
    from atticus.infra.oss_storage import read_external_skill

    store = get_external_skill_store()
    version = await store.get_version(item_id, commit_sha)
    if not version:
        return SkillErrorResponse(
            status=StatusInfo.error("未找到该版本"),
            body=SkillErrorBody(
                code="version_not_found",
                message=f"external_skill_versions 中找不到 {item_id}@{commit_sha[:7]}",
                detail={"item_id": item_id, "commit_sha": commit_sha},
            ),
        )

    content = read_external_skill(item_id, commit_sha)
    if content is None:
        return SkillErrorResponse(
            status=StatusInfo.error("SKILL.md 内容已丢失"),
            body=SkillErrorBody(
                code="oss_miss",
                message=(
                    "OSS 中找不到该版本的 SKILL.md 内容（可能被清理）。"
                    "请尝试『刷新』按钮重新拉取最新版本。"
                ),
                detail={"item_id": item_id, "commit_sha": commit_sha},
            ),
        )

    body: dict[str, Any] = {
        "item_id": item_id,
        "commit_sha": commit_sha,
        "name": version.get("name") or "",
        "description": version.get("description") or "",
        "branch": version.get("branch") or "",
        "repository_url": version.get("repository_url") or "",
        "mcp_tools": list(version.get("mcp_tools_cache") or []),
        "body_size": int(version.get("body_size") or 0),
        "oss_uri": version.get("oss_uri") or "",
        "content": content,
    }

    if agent_config_id:
        from atticus.infra.agent_config_store import AgentConfigStore

        cfg_store = AgentConfigStore()
        agent_doc = await cfg_store.get_config_by_id(agent_config_id.strip())
        if agent_doc:
            for skill in agent_doc.get("external_skills") or []:
                if (
                    isinstance(skill, dict)
                    and skill.get("item_id") == item_id
                    and skill.get("commit_sha") == commit_sha
                ):
                    body["verification_status"] = (
                        skill.get("verification_status") or "verified"
                    )
                    body["verification_reason"] = skill.get("verification_reason") or ""
                    body["mcp_resolved"] = list(skill.get("mcp_resolved") or [])
                    body["mcp_missing"] = list(skill.get("mcp_missing") or [])
                    break

    return {"status": {"code": 0}, "body": body}
