"""API routes for Atticus agent."""

import json

from fastapi import APIRouter, Request

from atticus.infra.auth import verify_token
from atticus.infra.config import dynamic_settings, get_config_value
from atticus.models.common_schemas import StatusInfo

router = APIRouter()

_CHIDORI_NOT_LOGIN = 20001


@router.get("/health")
@router.get("/healthCheck")
async def health_check() -> dict[str, str]:
    """Health check endpoint."""
    return {"status": "healthy", "service": "atticus"}


@router.get("/atticus/internal/pool-stats")
async def pool_stats() -> dict:
    """LLM task pool stats (internal debugging)."""
    from atticus.infra.llm_task_pool import get_task_pool

    pool = get_task_pool()
    return {"pool": pool.stats(), "started": pool._started}


@router.get("/atticus/user/me")
async def get_me(request: Request):
    """Return current user info via backend auth (replaces slow /chidori/admin/user/fetch)."""
    cookie_name = dynamic_settings.auth_token_cookie_name or "YQG_UNITE_TOKEN_TEST"
    token = request.cookies.get(cookie_name)
    if not token:
        return {"status": StatusInfo.error("未登录", code=_CHIDORI_NOT_LOGIN)}

    user = await verify_token(token)
    if user is None:
        return {"status": StatusInfo.error("认证失败：Token 无效或已过期", code=_CHIDORI_NOT_LOGIN)}

    return {
        "status": StatusInfo.success(),
        "body": {
            "mail": user.mail,
            "name": user.name,
            "employeeNumber": user.employee_number,
        },
    }


def _parse_viewer_ids(config_key: str) -> list[str]:
    raw = get_config_value(config_key, "[]")
    if isinstance(raw, list):
        return [str(x) for x in raw]
    if isinstance(raw, str):
        try:
            arr = json.loads(raw)
            return [str(x) for x in arr] if isinstance(arr, list) else []
        except (json.JSONDecodeError, TypeError):
            return []
    return []


@router.get("/atticus/admin/viewers")
async def list_all_viewers():
    """Return viewer IDs for all permission-gated pages in a single call."""
    return {
        "status": StatusInfo.success(),
        "body": {
            "dashboard": _parse_viewer_ids("dashboard_viewers"),
            "quality_risk": _parse_viewer_ids("quality_risk_viewers"),
            "risk_control": _parse_viewer_ids("risk_control_viewers"),
            "eval_center": _parse_viewer_ids("eval_center_viewers"),
            "admin_mode": _parse_viewer_ids("admin_mode_users"),
        },
    }
