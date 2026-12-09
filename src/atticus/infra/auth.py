"""Auth token verification with in-process TTL cache.

Resolves the current user from the request cookie by calling the Chidori
employee auth verification API, caching results per token for 5 minutes.
"""

import logging
import threading
from dataclasses import dataclass

import httpx
from cachetools import TTLCache
from fastapi import HTTPException, Request

from atticus.infra.config import dynamic_settings

logger = logging.getLogger(__name__)

_CACHE_MAX_SIZE = 256
_CACHE_TTL_SECONDS = 300  # 5 minutes

_token_cache: TTLCache[str, "CurrentUser"] = TTLCache(
    maxsize=_CACHE_MAX_SIZE, ttl=_CACHE_TTL_SECONDS
)
_cache_lock = threading.Lock()


@dataclass(frozen=True)
class CurrentUser:
    mail: str
    name: str
    employee_number: str


async def verify_token(token: str) -> CurrentUser | None:
    """Look up cache first; on miss call Chidori verification API."""
    with _cache_lock:
        cached = _token_cache.get(token)
        if cached is not None:
            return cached

    base_url = (dynamic_settings.chidori_api_base_url or "").rstrip("/")
    if not base_url:
        logger.warning("chidori_api_base_url not configured, cannot verify token")
        return None

    url = f"{base_url}/rpc/employee/auth/verification"
    params = {"businessCode": "Atticus", "authToken": token}

    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()
    except Exception:
        logger.exception("Failed to call Chidori verification API")
        return None

    body = data.get("body")
    if not body or not body.get("mail"):
        logger.warning("Chidori verification returned no user info")
        return None

    user = CurrentUser(
        mail=body["mail"],
        name=body.get("name", ""),
        employee_number=body.get("employeeNumber", ""),
    )

    with _cache_lock:
        _token_cache[token] = user

    return user


async def get_current_user(request: Request) -> CurrentUser:
    """FastAPI dependency: extract auth token from cookie and resolve user.

    Raises HTTP 401 if the token is missing or invalid.
    """
    cookie_name = dynamic_settings.auth_token_cookie_name or "YQG_UNITE_TOKEN_TEST"
    token = request.cookies.get(cookie_name)
    if not token:
        raise HTTPException(status_code=401, detail="未登录：缺少认证 Cookie")

    user = await verify_token(token)
    if user is None:
        raise HTTPException(status_code=401, detail="认证失败：Token 无效或已过期")

    return user
