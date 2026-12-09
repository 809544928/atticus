"""Scenario-agnostic multi-vendor model selection core.

Given an **ordered** candidate list (model keys), pick the first one that is
neither *frozen* (recent 429 on its capacity group) nor *unhealthy* (rolling
real-failure rate below threshold). Selection and fallback share one scan.

Design (see ``specs/alert-multi-vendor-routing/sketch.md``):

* **No weights, no random, no AIMD.** Order is priority; two boolean gates
  (freeze, health) filter; first survivor wins.
* **capacity_group** is the 429/freeze unit (shared quota). Defaults to the
  model key itself when unset.
* **Two axes kept apart**: ``success``/``failure`` (real failures) drive
  *health*; ``reject`` (429) drives *freeze* + QPS/ceiling observation and does
  **not** lower health.
* **Persisted state = 2 Redis key families** (rolling stat counters + a freeze
  marker). Everything else (health / is_frozen / qps) is derived on read.
* **fail-open**: any Redis/config error degrades to "healthy + not frozen"
  (freeze falls back to a process-local dict) so routing never blocks the
  alert/inspection pipeline.

This module must not import ``infra.llm`` (llm imports this) — exception
classification (429 vs retryable vs fatal) lives in ``infra.llm``; callers pass
the already-classified outcome to ``record_*``.
"""

from __future__ import annotations

import json
import logging
import math
import random
import time
from dataclasses import asdict, dataclass
from typing import Any, Iterable, Optional

from atticus.infra.config import dynamic_settings
from atticus.infra.redis_client import get_redis_client

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Redis keys
# ---------------------------------------------------------------------------

_STAT_PREFIX = "atticus:mr:stat"
_FREEZE_PREFIX = "atticus:mr:freeze"

# Process-local L1 cache TTL (seconds) for derived reads on the hot path.
_L1_TTL_S = 3.0


def _stat_key(model: str, bucket: int) -> str:
    return f"{_STAT_PREFIX}:{model}:{bucket}"


def _freeze_key(group: str) -> str:
    return f"{_FREEZE_PREFIX}:{group}"


# ---------------------------------------------------------------------------
# Routing parameters (single JSON config key: model_routing_params)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RoutingParams:
    """Tunables loaded from ``model_routing_params`` (all optional, per-field fallback)."""

    window_s: int = 600
    bucket_s: int = 60
    min_samples: int = 10
    unhealthy_threshold: float = 0.6
    cooldown_s: int = 60
    cooldown_jitter_s: int = 30
    max_fallback_hops: int = 3

    @property
    def num_buckets(self) -> int:
        return max(1, math.ceil(self.window_s / max(1, self.bucket_s)))

    @property
    def stat_ttl_s(self) -> int:
        return self.window_s + 60


_DEFAULT_PARAMS = RoutingParams()

_PARAM_CASTERS: dict[str, Any] = {
    "window_s": int,
    "bucket_s": int,
    "min_samples": int,
    "unhealthy_threshold": float,
    "cooldown_s": int,
    "cooldown_jitter_s": int,
    "max_fallback_hops": int,
}


def load_params() -> RoutingParams:
    """Load routing params with per-field fallback to code defaults. Never raises."""
    raw = getattr(dynamic_settings, "model_routing_params", None)
    if not raw:
        return _DEFAULT_PARAMS
    try:
        mapping = json.loads(raw) if isinstance(raw, str) else raw
    except (json.JSONDecodeError, TypeError):
        logger.warning("model_routing_params: invalid JSON, using defaults")
        return _DEFAULT_PARAMS
    if not isinstance(mapping, dict):
        return _DEFAULT_PARAMS

    values: dict[str, Any] = {}
    for field_name, caster in _PARAM_CASTERS.items():
        if field_name in mapping and mapping[field_name] is not None:
            try:
                values[field_name] = caster(mapping[field_name])
            except (TypeError, ValueError):
                logger.warning(
                    "model_routing_params.%s invalid (%r), using default",
                    field_name,
                    mapping[field_name],
                )
    try:
        return RoutingParams(**values)
    except (TypeError, ValueError):
        return _DEFAULT_PARAMS


# ---------------------------------------------------------------------------
# Capacity group resolution
# ---------------------------------------------------------------------------


def group_of(model_key: str) -> str:
    """Capacity group for a model: ``llm_model_config[key].capacity_group`` or the key itself."""
    if not model_key:
        return model_key
    raw = getattr(dynamic_settings, "llm_model_config", None)
    if not raw:
        return model_key
    try:
        mapping = json.loads(raw) if isinstance(raw, str) else raw
        entry = mapping.get(model_key) if isinstance(mapping, dict) else None
        if isinstance(entry, dict):
            grp = entry.get("capacity_group")
            if isinstance(grp, str) and grp.strip():
                return grp.strip()
    except (json.JSONDecodeError, TypeError, AttributeError):
        logger.debug("group_of: failed for %s", model_key, exc_info=True)
    return model_key


# ---------------------------------------------------------------------------
# Pool resolution (``llm_model_pools``)
# ---------------------------------------------------------------------------


def get_pool(pool_name: str) -> Optional[list[str]]:
    """Return the ordered model keys for a pool name, or ``None`` if not a pool.

    ``llm_model_pools`` shape: ``{poolName: {"models": ["m1", "m2", ...]}}``.
    The list is order-preserving (position = priority) and de-duplicated.
    """
    if not pool_name:
        return None
    raw = getattr(dynamic_settings, "llm_model_pools", None)
    if not raw:
        return None
    try:
        mapping = json.loads(raw) if isinstance(raw, str) else raw
    except (json.JSONDecodeError, TypeError):
        logger.warning("llm_model_pools: invalid JSON")
        return None
    if not isinstance(mapping, dict):
        return None
    entry = mapping.get(pool_name)
    if not isinstance(entry, dict):
        return None
    models = entry.get("models")
    if not isinstance(models, list):
        return None
    out: list[str] = []
    for m in models:
        if isinstance(m, str) and m.strip() and m.strip() not in out:
            out.append(m.strip())
    return out or None


def is_pool_name(name: str) -> bool:
    return get_pool(name) is not None


# ---------------------------------------------------------------------------
# Process-local L1 cache + Redis-down freeze fallback
# ---------------------------------------------------------------------------

_l1: dict[str, tuple[float, Any]] = {}
# When Redis is unavailable, freeze lives here: group -> monotonic expiry.
_local_freeze: dict[str, float] = {}


def _l1_get(key: str) -> Any:
    hit = _l1.get(key)
    if hit is None:
        return None
    expiry, value = hit
    if time.monotonic() >= expiry:
        _l1.pop(key, None)
        return None
    return value


def _l1_set(key: str, value: Any) -> None:
    _l1[key] = (time.monotonic() + _L1_TTL_S, value)


def reset_caches_for_tests() -> None:
    """Clear process-local caches/state — pytest only."""
    _l1.clear()
    _local_freeze.clear()


# ---------------------------------------------------------------------------
# Rolling counts (Redis)
# ---------------------------------------------------------------------------


async def _read_counts(model: str, params: RoutingParams) -> tuple[int, int, int]:
    """Sum (success, failure, reject) over the rolling window. (0,0,0) on any error."""
    cache_key = f"counts:{model}"
    cached = _l1_get(cache_key)
    if cached is not None:
        return cached

    counts = (0, 0, 0)
    r = get_redis_client()
    if r is not None:
        try:
            now_bucket = int(time.time() // params.bucket_s)
            succ = fail = rej = 0
            for i in range(params.num_buckets):
                h = await r.hgetall(_stat_key(model, now_bucket - i))
                if h:
                    succ += int(h.get("success", 0) or 0)
                    fail += int(h.get("failure", 0) or 0)
                    rej += int(h.get("reject", 0) or 0)
            counts = (succ, fail, rej)
        except Exception:
            logger.debug("_read_counts failed for %s", model, exc_info=True)
            counts = (0, 0, 0)
    _l1_set(cache_key, counts)
    return counts


async def _record(model: str, field: str, params: RoutingParams) -> None:
    """Increment one stat field for the current bucket. Never raises."""
    r = get_redis_client()
    if r is None:
        return
    try:
        key = _stat_key(model, int(time.time() // params.bucket_s))
        await r.hincrby(key, field, 1)
        await r.expire(key, params.stat_ttl_s)
        _l1.pop(f"counts:{model}", None)
    except Exception:
        logger.debug("_record %s/%s failed", model, field, exc_info=True)


# ---------------------------------------------------------------------------
# Public record API (caller classifies the outcome in infra.llm)
# ---------------------------------------------------------------------------


async def record_success(model: str, params: Optional[RoutingParams] = None) -> None:
    await _record(model, "success", params or load_params())


async def record_failure(model: str, params: Optional[RoutingParams] = None) -> None:
    """Real failure (5xx/timeout/conn): lowers health."""
    await _record(model, "failure", params or load_params())


async def record_reject(model: str, params: Optional[RoutingParams] = None) -> None:
    """429: freeze the model's capacity group (with jitter) + count for QPS/ceiling.

    Does NOT lower health (429 is a capacity signal, not a quality signal).
    """
    params = params or load_params()
    await _record(model, "reject", params)
    await _freeze_group(group_of(model), params)


# ---------------------------------------------------------------------------
# Freeze (per-group, TTL marker)
# ---------------------------------------------------------------------------


async def _freeze_group(group: str, params: RoutingParams) -> None:
    """Freeze a capacity group for ``cooldown_s + rand(0, jitter)`` seconds. Never raises."""
    ttl = params.cooldown_s + random.uniform(0, max(0, params.cooldown_jitter_s))
    ttl_i = max(1, int(round(ttl)))
    r = get_redis_client()
    if r is not None:
        try:
            await r.set(_freeze_key(group), "1", ex=ttl_i)
            _l1.pop(f"freeze:{group}", None)
            return
        except Exception:
            logger.debug("_freeze_group redis failed for %s", group, exc_info=True)
    # fail-open: process-local freeze
    _local_freeze[group] = time.monotonic() + ttl_i


async def freeze_remaining(group: str, params: Optional[RoutingParams] = None) -> int:
    """Remaining freeze seconds for a group (0 if not frozen). Never raises."""
    cache_key = f"freeze:{group}"
    cached = _l1_get(cache_key)
    if cached is not None:
        return cached

    remaining = 0
    r = get_redis_client()
    if r is not None:
        try:
            ttl = await r.ttl(_freeze_key(group))
            remaining = ttl if isinstance(ttl, int) and ttl > 0 else 0
        except Exception:
            logger.debug("freeze_remaining redis failed for %s", group, exc_info=True)
            remaining = 0
    else:
        exp = _local_freeze.get(group)
        if exp is not None:
            rem = exp - time.monotonic()
            if rem > 0:
                remaining = int(math.ceil(rem))
            else:
                _local_freeze.pop(group, None)
    _l1_set(cache_key, remaining)
    return remaining


async def is_frozen(group: str, params: Optional[RoutingParams] = None) -> bool:
    return await freeze_remaining(group, params) > 0


# ---------------------------------------------------------------------------
# Health + QPS (derived)
# ---------------------------------------------------------------------------


async def health_of(model: str, params: Optional[RoutingParams] = None) -> float:
    """Rolling real-failure success rate in ``[0,1]``.

    ``n = success + failure`` (reject excluded). ``n < min_samples`` → ``1.0``
    (treat unproven models as healthy to avoid starvation). Otherwise
    ``success / n``.
    """
    params = params or load_params()
    succ, fail, _ = await _read_counts(model, params)
    n = succ + fail
    if n < params.min_samples:
        return 1.0
    return succ / n if n > 0 else 1.0


async def is_healthy(model: str, params: Optional[RoutingParams] = None) -> bool:
    params = params or load_params()
    return await health_of(model, params) >= params.unhealthy_threshold


async def qps_of(model: str, params: Optional[RoutingParams] = None) -> float:
    """Approx current QPS for a model over the rolling window."""
    params = params or load_params()
    succ, fail, rej = await _read_counts(model, params)
    return (succ + fail + rej) / max(1, params.window_s)


# ---------------------------------------------------------------------------
# Selection (select == fallback, differ only by ``tried``)
# ---------------------------------------------------------------------------


async def pick(
    ordered_candidates: list[str],
    tried: Optional[Iterable[str]] = None,
    params: Optional[RoutingParams] = None,
) -> Optional[str]:
    """Pick the first usable model from an ordered candidate list.

    Order is priority. Skip already-tried and frozen models. Among the rest:
    return the first **healthy** one; if none is healthy (but some are not
    frozen) return the **highest-health** one (best-effort — not rate-limited,
    a call may still succeed). Return ``None`` only when every candidate is
    tried or frozen (→ caller fast-fails).
    """
    if not ordered_candidates:
        return None
    params = params or load_params()
    tried_set = set(tried or ())

    avail: list[str] = []
    for model in ordered_candidates:
        if not model or model in tried_set:
            continue
        if await is_frozen(group_of(model), params):
            continue
        avail.append(model)
    if not avail:
        return None

    best_unhealthy: Optional[str] = None
    best_health = -1.0
    for model in avail:
        h = await health_of(model, params)
        if h >= params.unhealthy_threshold:
            return model  # first healthy, by order
        if h > best_health:
            best_health = h
            best_unhealthy = model
    # all unhealthy but none frozen → best-effort highest-health
    return best_unhealthy


# ---------------------------------------------------------------------------
# Snapshot (ops debug)
# ---------------------------------------------------------------------------


async def snapshot(models: Iterable[str]) -> dict[str, Any]:
    """Real-time routing state for the ops endpoint. Never raises."""
    params = load_params()
    model_list = [m for m in dict.fromkeys(models) if m]

    models_out: list[dict[str, Any]] = []
    groups: dict[str, dict[str, Any]] = {}
    for model in model_list:
        read_error = False
        try:
            succ, fail, rej = await _read_counts(model, params)
            n = succ + fail
            health = 1.0 if n < params.min_samples else (succ / n if n > 0 else 1.0)
            qps = (succ + fail + rej) / max(1, params.window_s)
        except Exception:
            succ = fail = rej = 0
            health, qps = 1.0, 0.0
            read_error = True
        if not read_error and succ == 0 and fail == 0 and rej == 0:
            continue
        group = group_of(model)
        entry: dict[str, Any] = {
            "model": model,
            "capacity_group": group,
            "success": succ,
            "failure": fail,
            "reject": rej,
            "health": health,
            "healthy": health >= params.unhealthy_threshold,
            "qps": qps,
        }
        if read_error:
            entry["error"] = True
        models_out.append(entry)
        groups.setdefault(group, {"success": 0, "failure": 0, "reject": 0})
        groups[group]["success"] += succ
        groups[group]["failure"] += fail
        groups[group]["reject"] += rej

    groups_out: list[dict[str, Any]] = []
    for group, agg in groups.items():
        try:
            remaining = await freeze_remaining(group, params)
        except Exception:
            remaining = 0
        total = agg["success"] + agg["failure"] + agg["reject"]
        groups_out.append(
            {
                "capacity_group": group,
                "frozen": remaining > 0,
                "freeze_remaining_s": remaining,
                "qps": total / max(1, params.window_s),
                "reject": agg["reject"],
            }
        )

    return {"models": models_out, "groups": groups_out, "params": asdict(params)}
