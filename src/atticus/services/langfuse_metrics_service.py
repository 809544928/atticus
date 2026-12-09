"""Langfuse metrics proxy service for the dashboard.

Fetches token usage, model distribution, trace counts, and latency
from the Langfuse API. Results are cached in-memory.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from typing import Any, Optional

import httpx

from atticus.infra.observability import is_langfuse_enabled

logger = logging.getLogger(__name__)


async def _safe_fetch(coro, label: str) -> Any:
    import time as _time
    _t = _time.monotonic()
    try:
        result = await coro
        logger.info("[langfuse] %s took %.0fms", label, (_time.monotonic() - _t) * 1000)
        return result
    except Exception:
        logger.warning("[langfuse] %s failed after %.0fms", label, (_time.monotonic() - _t) * 1000, exc_info=True)
        return None

_cache: dict[str, tuple[float, Any]] = {}
_CACHE_TTL = 300  # 5 minutes


def _cache_get(key: str) -> Optional[Any]:
    entry = _cache.get(key)
    if entry is None:
        return None
    ts, value = entry
    if time.monotonic() - ts > _CACHE_TTL:
        del _cache[key]
        return None
    return value


def _cache_set(key: str, value: Any) -> None:
    _cache[key] = (time.monotonic(), value)


def _get_langfuse_api_base() -> tuple[str, dict[str, str]]:
    """Return (base_url, auth_headers) for Langfuse REST API."""
    from atticus.infra.config import dynamic_settings
    host = (dynamic_settings.langfuse_host or "").rstrip("/")
    public_key = dynamic_settings.langfuse_public_key or ""
    secret_key = dynamic_settings.langfuse_secret_key or ""
    return host, {"Authorization": f"Basic {_basic_auth(public_key, secret_key)}"}


def _basic_auth(public_key: str, secret_key: str) -> str:
    import base64
    credentials = f"{public_key}:{secret_key}"
    return base64.b64encode(credentials.encode()).decode()


async def get_langfuse_metrics(
    start: datetime,
    end: datetime,
) -> dict[str, Any]:
    """Fetch aggregated LLM metrics from Langfuse for the dashboard.

    Returns a dict with:
    - enabled: bool
    - trace_count, total_tokens, input_tokens, output_tokens, total_cost
    - avg_latency_ms: average trace latency in milliseconds
    - model_distribution: list[{model, count, tokens}]
    - daily_usage: list[{date, traces, tokens}]
    """
    if not is_langfuse_enabled():
        return {"enabled": False}

    cache_key = f"langfuse_metrics:{start.isoformat()}:{end.isoformat()}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    result: dict[str, Any] = {"enabled": True}

    latency_result, daily_result = await asyncio.gather(
        _safe_fetch(_fetch_trace_latency(start, end), "trace_latency"),
        _safe_fetch(_fetch_daily_usage(start, end), "daily_usage"),
    )

    daily_rows = daily_result if daily_result else []
    result.update(_aggregate_daily_metrics(daily_rows))
    result["avg_latency_ms"] = latency_result
    result["daily_usage"] = daily_rows

    _cache_set(cache_key, result)
    return result


def _aggregate_daily_metrics(daily_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate Daily Metrics API response into totals + model distribution.

    Each row from /api/public/metrics/daily looks like:
      { "date": "...", "countTraces": N, "countObservations": N, "totalCost": F,
        "usage": [{"model": "...", "inputUsage": N, "outputUsage": N,
                    "totalUsage": N, "countTraces": N, "totalCost": F}, ...] }
    """
    total_traces = 0
    total_observations = 0
    total_input = 0
    total_output = 0
    total_cost = 0.0
    model_stats: dict[str, dict[str, int | float]] = {}

    for day in daily_rows:
        total_traces += day.get("countTraces", 0) or 0
        total_observations += day.get("countObservations", 0) or 0
        total_cost += float(day.get("totalCost", 0) or 0)

        for m in (day.get("usage") or []):
            model = m.get("model") or "_unknown"
            inp = m.get("inputUsage", 0) or 0
            out = m.get("outputUsage", 0) or 0
            obs_count = m.get("countObservations", 0) or 0
            if model not in model_stats:
                model_stats[model] = {"count": 0, "tokens": 0}
            model_stats[model]["count"] += obs_count
            model_stats[model]["tokens"] += inp + out
            total_input += inp
            total_output += out

    model_distribution = sorted(
        [{"model": k, "count": int(v["count"]), "tokens": int(v["tokens"])} for k, v in model_stats.items()],
        key=lambda x: -x["tokens"],
    )

    return {
        "trace_count": total_traces,
        "total_tokens": total_input + total_output,
        "input_tokens": total_input,
        "output_tokens": total_output,
        "total_cost": round(total_cost, 4),
        "model_distribution": model_distribution,
    }


async def _fetch_trace_latency(
    start: datetime,
    end: datetime,
) -> Optional[float]:
    """Fetch average trace latency via Langfuse Metrics API v1.

    Returns average latency in milliseconds, or None if unavailable.
    """
    host, headers = _get_langfuse_api_base()
    if not host:
        return None

    query_obj = {
        "view": "traces",
        "metrics": [{"measure": "latency", "aggregation": "avg"}],
        "dimensions": [],
        "filters": [],
        "fromTimestamp": start.isoformat(),
        "toTimestamp": end.isoformat(),
    }

    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            resp = await client.get(
                f"{host}/api/public/metrics",
                headers=headers,
                params={"query": json.dumps(query_obj)},
            )
            resp.raise_for_status()
            data = resp.json()
            rows = data.get("data", [])
            if rows:
                val = rows[0].get("avg_latency")
                if val is not None:
                    return round(float(val), 1)
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                logger.debug("Langfuse Metrics API v1 not available (404)")
            else:
                raise
    return None


async def _fetch_daily_usage(
    start: datetime,
    end: datetime,
) -> list[dict[str, Any]]:
    """Fetch daily token usage from Langfuse /api/public/metrics/daily endpoint."""
    host, headers = _get_langfuse_api_base()
    if not host:
        return []

    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            params = {
                "fromTimestamp": start.isoformat(),
                "toTimestamp": end.isoformat(),
                "limit": 50,
            }
            resp = await client.get(
                f"{host}/api/public/metrics/daily",
                headers=headers,
                params=params,
            )
            resp.raise_for_status()
            data = resp.json()
            return data.get("data", data) if isinstance(data, dict) else data
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                logger.debug("Langfuse /api/public/metrics/daily not available (404)")
                return []
            raise
