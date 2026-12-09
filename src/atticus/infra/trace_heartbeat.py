"""已被 trace_lifecycle 替代，本文件仅作过渡兼容。新代码请直接使用 atticus.infra.trace_lifecycle。

Pod heartbeat functionality is still owned by this module and is NOT being moved.

Key layout (legacy trace keys — being phased out):
  atticus:pod:{pod_id}            → timestamp (TTL 30s, renewed every 10s)
  atticus:trace:active:{trace_id} → pod_id    (TTL 600s, deleted on completion)
  atticus:trace:active_set        → Set<trace_id>  (index for O(1) scan; stale
                                     entries cleaned up lazily when GET returns
                                     nil on the corresponding String key)
"""

import asyncio
import logging
import os
import time
from typing import Optional

import redis.asyncio as aioredis

from atticus.infra.redis_client import get_redis_client

logger = logging.getLogger(__name__)


def create_redis_for_current_loop(max_connections: int = 10):
    """Create a fresh Redis client with a connection pool for the current event loop.

    The global singleton from get_redis_client() is tied to the main
    uvicorn loop.  Yjob handlers run in a separate thread with their
    own event loop, so they need a dedicated client + pool.
    """
    from atticus.infra.config import dynamic_settings

    url = dynamic_settings.redis_url
    if not url:
        return None

    use_cluster = getattr(dynamic_settings, "redis_cluster", False)
    if use_cluster:
        from redis.asyncio.cluster import RedisCluster

        return RedisCluster.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=5,
        )

    pool = aioredis.ConnectionPool.from_url(
        url,
        decode_responses=True,
        max_connections=max_connections,
        socket_connect_timeout=5,
    )
    return aioredis.Redis.from_pool(pool)


POD_HEARTBEAT_TTL = 30
POD_HEARTBEAT_INTERVAL = 10
TRACE_TTL = 600

_POD_KEY_PREFIX = "atticus:pod"
_TRACE_KEY_PREFIX = "atticus:trace:active"
_TRACE_INDEX_SET = "atticus:trace:active_set"

_pod_id: Optional[str] = None
_heartbeat_task: Optional[asyncio.Task] = None


def get_pod_id() -> str:
    """Return a stable identifier for this Pod (process)."""
    global _pod_id
    if _pod_id is None:
        _pod_id = os.environ.get("HOSTNAME") or os.environ.get("POD_NAME") or f"local-{os.getpid()}"
    return _pod_id


def _pod_key(pod_id: str) -> str:
    return f"{_POD_KEY_PREFIX}:{pod_id}"


def _trace_key(trace_id: str) -> str:
    return f"{_TRACE_KEY_PREFIX}:{trace_id}"


# ── Pod heartbeat ──────────────────────────────────────────────────────


async def _heartbeat_loop() -> None:
    """Periodically refresh the Pod heartbeat key in Redis."""
    pod_id = get_pod_id()
    key = _pod_key(pod_id)
    while True:
        try:
            r = get_redis_client()
            if r is not None:
                await r.set(key, str(int(time.time())), ex=POD_HEARTBEAT_TTL)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug("Pod heartbeat update failed", exc_info=True)
        await asyncio.sleep(POD_HEARTBEAT_INTERVAL)


async def start_pod_heartbeat() -> None:
    """Start the background Pod heartbeat task. Call once at startup."""
    global _heartbeat_task
    if _heartbeat_task is not None:
        return
    _heartbeat_task = asyncio.create_task(_heartbeat_loop())
    logger.info(
        "Pod heartbeat started (pod_id=%s, ttl=%ds, interval=%ds)",
        get_pod_id(),
        POD_HEARTBEAT_TTL,
        POD_HEARTBEAT_INTERVAL,
    )


async def stop_pod_heartbeat() -> None:
    """Stop the heartbeat task and remove the Pod key. Call at shutdown."""
    global _heartbeat_task
    if _heartbeat_task is not None:
        _heartbeat_task.cancel()
        try:
            await _heartbeat_task
        except asyncio.CancelledError:
            pass
        _heartbeat_task = None

    r = get_redis_client()
    if r is not None:
        try:
            await r.delete(_pod_key(get_pod_id()))
        except Exception:
            logger.warning(
                "Failed to delete Pod heartbeat key (pod_id=%s)", get_pod_id(), exc_info=True
            )
    logger.info("Pod heartbeat stopped (pod_id=%s)", get_pod_id())


# ── Trace registration ─────────────────────────────────────────────────


async def _register_in(r, trace_id: str) -> None:
    """Register both the String key (TTL) and the index Set entry in one round trip.

    Non-cluster: pipeline issues both commands on a single connection.
    Cluster: redis-py routes each command to the owning slot; the two commands
    are not atomic but any inconsistency is self-healing (stale index entries
    are cleaned up on next scan).
    """
    async with r.pipeline(transaction=False) as pipe:
        pipe.set(_trace_key(trace_id), get_pod_id(), ex=TRACE_TTL)
        pipe.sadd(_TRACE_INDEX_SET, trace_id)
        await pipe.execute()


async def _unregister_in(r, trace_id: str) -> None:
    async with r.pipeline(transaction=False) as pipe:
        pipe.delete(_trace_key(trace_id))
        pipe.srem(_TRACE_INDEX_SET, trace_id)
        await pipe.execute()


async def register_trace(trace_id: str) -> None:
    """Register a trace as actively running on this Pod.

    Delegates to ``trace_lifecycle.register_trace`` for the new lifecycle ZSET.
    The legacy String+Set keys are still written by the lifecycle module's
    backward-compat path.
    """
    from atticus.infra.trace_lifecycle import register_trace as _lc_register

    await _lc_register(
        trace_id,
        agent_name="__legacy__",
        source="__legacy__",
        enforce_limit=False,
    )


async def register_trace_with_client(trace_id: str, r) -> None:
    """Register a trace using an explicit Redis client (for worker threads)."""
    try:
        await _register_in(r, trace_id)
    except Exception:
        logger.debug("Failed to register trace %s", trace_id, exc_info=True)


async def unregister_trace(trace_id: str) -> None:
    """Remove a trace registration (called when processing finishes).

    Delegates to ``trace_lifecycle.unregister_trace`` which cleans up both
    new lifecycle keys and legacy keys.
    """
    from atticus.infra.trace_lifecycle import unregister_trace as _lc_unregister

    await _lc_unregister(trace_id)


# ── Scanning (used by recovery job, may run on a worker-thread loop) ───


async def is_pod_alive(pod_id: str, r=None) -> bool:
    """Check whether a Pod's heartbeat key exists in Redis.

    Uses TTL instead of EXISTS so we can detect keys that lost their
    expiry (e.g. due to a failed DELETE during shutdown).  A key with
    TTL == -1 (no expiry) is treated as stale and removed.
    """
    if r is None:
        r = get_redis_client()
    if r is None:
        return True
    try:
        key = _pod_key(pod_id)
        ttl = await r.ttl(key)
        if ttl == -2:
            return False
        if ttl == -1:
            logger.warning("Pod heartbeat key has no TTL (pod_id=%s), treating as dead", pod_id)
            try:
                await r.delete(key)
            except Exception:
                logger.debug("Failed to clean up stale heartbeat key for %s", pod_id, exc_info=True)
            return False
        return True
    except Exception:
        logger.warning(
            "Failed to check Pod heartbeat for %s, assuming alive", pod_id, exc_info=True
        )
        return True


async def unregister_trace_with_client(trace_id: str, r) -> None:
    """Remove a trace registration using an explicit Redis client."""
    try:
        await _unregister_in(r, trace_id)
    except Exception:
        logger.debug("Failed to unregister trace %s", trace_id, exc_info=True)


async def scan_active_traces(r=None) -> list[dict]:
    """Return all registered traces with their owning Pod.

    .. deprecated::
        Recovery code should use ``trace_lifecycle.scan_interrupted_traces`` instead.

    Uses the index Set ``atticus:trace:active_set`` for O(1) listing, then
    fetches pod_id for each trace via a pipelined GET. Stale entries (where
    the String key has already expired) are removed from the Set lazily.

    Accepts an optional Redis client; if not provided, creates a
    temporary one (for backward compatibility / standalone usage).

    Returns a list of dicts: [{"trace_id": ..., "pod_id": ...}, ...]
    """
    own_client = r is None
    if own_client:
        r = create_redis_for_current_loop()
        if r is None:
            return []

    t0 = time.monotonic()
    results: list[dict] = []
    stale: list[str] = []
    trace_ids: list[str] = []
    try:
        raw = await r.smembers(_TRACE_INDEX_SET)
        trace_ids = list(raw) if raw else []
        if trace_ids:
            async with r.pipeline(transaction=False) as pipe:
                for tid in trace_ids:
                    pipe.get(_trace_key(tid))
                pod_ids = await pipe.execute()
            for tid, pod_id in zip(trace_ids, pod_ids):
                if pod_id is not None:
                    results.append({"trace_id": tid, "pod_id": pod_id})
                else:
                    stale.append(tid)
            if stale:
                try:
                    await r.srem(_TRACE_INDEX_SET, *stale)
                except Exception:
                    logger.debug(
                        "scan_active_traces: failed to cleanup %d stale entries",
                        len(stale),
                        exc_info=True,
                    )
    except Exception:
        logger.warning("Failed to scan active traces", exc_info=True)
    finally:
        t_total = time.monotonic() - t0
        logger.info(
            "scan_active_traces: members=%d results=%d stale=%d total=%.3fs",
            len(trace_ids),
            len(results),
            len(stale),
            t_total,
        )
        if own_client:
            await r.aclose()

    return results
