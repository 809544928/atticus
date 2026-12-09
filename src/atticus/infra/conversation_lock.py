"""Redis-backed lock to enforce one active conversation per (user, session).

Used by chat /send: 上次对话未完成时不允许发起下次对话。
Lock key: atticus:send_lock:{user_id}:{session_id}
TTL 与 stream 一致，防止进程异常退出时锁泄漏。
"""

import logging

from atticus.infra.redis_client import get_redis_client

logger = logging.getLogger(__name__)

LOCK_TTL_SECONDS = 90

_KEY_PREFIX = "atticus:send_lock"


def send_lock_key(user_id: str, session_id: str) -> str:
    return f"{_KEY_PREFIX}:{user_id}:{session_id}"


async def try_acquire_send_lock(lock_key: str, trace_id: str, ttl_sec: int = LOCK_TTL_SECONDS) -> bool:
    """Try to acquire send lock. Returns True if acquired, False if already held.
    Value is trace_id for debugging; TTL prevents leak on crash."""
    r = get_redis_client()
    if r is None:
        return True  # 无 Redis 时不加锁，避免影响可用性
    try:
        # SET key value NX EX ttl
        ok = await r.set(lock_key, trace_id, nx=True, ex=ttl_sec)
        return bool(ok)
    except Exception as e:
        logger.warning("try_acquire_send_lock failed: %s", e, exc_info=True)
        return True  # 失败时放行，避免 Redis 故障导致完全不可用


async def release_send_lock(lock_key: str) -> None:
    """Release send lock when background processing finishes."""
    r = get_redis_client()
    if r is None:
        return
    try:
        await r.delete(lock_key)
    except Exception as e:
        logger.debug("release_send_lock failed: %s", e)
