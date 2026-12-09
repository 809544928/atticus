"""Collect recent Langfuse traces and persist them to InfluxDB.

Scheduled by the Yjob handler at
``executor/handlers/langfuse_trace_collect_handler.py``. The handler
controls *frequency*; a *lookback window* is passed in via Yjob params
(see the handler docstring for the contract).

For each trace in the window we:

1. Fetch traces via ``LangfuseClient.list_traces`` (paged).
2. Fetch error observations in the same window via
   ``LangfuseClient.list_observations(level="ERROR")`` to identify which
   traces contain at least one error (the primary failure signal, since
   the trace payload itself doesn't expose a top-level ``level`` field).
3. Convert each trace into one ``InfluxPoint`` and emit via
   ``metrics.langfuse_traces.emit``.

Write is fire-and-forget — the ``InfluxWriter`` queues points without
blocking. Collector runtime is dominated by Langfuse HTTP calls, not
by Influx.

Known v1 limitations:

- ``source`` is derived from ``trace.tags`` by matching against the
  known ``KNOWN_SOURCES`` set; traces without a source tag fall back to
  ``unknown``. ``BaseAgent._build_config`` automatically injects
  ``context["source"]`` into Langfuse tags at trace creation time.
- ``model`` is not available at the trace level, so we write
  ``unknown``. v2 could aggregate models from observations.
- ``is_failed`` uses the "any ERROR observation under this trace"
  signal. A trace that failed without emitting an ERROR observation
  (e.g. early crash before the first observation) will be under-counted.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

import httpx

from atticus.infra.metrics import langfuse_traces as _metric
from atticus.tools.langfuse_query.client import get_langfuse_client

logger = logging.getLogger(__name__)


_PAGE_LIMIT = 100
_MAX_TRACE_PAGES = 50  # absolute safety cap: 50 * 100 = 5000 traces per run
_MAX_OBSERVATION_PAGES = 20


def _is_rate_limit_error(observation: dict[str, Any]) -> bool:
    """Return True if the observation is a 429 / rate-limit error.

    These are transient provider-side throttles (e.g. Anthropic daily token
    quota) handled by automatic fallback — not genuine trace failures.
    """
    msg = str(observation.get("statusMessage") or "")
    if not msg:
        return False
    msg_lower = msg.lower()
    return "429" in msg_lower or "rate limit" in msg_lower or "too many tokens" in msg_lower


KNOWN_SOURCES: set[str] = {
    "chat_send",
    "alert_analysis",
    "alert_reanalyze",
    "alert_discuss",
    "alert_dryrun",
    "inspection",
    "inspection_discuss",
    "inspection_dryrun",
    "sop_harness",
    "inspection_harness",
    "agent_harness",
    "quality_risk",
    "quality_risk_discuss",
    "trace_recovery",
    "agent_run",
}


@dataclass
class CollectResult:
    """Outcome of one ``collect_window`` invocation — suitable for logging."""

    window_start: datetime
    window_end: datetime
    traces_scanned: int = 0
    traces_emitted: int = 0
    error_observations_scanned: int = 0
    failed_trace_ids: int = 0
    skipped_without_time: int = 0
    langfuse_enabled: bool = True
    # Mongo cost 旁路写入：collect_window 末尾批量回写 request_logs.llm_cost。
    # ``mongo_cost_modified=None`` 表示 MongoDB 不可用（store.bulk_set_llm_cost 返
    # 回 None），与"匹配 0 条"区分。
    mongo_cost_ops: int = 0
    mongo_cost_modified: Optional[int] = 0


def _parse_langfuse_datetime(val: Any) -> Optional[datetime]:
    """Parse an ISO-8601 string (trace.timestamp / trace.startTime) → tz-aware UTC datetime."""
    if val is None:
        return None
    if isinstance(val, datetime):
        dt = val
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    s = str(val).strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


def _pick_source_from_tags(tags: Any) -> str:
    """Best-effort source inference from ``trace.tags``.

    Returns the first known source present, otherwise ``unknown``.
    """
    if not isinstance(tags, list):
        return "unknown"
    for t in tags:
        s = str(t).strip()
        if s in KNOWN_SOURCES:
            return s
    return "unknown"


def _read_env_tag() -> str:
    """Best-effort env tag. Uses ``APP_ENV`` env var if present, else ``prod``."""
    import os

    return os.environ.get("APP_ENV", "").strip() or "prod"


async def _fetch_failed_trace_ids(
    start: datetime,
    end: datetime,
    *,
    max_pages: int = _MAX_OBSERVATION_PAGES,
) -> tuple[set[str], int]:
    """Return ``(failed_trace_ids, observations_scanned)``.

    Queries Langfuse observations with ``level=ERROR`` and collects the
    owning ``traceId`` values. Pagination terminates early on:

    - empty ``data``
    - reaching ``meta.totalPages``
    - ``max_pages`` (safety cap)
    """
    client = get_langfuse_client()
    if client is None:
        return set(), 0

    failed: set[str] = set()
    observations_scanned = 0
    page = 1
    while page <= max_pages:
        try:
            data = await client.list_observations(
                from_start_time=start.isoformat(),
                to_start_time=end.isoformat(),
                page=page,
                limit=_PAGE_LIMIT,
                level="ERROR",
            )
        except httpx.HTTPError as e:
            logger.warning(
                "langfuse_trace_collector: list_observations page=%d http error: %s",
                page,
                e,
            )
            break
        except Exception:
            logger.warning(
                "langfuse_trace_collector: list_observations page=%d unexpected error",
                page,
                exc_info=True,
            )
            break

        rows = data.get("data") or []
        if not rows:
            break
        observations_scanned += len(rows)
        for obs in rows:
            tid = (obs.get("traceId") or "").strip()
            if not tid:
                continue
            if _is_rate_limit_error(obs):
                continue
            failed.add(tid)

        meta = data.get("meta") or {}
        if page >= int(meta.get("totalPages") or 1):
            break
        page += 1
    return failed, observations_scanned


def _emit_one_trace(
    trace: dict[str, Any],
    *,
    failed_trace_ids: set[str],
    high_cost_threshold_usd: float,
    long_trace_threshold_s: float,
    env_tag: str,
    mongo_cost_ops: list[tuple[str, float]],
) -> bool:
    """Convert a trace into an Influx point and emit. Returns True on emit.

    cost_usd > 0 的 trace 会被收集到 ``mongo_cost_ops``，由 ``collect_window``
    末尾统一 bulk_write 到 ``request_logs.llm_cost``。0 cost 的 trace（缓存命中、
    非 LLM trace）不写 Mongo，保持 ``llm_cost`` 字段语义干净："存在即有花费"。
    """
    tid = (trace.get("id") or "").strip()
    if not tid:
        return False

    start_dt = _parse_langfuse_datetime(trace.get("timestamp"))
    if start_dt is None:
        return False

    try:
        latency_s = float(trace.get("latency") or 0.0)
    except (TypeError, ValueError):
        latency_s = 0.0
    latency_ms = latency_s * 1000.0

    try:
        cost_usd = float(trace.get("totalCost") or 0.0)
    except (TypeError, ValueError):
        cost_usd = 0.0

    is_failed = tid in failed_trace_ids
    is_high_cost = (cost_usd > 0.0) and (cost_usd >= high_cost_threshold_usd)
    is_long_trace = (latency_s > 0.0) and (latency_s >= long_trace_threshold_s)

    source = _pick_source_from_tags(trace.get("tags"))
    agent_name = trace.get("name") or None

    _metric.emit(
        trace_id=tid,
        start_time_ns=int(start_dt.timestamp() * 1_000_000_000),
        latency_ms=latency_ms,
        source=source,
        agent_name=agent_name,
        model=None,
        env=env_tag,
        status="failed" if is_failed else "success",
        cost_usd=cost_usd,
        input_tokens=None,
        output_tokens=None,
        observation_count=None,
        is_failed=is_failed,
        is_high_cost=is_high_cost,
        is_long_trace=is_long_trace,
    )
    if cost_usd > 0.0:
        mongo_cost_ops.append((tid, cost_usd))
    return True


def _get_thresholds() -> tuple[float, float]:
    """Read ``high_cost`` and ``long_trace`` thresholds from the quality-risk config.

    We intentionally reuse the same config keys so that a single change
    affects both the quality-risk scanner and the new metrics; that keeps
    the "abnormal" definition consistent across the product.
    """
    try:
        from atticus.services.quality_risk_service import get_thresholds

        thr = get_thresholds() or {}
        return float(thr.get("trace_cost_usd") or 7.0), float(thr.get("trace_duration_s") or 1800.0)
    except Exception:
        logger.debug(
            "langfuse_trace_collector: failed to read quality_risk thresholds, using defaults",
            exc_info=True,
        )
        return 7.0, 1800.0


async def collect_window(start: datetime, end: datetime) -> CollectResult:
    """Fetch Langfuse traces in ``[start, end)`` and emit one Influx point each.

    Both bounds are tz-aware datetimes in any time zone (they're sent to
    Langfuse as ISO-8601). The function **never raises** — any error is
    logged and reflected in ``CollectResult`` counters; callers (the
    Yjob handler) should just log and move on.
    """
    result = CollectResult(window_start=start, window_end=end)

    client = get_langfuse_client()
    if client is None:
        result.langfuse_enabled = False
        logger.info("langfuse_trace_collector: Langfuse disabled, skipping window")
        return result

    failed_trace_ids, obs_scanned = await _fetch_failed_trace_ids(start, end)
    result.error_observations_scanned = obs_scanned
    result.failed_trace_ids = len(failed_trace_ids)

    high_cost_usd, long_trace_s = _get_thresholds()
    env_tag = _read_env_tag()
    mongo_cost_ops: list[tuple[str, float]] = []

    page = 1
    while page <= _MAX_TRACE_PAGES:
        try:
            data = await client.list_traces(
                from_timestamp=start.isoformat(),
                to_timestamp=end.isoformat(),
                page=page,
                limit=_PAGE_LIMIT,
            )
        except httpx.HTTPError as e:
            logger.warning(
                "langfuse_trace_collector: list_traces page=%d http error: %s",
                page,
                e,
            )
            break
        except Exception:
            logger.warning(
                "langfuse_trace_collector: list_traces page=%d unexpected error",
                page,
                exc_info=True,
            )
            break

        traces = data.get("data") or []
        if not traces:
            break

        for t in traces:
            result.traces_scanned += 1
            try:
                if _emit_one_trace(
                    t,
                    failed_trace_ids=failed_trace_ids,
                    high_cost_threshold_usd=high_cost_usd,
                    long_trace_threshold_s=long_trace_s,
                    env_tag=env_tag,
                    mongo_cost_ops=mongo_cost_ops,
                ):
                    result.traces_emitted += 1
                else:
                    result.skipped_without_time += 1
            except Exception:
                logger.debug(
                    "langfuse_trace_collector: emit failed for trace=%s",
                    (t or {}).get("id"),
                    exc_info=True,
                )

        meta = data.get("meta") or {}
        if page >= int(meta.get("totalPages") or 1):
            break
        page += 1

    # 旁路写入 Mongo request_logs.llm_cost；按 trace_id update, upsert=False。
    # 即使整体失败也只 warning，不影响 InfluxDB 主写。
    if mongo_cost_ops:
        result.mongo_cost_ops = len(mongo_cost_ops)
        try:
            from atticus.infra.database import RequestLogStore

            result.mongo_cost_modified = await RequestLogStore().bulk_set_llm_cost(
                mongo_cost_ops
            )
        except Exception:
            logger.warning(
                "langfuse_trace_collector: bulk_set_llm_cost raised (ops=%d)",
                len(mongo_cost_ops),
                exc_info=True,
            )

    if result.mongo_cost_modified is None:
        mongo_cost_label = f"unavailable/{result.mongo_cost_ops}"
    else:
        mongo_cost_label = f"{result.mongo_cost_modified}/{result.mongo_cost_ops}"
    logger.info(
        "langfuse_trace_collector: window=[%s, %s) scanned=%d emitted=%d "
        "failed_traces=%d err_obs=%d skipped=%d mongo_cost=%s",
        start.isoformat(),
        end.isoformat(),
        result.traces_scanned,
        result.traces_emitted,
        result.failed_trace_ids,
        result.error_observations_scanned,
        result.skipped_without_time,
        mongo_cost_label,
    )
    return result
