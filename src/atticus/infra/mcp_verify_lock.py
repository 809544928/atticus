"""Redis-backed distributed lock for async MCP dedup verification.

Key layout:
  atticus:mcp_verify_lock:{agent_config_id}:{mcp_name} → pod_id (TTL ``LOCK_TTL_SECONDS``)

在集群部署下保证同一 (agent_config_id, mcp_name) 只有一个 Pod 在跑校验任务。
Redis 不可用时降级放行（返回 True），避免 Redis 故障阻塞功能。

进程内持有的锁会加入 ``_local_held``；进程正常关闭时由 ``release_all_local()``
批量释放，避免 SIGTERM/reload 杀死 ``_run_verify`` 后锁残留到 TTL 到期。
"""

from __future__ import annotations

import logging

from atticus.infra.redis_client import get_redis_client

logger = logging.getLogger(__name__)

# 60s 足够覆盖一次 list_tools + 两次 LLM 调用；即便意外泄漏影响面也不大。
LOCK_TTL_SECONDS = 60
_KEY_PREFIX = "atticus:mcp_verify_lock"

# 本进程当前持有的锁 key 集合，用于 shutdown 时批量释放
_local_held: set[str] = set()


def lock_key(agent_config_id: str, mcp_name: str) -> str:
    return f"{_KEY_PREFIX}:{agent_config_id}:{mcp_name}"


async def try_acquire(key: str, pod_id: str, ttl_sec: int = LOCK_TTL_SECONDS) -> bool:
    """尝试抢锁。成功返回 True；已被占用返回 False；Redis 不可用返回 True（降级放行）。"""
    r = get_redis_client()
    if r is None:
        # Redis 不可用时降级放行：不记入 _local_held（没有真正的锁可释放）
        return True
    try:
        ok = await r.set(key, pod_id, nx=True, ex=ttl_sec)
        if ok:
            _local_held.add(key)
        return bool(ok)
    except Exception as e:
        logger.warning("mcp_verify_lock try_acquire failed (%s): %s", key, e, exc_info=True)
        return True


async def release(key: str) -> None:
    """释放锁。Redis 故障时静默忽略；TTL 兜底避免永久泄漏。"""
    _local_held.discard(key)
    r = get_redis_client()
    if r is None:
        return
    try:
        await r.delete(key)
    except Exception as e:
        logger.debug("mcp_verify_lock release failed (%s): %s", key, e)


async def release_all_local() -> None:
    """进程退出前调用：批量释放本 pod 仍然持有的所有 MCP 校验锁。

    解决 uvicorn --reload / SIGTERM / OOM 等场景下 ``_run_verify`` 未跑到
    ``finally: await release(key)`` 导致 Redis 锁残留的问题。
    """
    if not _local_held:
        return
    keys = list(_local_held)
    _local_held.clear()
    r = get_redis_client()
    if r is None:
        return
    try:
        await r.delete(*keys)
        logger.info("mcp_verify_lock released %d local lock(s) on shutdown", len(keys))
    except Exception as e:
        logger.warning("mcp_verify_lock release_all_local failed: %s", e, exc_info=True)
