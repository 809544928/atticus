"""MCP 服务列表代理：拉取 ai-hub 全量后按权限过滤，透传 Cookie，一次返回。"""

import logging
from typing import Any, Optional

import httpx
from fastapi import APIRouter, Request

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/atticus/biz/mcp", tags=["mcp-proxy"])

# 与 alert-analysis 一致：前端可传此 header 作为手动配置的 Cookie，后端原样透传
HEADER_UPSTREAM_COOKIE = "X-Prod-Admin-Cookie"

AI_HUB_MCP_PAGE_URL = "https://ai.fintopia.tech/ai-hub/mcp/server/page"
UPSTREAM_PAGE_SIZE = 100
UPSTREAM_TIMEOUT = 20.0


def _upstream_cookie(request: Request) -> Optional[str]:
    manual = request.headers.get(HEADER_UPSTREAM_COOKIE)
    if manual and manual.strip():
        return manual.strip()
    return request.headers.get("cookie") or request.headers.get("Cookie")


def _has_permission(item: dict) -> bool:
    """有权限：authInfo.status == APPROVED。"""
    auth = item.get("authInfo") if isinstance(item.get("authInfo"), dict) else None
    if not auth:
        return False
    cfg = auth.get("status")
    return cfg is not None and str(cfg).strip() == "APPROVED"


async def fetch_authorized_ai_hub_mcps(cookie: Optional[str]) -> list[dict[str, Any]]:
    """复用入口：用给定 cookie 调 ai-hub 拉全量授权 MCP 列表。

    供 agent harness 工具等 server-side 调用方使用（前端走 mcp_server_page 路由）。
    失败时返回空列表，由调用方决定降级文案。
    """
    headers: dict[str, str] = {}
    if cookie:
        headers["Cookie"] = cookie
    all_items: list[dict] = []
    page_no = 1
    try:
        async with httpx.AsyncClient(timeout=UPSTREAM_TIMEOUT) as client:
            while True:
                params: dict[str, Any] = {"pageNo": page_no, "pageSize": UPSTREAM_PAGE_SIZE}
                resp = await client.get(
                    AI_HUB_MCP_PAGE_URL, params=params, headers=headers or None
                )
                resp.raise_for_status()
                data = resp.json()
                body = data.get("body") or {}
                page_list = body.get("list")
                total = body.get("total") or 0
                if isinstance(page_list, list):
                    all_items.extend(page_list)
                if not isinstance(page_list, list) or len(page_list) < UPSTREAM_PAGE_SIZE:
                    break
                if len(all_items) >= total:
                    break
                page_no += 1
    except httpx.HTTPStatusError as e:
        logger.warning(
            "ai-hub MCP page upstream HTTP error: %s %s",
            e.response.status_code,
            e.response.text,
        )
        return []
    except httpx.RequestError as e:
        logger.warning("ai-hub MCP page upstream request error: %s", e)
        return []
    return [x for x in all_items if _has_permission(x)]


@router.get("/server/page")
async def mcp_server_page(request: Request) -> dict[str, Any]:
    """代理 ai-hub：拉取全量 MCP 列表，按 authInfo.status == APPROVED 过滤后返回，透传 Cookie。"""
    cookie = _upstream_cookie(request)
    authorized = await fetch_authorized_ai_hub_mcps(cookie)
    return {
        "body": {"list": authorized, "total": len(authorized)},
        "status": {"code": 0},
    }
