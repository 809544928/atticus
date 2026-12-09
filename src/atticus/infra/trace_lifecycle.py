"""Unified trace lifecycle: registration, renewal, per-agent concurrency limiting.

Replaces the old ``atticus:trace:active:*`` key scheme with a single Sorted Set
(``atticus:trace:lifecycle``) plus per-trace meta Hashes.  Pod heartbeat
(``atticus:pod:{pod_id}``) is **kept** for fast liveness detection by recovery.

Redis Cluster safe — all cross-key operations use pipeline + application-layer
logic (no Lua EVAL) so each command is routed to its owning slot independently.

Key layout
----------
atticus:trace:lifecycle               Sorted Set  member=trace_id  score=last_heartbeat_ms
atticus:trace:meta:{trace_id}         Hash        pod_id / agent_name / source / started_at
atticus:pod:{pod_id}                  String      (unchanged, owned by trace_heartbeat)
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from atticus.infra.agent_config_store import AGENT_NAME_DEFAULT
from atticus.infra.redis_client import get_redis_client
from atticus.infra.trace_heartbeat import get_pod_id

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_ZSET_KEY = "atticus:trace:lifecycle"
_META_KEY_PREFIX = "atticus:trace:meta"
_POD_KEY_PREFIX = "atticus:pod"
_AGENT_RUNNING_KEY_PREFIX = "atticus:agent_running"

_LIFECYCLE_TTL_MS = 30 * 60 * 1000  # 30 min — score timeout threshold
_RENEW_INTERVAL_S = 5 * 60  # 5 min — renewal loop cadence
_META_TTL_S = 60 * 60  # 1 h — defensive TTL on meta hash
_FALLBACK_AGENT_LIMIT = 20  # default limit when config is absent

# Legacy key cleanup — set to False in the next PR after old keys fully expire.
_LEGACY_KEYS_ACTIVE = True
_LEGACY_TRACE_KEY_PREFIX = "atticus:trace:active"
_LEGACY_TRACE_INDEX_SET = "atticus:trace:active_set"

# Atomic limit check + occupy (single-key, Cluster-safe).
# KEYS[1] = atticus:agent_running:{agent}
# ARGV    = trace_id, limit, now_ms
# Returns {acquired (0/1), count_after}
_REGISTER_LIMIT_LUA = """
local cnt = redis.call('ZCARD', KEYS[1])
if cnt >= tonumber(ARGV[2]) then
    return {0, cnt}
end
redis.call('ZADD', KEYS[1], ARGV[3], ARGV[1])
return {1, cnt + 1}
"""

# ---------------------------------------------------------------------------
# Process-local state
# ---------------------------------------------------------------------------

_active_traces: set[str] = set()
_renewal_task: asyncio.Task | None = None


def _meta_key(trace_id: str) -> str:
    return f"{_META_KEY_PREFIX}:{trace_id}"


def _pod_key(pod_id: str) -> str:
    return f"{_POD_KEY_PREFIX}:{pod_id}"


def _agent_running_key(agent_name: str) -> str:
    return f"{_AGENT_RUNNING_KEY_PREFIX}:{agent_name}"


def _normalize_agent_name(name: str | None) -> str:
    return (name or "").strip() or AGENT_NAME_DEFAULT


def _get_agent_limit(agent_name: str) -> int:
    """Resolve per-agent concurrency limit.

    Resolution order:
      1. ``agent_max_concurrent[agent_name]`` — explicit per-agent override
      2. ``agent_max_concurrent["default"]``  — config-defined fallback
      3. ``_FALLBACK_AGENT_LIMIT``            — code-level safety net (20)
    """
    from atticus.infra.config import dynamic_settings

    raw = getattr(dynamic_settings, "agent_max_concurrent", None)
    if raw is None:
        return _FALLBACK_AGENT_LIMIT
    try:
        mapping = json.loads(raw) if isinstance(raw, str) else raw
        if isinstance(mapping, dict):
            for key in (agent_name, "default"):
                val = mapping.get(key)
                if val is not None:
                    return max(int(val), 1)
    except (json.JSONDecodeError, TypeError, ValueError):
        logger.warning("trace_lifecycle: invalid agent_max_concurrent config: %r", raw)
    return _FALLBACK_AGENT_LIMIT


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def register_trace(
    trace_id: str,
    agent_name: str,
    source: str,
    *,
    enforce_limit: bool = True,
) -> tuple[bool, int, int]:
    """Check agent concurrency and register a trace.

    Returns ``(acquired, count_after, limit)``.

    *   ``enforce_limit=True`` — normal path; atomic Lua reject when count >= limit.
    *   ``enforce_limit=False`` — recovery only; always succeeds but still occupies a slot.

    Redis unavailable → fail-open ``(True, 0, 0)``.
    """
    agent = _normalize_agent_name(agent_name)
    limit = _get_agent_limit(agent)
    r = get_redis_client()
    if r is None:
        logger.warning("trace_lifecycle: no Redis client, fail-open (trace_id=%s)", trace_id)
        _active_traces.add(trace_id)
        return (True, 0, 0)

    now_ms = int(time.time() * 1000)
    pod_id = get_pod_id()
    agent_key = _agent_running_key(agent)
    count = 0

    try:
        # Step 1: atomic limit check + occupy (single-key Lua, Cluster-safe).
        if enforce_limit:
            result = await r.eval(
                _REGISTER_LIMIT_LUA,
                1,
                agent_key,
                trace_id,
                limit,
                now_ms,
            )
            acquired = bool(int(result[0]))
            count = int(result[1])
            if not acquired:
                logger.info(
                    "trace_lifecycle: agent %s at limit (%d/%d), rejecting trace_id=%s",
                    agent,
                    count,
                    limit,
                    trace_id,
                )
                return (False, count, limit)
        else:
            # Recovery path: skip limit check but still occupy a slot so the
            # snapshot/reconcile views stay consistent.
            await r.zadd(agent_key, {trace_id: now_ms})

        # Step 2: write lifecycle + meta (cross-slot, goes through pipeline).
        try:
            async with r.pipeline(transaction=False) as pipe:
                pipe.zadd(_ZSET_KEY, {trace_id: now_ms})
                pipe.hset(
                    _meta_key(trace_id),
                    mapping={
                        "pod_id": pod_id,
                        "agent_name": agent,
                        "source": source,
                        "started_at": str(now_ms),
                    },
                )
                pipe.expire(_meta_key(trace_id), _META_TTL_S)
                results = await pipe.execute()
            stage2_ok = all(x is not None and x is not False for x in results)
        except Exception:
            logger.warning(
                "trace_lifecycle: lifecycle/meta pipeline failed for trace_id=%s",
                trace_id,
                exc_info=True,
            )
            stage2_ok = False

        if not stage2_ok:
            # Roll back: release the quota first, then clean residual state.
            try:
                await r.zrem(agent_key, trace_id)
            except Exception:
                logger.warning(
                    "trace_lifecycle: rollback ZREM agent_running failed trace_id=%s",
                    trace_id,
                    exc_info=True,
                )
            try:
                async with r.pipeline(transaction=False) as pipe2:
                    pipe2.zrem(_ZSET_KEY, trace_id)
                    pipe2.delete(_meta_key(trace_id))
                    await pipe2.execute()
            except Exception:
                logger.warning(
                    "trace_lifecycle: rollback lifecycle/meta failed trace_id=%s",
                    trace_id,
                    exc_info=True,
                )
            return (False, max(count - 1, 0), limit)

        _active_traces.add(trace_id)
        logger.info(
            "trace_lifecycle: registered trace_id=%s agent=%s source=%s enforce=%s count=%d/%d",
            trace_id,
            agent,
            source,
            enforce_limit,
            count,
            limit,
        )
        return (True, count, limit)

    except Exception:
        logger.warning(
            "trace_lifecycle: register_trace failed, fail-open trace_id=%s",
            trace_id,
            exc_info=True,
        )
        _active_traces.add(trace_id)
        return (True, 0, 0)


async def unregister_trace(trace_id: str) -> None:
    """Release agent_running quota, then clean lifecycle/meta/legacy keys.

    Order is critical: ``agent_running`` is removed first so even if subsequent
    commands fail, the rate-limit quota has already been released.  If meta is
    missing (cannot resolve agent_name), ``reconcile_agent_zsets`` will clean
    the orphan agent_running entry by reconciling against lifecycle.
    """
    _active_traces.discard(trace_id)

    r = get_redis_client()
    if r is None:
        return

    # Resolve agent_name BEFORE deleting meta.
    agent: str | None = None
    try:
        agent = await r.hget(_meta_key(trace_id), "agent_name")
    except Exception:
        logger.warning(
            "trace_lifecycle: hget agent_name failed trace_id=%s", trace_id, exc_info=True
        )

    try:
        async with r.pipeline(transaction=False) as pipe:
            # Step A: release the quota first.
            if agent:
                pipe.zrem(_agent_running_key(agent), trace_id)
            # Step B: clean internal state.
            pipe.zrem(_ZSET_KEY, trace_id)
            pipe.delete(_meta_key(trace_id))
            # Step C: legacy cleanup during compat window.
            if _LEGACY_KEYS_ACTIVE:
                pipe.delete(f"{_LEGACY_TRACE_KEY_PREFIX}:{trace_id}")
                pipe.srem(_LEGACY_TRACE_INDEX_SET, trace_id)
            await pipe.execute()
        logger.info("trace_lifecycle: unregistered trace_id=%s agent=%s", trace_id, agent)
    except Exception:
        logger.warning(
            "trace_lifecycle: unregister_trace failed trace_id=%s", trace_id, exc_info=True
        )


async def scan_interrupted_traces(r=None) -> list[dict[str, Any]]:
    """Return interrupted traces with a ``reason`` tag for recovery dispatch.

    Two-pass scan (Cluster safe):

    Pass 1 — **pod_dead**: ZRANGE all members → HGETALL meta → EXISTS pod heartbeat.
    Pass 2 — **score_timeout**: ZRANGEBYSCORE for expired scores; skip already
              tagged ``pod_dead``; remaining → ``score_timeout``.
    Members with missing meta → ``meta_missing``.
    """
    own_client = r is None
    if own_client:
        r = get_redis_client()
    if r is None:
        return []

    now_ms = int(time.time() * 1000)
    results: list[dict[str, Any]] = []
    try:
        trace_ids: list[str] = await r.zrange(_ZSET_KEY, 0, -1)
        if not trace_ids:
            return []

        # Batch fetch meta
        async with r.pipeline(transaction=False) as pipe:
            for tid in trace_ids:
                pipe.hgetall(_meta_key(tid))
            all_metas = await pipe.execute()

        # Build {trace_id: meta} mapping; detect meta_missing
        trace_meta: dict[str, dict] = {}
        for tid, meta in zip(trace_ids, all_metas):
            if not meta:
                results.append(
                    {
                        "trace_id": tid,
                        "agent_name": "",
                        "source": "",
                        "pod_id": "",
                        "reason": "meta_missing",
                    }
                )
            else:
                trace_meta[tid] = meta

        # Batch check pod heartbeats
        unique_pods = {m.get("pod_id", "") for m in trace_meta.values() if m.get("pod_id")}
        pod_alive: dict[str, bool] = {}
        if unique_pods:
            pod_list = list(unique_pods)
            async with r.pipeline(transaction=False) as pipe:
                for pid in pod_list:
                    pipe.exists(_pod_key(pid))
                alive_results = await pipe.execute()
            pod_alive = {pid: bool(alive) for pid, alive in zip(pod_list, alive_results)}

        pod_dead_ids: set[str] = set()
        for tid, meta in trace_meta.items():
            pid = meta.get("pod_id", "")
            if pid and not pod_alive.get(pid, True):
                pod_dead_ids.add(tid)
                results.append(
                    {
                        "trace_id": tid,
                        "agent_name": meta.get("agent_name", ""),
                        "source": meta.get("source", ""),
                        "pod_id": pid,
                        "reason": "pod_dead",
                    }
                )

        # Pass 2: score_timeout
        cutoff = now_ms - _LIFECYCLE_TTL_MS
        timeout_ids_raw: list[str] = await r.zrangebyscore(_ZSET_KEY, "-inf", cutoff)
        for tid in timeout_ids_raw:
            if tid in pod_dead_ids:
                continue
            meta = trace_meta.get(tid)
            if meta is None:
                continue
            results.append(
                {
                    "trace_id": tid,
                    "agent_name": meta.get("agent_name", ""),
                    "source": meta.get("source", ""),
                    "pod_id": meta.get("pod_id", ""),
                    "reason": "score_timeout",
                }
            )

        logger.info(
            "scan_interrupted_traces: total=%d pod_dead=%d score_timeout=%d meta_missing=%d",
            len(trace_ids),
            sum(1 for e in results if e["reason"] == "pod_dead"),
            sum(1 for e in results if e["reason"] == "score_timeout"),
            sum(1 for e in results if e["reason"] == "meta_missing"),
        )

    except Exception:
        logger.warning("scan_interrupted_traces failed", exc_info=True)

    return results


async def _list_agent_names_from_mongo() -> list[str]:
    """Fetch active agent names from Mongo (authoritative source).

    Avoids ``SCAN agent_running:*`` over the full Redis keyspace which can
    take tens of seconds in Cluster mode with millions of keys.
    """
    from atticus.infra.agent_config_store import AgentConfigStore

    try:
        return await AgentConfigStore().list_agent_names()
    except Exception:
        logger.warning("trace_lifecycle: failed to list agent names from Mongo", exc_info=True)
        return []


async def get_agent_concurrency_snapshot() -> list[dict[str, Any]]:
    """Return per-agent occupancy counts/limits/trace details for observability.

    Data source is ``agent_running:{agent}`` ZSETs (same as rate-limiting).
    All occupants are included; each trace carries a ``status`` so dead-pod
    slots waiting for recovery are visible alongside truly running ones.
    """
    r = get_redis_client()
    if r is None:
        return []

    try:
        agent_names = await _list_agent_names_from_mongo()
        if not agent_names:
            return []
        agent_keys = [_agent_running_key(name) for name in agent_names]

        async with r.pipeline(transaction=False) as pipe:
            for key in agent_keys:
                pipe.zrange(key, 0, -1)
            members_per_key = await pipe.execute()

        all_trace_ids: list[str] = []
        for members in members_per_key:
            all_trace_ids.extend(members or [])
        if not all_trace_ids:
            return []

        async with r.pipeline(transaction=False) as pipe:
            for tid in all_trace_ids:
                pipe.hgetall(_meta_key(tid))
            metas_list = await pipe.execute()
        meta_by_tid = dict(zip(all_trace_ids, metas_list))

        unique_pods = {meta.get("pod_id", "") for meta in metas_list if meta and meta.get("pod_id")}
        pod_alive: dict[str, bool] = {}
        if unique_pods:
            pod_list = list(unique_pods)
            async with r.pipeline(transaction=False) as pipe:
                for pid in pod_list:
                    pipe.exists(_pod_key(pid))
                alive_results = await pipe.execute()
            pod_alive = {pid: bool(alive) for pid, alive in zip(pod_list, alive_results)}

        result: list[dict[str, Any]] = []
        for agent, members in zip(agent_names, members_per_key):
            if not members:
                # Skip agents with no occupancy in Redis — keeps the snapshot
                # focused on agents that are actually running something.
                continue
            traces: list[dict[str, Any]] = []
            for tid in members or []:
                meta = meta_by_tid.get(tid) or {}
                if not meta:
                    status = "meta_missing"
                    pid = ""
                else:
                    pid = meta.get("pod_id", "")
                    if pid and not pod_alive.get(pid, True):
                        status = "pod_dead"
                    else:
                        status = "running"
                traces.append(
                    {
                        "traceId": tid,
                        "source": meta.get("source", ""),
                        "podId": pid,
                        "startedAt": int(meta.get("started_at", 0) or 0),
                        "status": status,
                    }
                )
            result.append(
                {
                    "agentName": agent,
                    "running": len(traces),
                    "limit": _get_agent_limit(agent),
                    "traces": traces,
                }
            )

        return sorted(result, key=lambda x: x["agentName"])
    except Exception:
        logger.warning("get_agent_concurrency_snapshot failed", exc_info=True)
        return []


# Grace window for reconcile: only sweep agent_running members whose ZADD
# happened strictly before (now - RECONCILE_GRACE_MS).  Protects the inherent
# race between register's two writes (Lua ZADD agent_running → pipeline ZADD
# lifecycle) — without this window, an in-flight register concurrent with
# reconcile would be mis-identified as orphan and erroneously released, causing
# permanent quota leakage in the opposite direction.
#
# 5 minutes is far longer than any realistic register/lifecycle pipeline span
# (millisecond-level even with retries) and matches the recovery cadence, so
# stale entries are still cleaned within one cycle.
_RECONCILE_GRACE_MS = 5 * 60 * 1000


async def reconcile_agent_zsets(grace_ms: int = _RECONCILE_GRACE_MS) -> None:
    """Sweep stale members from ``agent_running:*`` against lifecycle ZSET.

    Treats ``atticus:trace:lifecycle`` as the source of truth: any member in
    ``agent_running:{agent}`` whose score is older than ``now - grace_ms`` AND
    not present in lifecycle is stale and gets removed.  Idempotent — safe for
    concurrent execution from multiple Pods.

    The grace window avoids the register/reconcile race: a freshly written
    agent_running entry (whose lifecycle ZADD is still in flight) is below the
    cutoff and therefore skipped this cycle; the next cycle will see it
    correctly placed in lifecycle.

    Bridges these known gaps:
      * register half-failed (ZADD agent_running succeeded but pipeline failed)
      * meta_missing during unregister → can't resolve agent → orphan
      * Pod crash before unregister → released here once recovery cleared the
        lifecycle entry (or via score timeout)
    """
    r = get_redis_client()
    if r is None:
        return
    cutoff = int(time.time() * 1000) - grace_ms
    try:
        lifecycle_members = set(await r.zrange(_ZSET_KEY, 0, -1))
        agent_names = await _list_agent_names_from_mongo()
        total_removed = 0
        for agent in agent_names:
            key = _agent_running_key(agent)
            try:
                # Only inspect members whose registered_at_ms <= cutoff.
                old_members = await r.zrangebyscore(key, "-inf", cutoff)
                if not old_members:
                    continue
                stale = [tid for tid in old_members if tid not in lifecycle_members]
                if stale:
                    await r.zrem(key, *stale)
                    total_removed += len(stale)
                    logger.warning(
                        "agent_running stale cleanup: key=%s removed=%d", key, len(stale)
                    )
            except Exception:
                logger.warning("reconcile failed for key=%s", key, exc_info=True)
        if total_removed:
            logger.info("agent_running total stale cleanup: %d", total_removed)
    except Exception:
        logger.warning("reconcile_agent_zsets failed", exc_info=True)


# ---------------------------------------------------------------------------
# Renewal loop
# ---------------------------------------------------------------------------


async def _renewal_loop() -> None:
    """Single Pod-wide loop that batch-renews all local traces every interval."""
    while True:
        try:
            await asyncio.sleep(_RENEW_INTERVAL_S)
            tids = list(_active_traces)
            if not tids:
                continue
            now = int(time.time() * 1000)
            r = get_redis_client()
            if r is None:
                continue
            async with r.pipeline(transaction=False) as pipe:
                for tid in tids:
                    pipe.zadd(_ZSET_KEY, {tid: now}, xx=True)
                    pipe.expire(_meta_key(tid), _META_TTL_S)
                await pipe.execute()
            logger.debug("trace_lifecycle: renewed %d trace(s)", len(tids))
        except asyncio.CancelledError:
            return
        except Exception:
            logger.warning("trace_lifecycle: renewal loop iter failed", exc_info=True)


async def start_renewal_loop() -> None:
    """Start the background renewal task.  Call once at application startup."""
    global _renewal_task
    if _renewal_task is None:
        _renewal_task = asyncio.create_task(_renewal_loop())
        logger.info("trace_lifecycle: renewal loop started (interval=%ds)", _RENEW_INTERVAL_S)


async def stop_renewal_loop() -> None:
    """Cancel the renewal task.  Call at application shutdown."""
    global _renewal_task
    if _renewal_task is not None:
        _renewal_task.cancel()
        try:
            await _renewal_task
        except asyncio.CancelledError:
            pass
        _renewal_task = None
        logger.info("trace_lifecycle: renewal loop stopped")
