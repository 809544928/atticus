"""External skill 列表代理：从 ai-hub skills-plugins-plaza 拉全量后按权限过滤。

设计 §3：
- 镜像 ``mcp_proxy_routes.mcp_server_page`` 的代理模式
- Cookie 透传（支持 ``X-Prod-Admin-Cookie`` 覆盖）
- 循环分页拉全量（pageSize=100）
- 过滤 ``permissionStatus == "AVAILABLE"``
- 原样返回 ``{ body: { list, total }, status: { code: 0 } }``
"""

from __future__ import annotations

import logging
from typing import Any, Optional

import httpx
from fastapi import APIRouter, Request

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/atticus/biz/skill", tags=["skill-proxy"])

HEADER_UPSTREAM_COOKIE = "X-Prod-Admin-Cookie"

AI_HUB_SKILL_PAGE_URL = "https://ai.fintopia.tech/ai-hub/skills-plugins-plaza/items"
# ai-hub plaza 接口校验 pageSize 上限 = 50（与 MCP `/mcp/server/page` 上限 100 不同）。
# 超过会返回 status.code=1000400 "最大不能超过50" + body=null，整页拿不到数据。
UPSTREAM_PAGE_SIZE_MAX = 50
# 默认 pageSize：单页足够首屏展示（Modal 内目标高度 ≈ 420px / 每条 ≈ 56px → 7~8 条
# 可视；多两屏滚动空间），同时把首屏拉取耗时压到 1 RTT。多数用户会用搜索精确定位，
# 不需要默认列全部 ≈225 条（参考与 zichaogao 的产品讨论 2026-05-26）。
DEFAULT_PAGE_SIZE = 15
UPSTREAM_TIMEOUT = 20.0

# 设计 §3.1：仅拉取 SKILL 资源类型，过滤 permissionStatus == AVAILABLE。
RESOURCE_TYPE_SKILL = "SKILL"
PERMISSION_AVAILABLE = "AVAILABLE"


def _upstream_cookie(request: Request) -> Optional[str]:
    manual = request.headers.get(HEADER_UPSTREAM_COOKIE)
    if manual and manual.strip():
        return manual.strip()
    return request.headers.get("cookie") or request.headers.get("Cookie")


def _is_available(item: dict) -> bool:
    """权限可用：``permissionStatus == AVAILABLE``。"""
    status = item.get("permissionStatus")
    return status is not None and str(status).strip() == PERMISSION_AVAILABLE


async def _fetch_one_page(
    cookie: Optional[str],
    *,
    keyword: str,
    page_no: int,
    page_size: int,
) -> tuple[list[dict[str, Any]], int]:
    """私有：调一次 ai-hub plaza 拿一页**未过滤**结果 + 上游 total。

    将"过滤 AVAILABLE"留给调用方：方便循环拉全量的函数准确判断"上游本页是否拉满"，
    不会被过滤掉的条目误导提前终止。
    """
    if page_size <= 0 or page_size > UPSTREAM_PAGE_SIZE_MAX:
        page_size = DEFAULT_PAGE_SIZE
    if page_no <= 0:
        page_no = 1

    headers: dict[str, str] = {}
    if cookie:
        headers["Cookie"] = cookie

    params: dict[str, Any] = {
        "resourceType": RESOURCE_TYPE_SKILL,
        "pageNo": page_no,
        "pageSize": page_size,
    }
    if keyword and keyword.strip():
        params["keyword"] = keyword.strip()

    try:
        async with httpx.AsyncClient(timeout=UPSTREAM_TIMEOUT) as client:
            resp = await client.get(
                AI_HUB_SKILL_PAGE_URL, params=params, headers=headers or None
            )
            resp.raise_for_status()
            data = resp.json()
            upstream_status = data.get("status") or {}
            if upstream_status.get("code") not in (0, None):
                logger.warning(
                    "ai-hub skill page upstream business error: keyword=%r page=%s status=%s",
                    keyword, page_no, upstream_status,
                )
                return [], 0
            body = data.get("body") or {}
            page_list = body.get("list")
            total = int(body.get("total") or 0)
            if not isinstance(page_list, list):
                return [], total
            return page_list, total
    except httpx.HTTPStatusError as e:
        logger.warning(
            "ai-hub skill page upstream HTTP error: %s %s",
            e.response.status_code, e.response.text,
        )
        return [], 0
    except httpx.RequestError as e:
        logger.warning("ai-hub skill page upstream request error: %s", e)
        return [], 0


async def fetch_authorized_ai_hub_skills(
    cookie: Optional[str],
    *,
    keyword: str = "",
    page_no: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> tuple[list[dict[str, Any]], int]:
    """循环上游分页 + ``permissionStatus==AVAILABLE`` 过滤 ─ 前端 Modal 走这个入口。

    上游 plaza 接口不支持 ``permissionStatus`` 过滤，PENDING / REVOKED 的 item 会
    混在前几条；如果只拉 1 页 raw 再过滤，可能整页都被滤光（实测无关键词时首屏经常
    空列表，但加关键词又能搜到）。这里改成内部用上游最大 ``pageSize`` 循环拉，累计
    AVAILABLE 直到凑够前端窗口或上游耗尽。

    ``page_no`` 当前没有翻页 UI（前端固定 page_no=1 / page_size=15），保留参数仅做
    将来扩展；page_no>1 时按"丢弃前 (page_no-1)*page_size 个 AVAILABLE"语义实现，
    避免和上游 raw 分页的偏移混淆。

    返回的第二个值是「过滤后累计可用数」(``len(items)``)，不是上游 raw total。
    上游 raw total 含未授权状态，直接展示会误导（"我搜到 3 个为什么只显示 1 个？"）。
    """
    if page_no <= 0:
        page_no = 1
    if page_size <= 0:
        page_size = DEFAULT_PAGE_SIZE

    target = page_no * page_size  # 需要累计到这么多 AVAILABLE
    collected: list[dict[str, Any]] = []
    upstream_page = 1
    while len(collected) < target:
        raw_items, _raw_total = await _fetch_one_page(
            cookie,
            keyword=keyword,
            page_no=upstream_page,
            page_size=UPSTREAM_PAGE_SIZE_MAX,
        )
        if not raw_items:
            break
        collected.extend(x for x in raw_items if _is_available(x))
        if len(raw_items) < UPSTREAM_PAGE_SIZE_MAX:
            break
        upstream_page += 1
        if upstream_page > 50:
            # 防御性兜底：plaza 不会有 50 页 × 50 = 2500 个 skill；超过即异常。
            logger.warning("fetch_authorized_ai_hub_skills 触发兜底 50 页上限")
            break

    start = (page_no - 1) * page_size
    page_slice = collected[start : start + page_size]
    return page_slice, len(collected)


async def fetch_ai_hub_skill_detail(
    item_id: str, cookie: Optional[str]
) -> Optional[dict[str, Any]]:
    """按 item_id 拉单条详情；用于 add / refresh 解析 ``repositoryUrl``。

    失败 / 404 / 权限不足 → 返回 None。
    """
    if not item_id:
        return None
    headers: dict[str, str] = {}
    if cookie:
        headers["Cookie"] = cookie
    url = f"{AI_HUB_SKILL_PAGE_URL}/{item_id}"
    try:
        async with httpx.AsyncClient(timeout=UPSTREAM_TIMEOUT) as client:
            resp = await client.get(url, headers=headers or None)
            resp.raise_for_status()
            data = resp.json()
            body = data.get("body")
            if isinstance(body, dict):
                return body
            return None
    except httpx.HTTPStatusError as e:
        logger.warning(
            "ai-hub skill detail upstream HTTP error: %s %s id=%s",
            e.response.status_code, e.response.text, item_id,
        )
        return None
    except httpx.RequestError as e:
        logger.warning("ai-hub skill detail upstream request error: %s id=%s", e, item_id)
        return None


@router.get("/page")
async def skill_page(
    request: Request,
    keyword: str = "",
    pageNo: int = 1,
    pageSize: int = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    """代理 ai-hub plaza：按 keyword + 分页拉单页 SKILL 列表。

    设计 §3.2 单页 + keyword 透传 + 服务端搜索：
    - 上游接口本身支持 ``keyword`` 模糊搜索，无需后端再做本地 filter
    - 不再循环拉全量；前端展示 ``total`` + 提示用户用关键词缩小范围
    - ``X-Prod-Admin-Cookie`` 仍是 cookie 来源的可选覆盖（与 MCP proxy 行为一致）

    Returns:
        ``{ body: { list, total, pageNo, pageSize }, status: { code: 0 } }`` ─
        list 已按 ``permissionStatus==AVAILABLE`` 过滤。
    """
    cookie = _upstream_cookie(request)
    items, total = await fetch_authorized_ai_hub_skills(
        cookie,
        keyword=keyword,
        page_no=pageNo,
        page_size=pageSize,
    )
    return {
        "body": {
            "list": items,
            "total": total,
            "pageNo": pageNo,
            "pageSize": pageSize,
        },
        "status": {"code": 0},
    }
