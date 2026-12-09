"""Quality-risk scanning phase — ``collect_candidates``.

Single-pass stream through Langfuse public API:
- ``GET /api/public/traces`` (paginated): spot LONG_TRACE / HIGH_COST_TRACE and
  accumulate per-session totals in-memory.
- ``GET /api/public/observations?type=SPAN``: spot LONG_TOOL_CALL over SPAN
  observations in the same window.

Rule-based triage happens inline: self-generated traces (``quality_risk`` tag)
are dropped, same-trace multi-violation rows are merged, per-session cost
overages produce a session-level candidate, blacklist filters, and a severity
cap enforce the configured ``max_candidates``.

Emits a ``ScanResult`` with ranked ``CaseSummary`` items that feed directly
into the Analyst Agent's initial query.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from typing import Any

import httpx

from atticus.infra.observability import is_langfuse_enabled
from atticus.models.quality_risk_schemas import (
    AnomalyStats,
    CaseSummary,
    RiskLevel,
    RiskType,
    ScanResult,
)
from atticus.tools.langfuse_query.client import get_langfuse_client

logger = logging.getLogger(__name__)

# -----------------------------------------------------------------------------
# Thresholds / configuration
# -----------------------------------------------------------------------------

_DEFAULT_TRACE_DURATION_S = 1800  # 30min
_DEFAULT_TOOL_CALL_DURATION_S = 60
_DEFAULT_GENERATION_DURATION_S = 120  # 模型思考超过 2min 视为异常
_DEFAULT_TRACE_COST_USD = 7.0
_DEFAULT_SESSION_COST_USD = 14.0
_DEFAULT_MAX_CANDIDATES = 20

_SELF_TAG = "quality_risk"
_MAX_SCAN_PAGES = 10


def get_thresholds() -> dict[str, Any]:
    """Read quality risk thresholds & filters from config centre."""
    from atticus.infra.config import get_config_value

    raw = get_config_value("quality_risk_thresholds", "{}")
    cfg: dict[str, Any] = {}
    if isinstance(raw, str):
        try:
            cfg = json.loads(raw)
        except (ValueError, TypeError):
            pass
    elif isinstance(raw, dict):
        cfg = raw

    def _float(key: str, default: float) -> float:
        try:
            return float(cfg.get(key, default))
        except (TypeError, ValueError):
            return default

    def _int(key: str, default: int) -> int:
        try:
            return int(cfg.get(key, default))
        except (TypeError, ValueError):
            return default

    def _list(key: str) -> list[str]:
        raw_val = cfg.get(key, [])
        if isinstance(raw_val, list):
            return [str(x).strip() for x in raw_val if str(x).strip()]
        return []

    return {
        "trace_duration_s": _float("trace_duration_s", _DEFAULT_TRACE_DURATION_S),
        "tool_call_duration_s": _float("tool_call_duration_s", _DEFAULT_TOOL_CALL_DURATION_S),
        "generation_duration_s": _float("generation_duration_s", _DEFAULT_GENERATION_DURATION_S),
        "trace_cost_usd": _float("trace_cost_usd", _DEFAULT_TRACE_COST_USD),
        "session_cost_usd": _float("session_cost_usd", _DEFAULT_SESSION_COST_USD),
        "max_candidates": _int("max_candidates", _DEFAULT_MAX_CANDIDATES),
        "agent_name_blacklist": _list("agent_name_blacklist"),
        "user_id_blacklist": _list("user_id_blacklist"),
    }


# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------


def _parse_langfuse_datetime(val: Any) -> datetime | None:
    """Parse Langfuse API date-time; return naive UTC datetime or None."""
    if val is None:
        return None
    if isinstance(val, datetime):
        dt = val
        if dt.tzinfo is not None:
            return dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    s = str(val).strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is not None:
            return dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    except (ValueError, TypeError):
        return None


def _is_self_generated_trace(trace: dict[str, Any]) -> bool:
    tags = trace.get("tags")
    if isinstance(tags, list) and _SELF_TAG in tags:
        return True
    return False


def _severity_level(value: float, threshold: float) -> RiskLevel:
    if threshold and value >= threshold * 2:
        return RiskLevel.CRITICAL
    return RiskLevel.WARNING


def _severity_score(value: float, threshold: float) -> float:
    """Ratio over threshold; 1.0 = exactly at threshold, 2.0 = 2x over."""
    if threshold <= 0:
        return 0.0
    return round(value / threshold, 4)


def _is_rate_limit_error(observation: dict[str, Any]) -> bool:
    """Return True if the observation is a 429 / rate-limit error.

    These are transient provider-side throttles (e.g. Anthropic daily token
    quota) that are typically handled by automatic fallback.  They flood the
    candidate list when a provider quota is exhausted and add no diagnostic
    value, so we skip them in both the quality-risk scan and the trace-level
    failure metric.
    """
    msg = str(observation.get("statusMessage") or "")
    if not msg:
        return False
    msg_lower = msg.lower()
    return "429" in msg_lower or "rate limit" in msg_lower or "too many tokens" in msg_lower


def _build_langfuse_deeplink(entity: str, entity_id: str) -> str:
    """Build UI deep-link; delegated to quality_risk_scan for shared use.

    Kept here as a thin import to avoid a circular import at service import
    time — we only resolve it when assembling CaseSummary output.
    """
    from atticus.services.quality_risk_scan import build_langfuse_url

    return build_langfuse_url(entity, entity_id)


# -----------------------------------------------------------------------------
# Self-trace exclusion (avoid feedback loop on our own Analyst runs)
# -----------------------------------------------------------------------------


async def _fetch_self_trace_ids(start: datetime, end: datetime) -> set[str]:
    """Pre-fetch trace IDs tagged ``quality_risk`` in the scan window so we can
    exclude them from the observations-phase long-tool scan (observations API
    doesn't surface tags)."""
    client = get_langfuse_client()
    if client is None:
        return set()

    ids: set[str] = set()
    page = 1
    while page <= _MAX_SCAN_PAGES:
        try:
            data = await client.list_traces(
                from_timestamp=start.isoformat(),
                to_timestamp=end.isoformat(),
                page=page,
                limit=100,
                tags=_SELF_TAG,
            )
        except httpx.HTTPError:
            logger.debug("_fetch_self_trace_ids: page %d failed", page, exc_info=True)
            break
        traces = data.get("data") or []
        if not traces:
            break
        for t in traces:
            tid = (t.get("id") or "").strip()
            if tid:
                ids.add(tid)
        meta = data.get("meta") or {}
        if page >= meta.get("totalPages", 1):
            break
        page += 1
    logger.info("[quality_risk] found %d self-generated traces to exclude", len(ids))
    return ids


# -----------------------------------------------------------------------------
# Streaming trace scan: collects aggregates (no intermediate full list)
# -----------------------------------------------------------------------------


class _TraceAggregator:
    """Accumulates per-trace state during the streaming scan.

    Session scanning is handled independently via ``_scan_sessions()``.
    """

    def __init__(self, thresholds: dict[str, Any]):
        self.thr = thresholds
        self.trace_cases: dict[str, dict[str, Any]] = {}
        self.stats = AnomalyStats()
        self.traces_scanned = 0

    def consume_trace(self, trace: dict[str, Any]) -> None:
        self.traces_scanned += 1

        tid = (trace.get("id") or "").strip()
        if not tid:
            return

        latency = trace.get("latency")
        cost = float(trace.get("totalCost") or 0.0)
        sid = (trace.get("sessionId") or "").strip() or None
        agent_name = trace.get("name")
        user_id = trace.get("userId")
        ts = _parse_langfuse_datetime(trace.get("timestamp"))

        dur_thr = self.thr["trace_duration_s"]
        cost_thr = self.thr["trace_cost_usd"]

        risk_types: list[str] = []
        key_metrics: dict[str, Any] = {}
        severity = 0.0

        # LONG_TRACE
        if latency is not None:
            try:
                lat_s = float(latency)
            except (TypeError, ValueError):
                lat_s = 0.0
            if lat_s > dur_thr:
                risk_types.append(RiskType.LONG_TRACE.value)
                key_metrics["latency_s"] = round(lat_s, 1)
                severity = max(severity, _severity_score(lat_s, dur_thr))
                self.stats.long_traces += 1

        # HIGH_COST_TRACE
        if cost >= cost_thr:
            risk_types.append(RiskType.HIGH_COST_TRACE.value)
            key_metrics["cost_usd"] = round(cost, 4)
            severity = max(severity, _severity_score(cost, cost_thr))
            self.stats.high_cost_traces += 1

        if risk_types:
            existing = self.trace_cases.get(tid)
            case_event_at = ts
            level = _severity_level(severity, 1.0)  # severity is already a ratio
            if existing is None:
                self.trace_cases[tid] = {
                    "ticket_id": tid,
                    "entity": "trace",
                    "risk_types": risk_types,
                    "risk_level": level,
                    "severity_score": severity,
                    "agent_name": agent_name,
                    "user_id": user_id,
                    "session_id": sid,
                    "key_metrics": key_metrics,
                    "triggered_at": case_event_at,
                }
            else:
                merged_types = existing["risk_types"]
                for rt in risk_types:
                    if rt not in merged_types:
                        merged_types.append(rt)
                existing["key_metrics"].update(key_metrics)
                existing["severity_score"] = max(existing["severity_score"], severity)
                existing["risk_level"] = _severity_level(existing["severity_score"], 1.0)
                if not existing.get("triggered_at") and case_event_at:
                    existing["triggered_at"] = case_event_at

    def _merge_observation_signal(
        self,
        *,
        trace_id: str,
        observation: dict[str, Any],
        risk_type: RiskType,
        severity: float,
        level: RiskLevel,
        key_metrics: dict[str, Any],
    ) -> None:
        """Attach any observation-derived signal to a trace case (create or merge)."""
        obs_ts = _parse_langfuse_datetime(observation.get("startTime")) or _parse_langfuse_datetime(
            observation.get("endTime")
        )
        existing = self.trace_cases.get(trace_id)
        if existing is None:
            self.trace_cases[trace_id] = {
                "ticket_id": trace_id,
                "entity": "trace",
                "risk_types": [risk_type.value],
                "risk_level": level,
                "severity_score": severity,
                "agent_name": None,
                "user_id": observation.get("userId"),
                "session_id": observation.get("sessionId"),
                "key_metrics": dict(key_metrics),
                "triggered_at": obs_ts,
            }
            return
        if risk_type.value not in existing["risk_types"]:
            existing["risk_types"].append(risk_type.value)
        # merge numeric key metrics: keep the max for latency-like fields
        for k, v in key_metrics.items():
            prev = existing["key_metrics"].get(k)
            if isinstance(v, (int, float)) and isinstance(prev, (int, float)):
                existing["key_metrics"][k] = max(prev, v)
            else:
                existing["key_metrics"][k] = v
        existing["severity_score"] = max(existing["severity_score"], severity)
        existing["risk_level"] = _severity_level(existing["severity_score"], 1.0)
        if not existing.get("triggered_at") and obs_ts:
            existing["triggered_at"] = obs_ts

    def merge_long_tool(
        self,
        *,
        trace_id: str,
        observation: dict[str, Any],
    ) -> None:
        """Attach a LONG_TOOL_CALL signal."""
        tool_thr = self.thr["tool_call_duration_s"]
        lat = observation.get("latency")
        try:
            lat_s = float(lat) if lat is not None else 0.0
        except (TypeError, ValueError):
            return
        if lat_s <= tool_thr:
            return

        self.stats.long_tool_calls += 1
        name = observation.get("name") or observation.get("type") or "observation"
        severity = _severity_score(lat_s, tool_thr)
        level = _severity_level(severity, 1.0)
        self._merge_observation_signal(
            trace_id=trace_id,
            observation=observation,
            risk_type=RiskType.LONG_TOOL_CALL,
            severity=severity,
            level=level,
            key_metrics={
                "slowest_tool_latency_s": round(lat_s, 1),
                "slowest_tool_name": name,
            },
        )

    def merge_long_generation(
        self,
        *,
        trace_id: str,
        observation: dict[str, Any],
    ) -> None:
        """Attach a LONG_GENERATION signal (slow LLM call)."""
        gen_thr = self.thr["generation_duration_s"]
        lat = observation.get("latency")
        try:
            lat_s = float(lat) if lat is not None else 0.0
        except (TypeError, ValueError):
            return
        if lat_s <= gen_thr:
            return

        self.stats.long_generations += 1
        name = observation.get("name") or observation.get("model") or "generation"
        severity = _severity_score(lat_s, gen_thr)
        level = _severity_level(severity, 1.0)
        self._merge_observation_signal(
            trace_id=trace_id,
            observation=observation,
            risk_type=RiskType.LONG_GENERATION,
            severity=severity,
            level=level,
            key_metrics={
                "slowest_generation_latency_s": round(lat_s, 1),
                "slowest_generation_name": name,
            },
        )

    def merge_trace_failed(
        self,
        *,
        trace_id: str,
        observation: dict[str, Any],
    ) -> None:
        """Attach a TRACE_FAILED signal when any observation has level=ERROR.

        Dedup via ``risk_types``: one trace counts once toward ``trace_failed``.
        """
        existing = self.trace_cases.get(trace_id)
        if existing is not None and RiskType.TRACE_FAILED.value in existing["risk_types"]:
            # already flagged; still allow overwriting message with first-seen
            return
        self.stats.trace_failed += 1
        name = observation.get("name") or observation.get("type") or "observation"
        status_message = str(observation.get("statusMessage") or "").strip()
        # Hard severity: failure is always CRITICAL — can't be ignored.
        severity = 2.0
        level = RiskLevel.CRITICAL
        key_metrics: dict[str, Any] = {
            "failed_observation": name,
        }
        if status_message:
            # cap to keep CaseSummary compact
            key_metrics["status_message"] = status_message[:200]
        self._merge_observation_signal(
            trace_id=trace_id,
            observation=observation,
            risk_type=RiskType.TRACE_FAILED,
            severity=severity,
            level=level,
            key_metrics=key_metrics,
        )


# -----------------------------------------------------------------------------
# Independent session scanning (tRPC sessions.all + sessions.metrics)
# -----------------------------------------------------------------------------

_SESSION_SCAN_PAGE_SIZE = 50
_SESSION_EXCLUDE_ENVIRONMENTS = [
    "langfuse-prompt-experiment",
    "langfuse-llm-as-a-judge",
    "langfuse-evaluation",
    "sdk-experiment",
]


def _build_session_filter(start: datetime, end: datetime) -> list[dict[str, Any]]:
    """Build a Langfuse sessions filter for the given UTC time window."""
    return [
        {
            "column": "environment",
            "type": "stringOptions",
            "operator": "none of",
            "value": _SESSION_EXCLUDE_ENVIRONMENTS,
        },
        {
            "column": "createdAt",
            "type": "datetime",
            "operator": ">=",
            "value": start.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        },
        {
            "column": "createdAt",
            "type": "datetime",
            "operator": "<=",
            "value": end.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        },
    ]


async def _scan_sessions(
    start: datetime,
    end: datetime,
    thresholds: dict[str, Any],
    stats: AnomalyStats,
) -> list[dict[str, Any]]:
    """Scan sessions in [start, end) via tRPC, return high-cost session cases.

    Flow:
    1. ``sessions.all`` with time+env filter to get session IDs (paginated).
    2. ``sessions.metrics`` in batches of 50 to get cost/duration/tokens.
    3. Filter by cost threshold.
    """
    client = get_langfuse_client()
    if client is None:
        return []

    session_filter = _build_session_filter(start, end)
    session_cost_thr = float(thresholds.get("session_cost_usd") or _DEFAULT_SESSION_COST_USD)

    # Step 1: collect all session IDs in the window
    all_session_ids: list[str] = []
    page = 0
    while True:
        try:
            sessions_page = await client.trpc_list_sessions(
                filter_state=session_filter,
                page=page,
                limit=_SESSION_SCAN_PAGE_SIZE,
            )
        except Exception:
            logger.warning(
                "trpc_list_sessions failed at page %d, session scan degraded",
                page,
                exc_info=True,
            )
            break
        if not sessions_page:
            break
        for s in sessions_page:
            sid = s.get("id") or ""
            if sid:
                all_session_ids.append(sid)
        if len(sessions_page) < _SESSION_SCAN_PAGE_SIZE:
            break
        page += 1

    if not all_session_ids:
        return []

    logger.info("[quality_risk] session scan found %d sessions in window", len(all_session_ids))

    # Step 2: batch-fetch metrics
    all_metrics: list[dict[str, Any]] = []
    for i in range(0, len(all_session_ids), _SESSION_SCAN_PAGE_SIZE):
        batch = all_session_ids[i : i + _SESSION_SCAN_PAGE_SIZE]
        try:
            all_metrics.extend(await client.trpc_get_session_metrics(batch))
        except Exception:
            logger.warning(
                "trpc_get_session_metrics failed for batch %d–%d, session cost detection degraded",
                i,
                i + len(batch),
                exc_info=True,
            )

    # Step 3: filter by cost threshold
    session_cases: list[dict[str, Any]] = []
    for sm in all_metrics:
        sid = sm.get("id") or ""
        total_cost = float(sm.get("totalCost") or 0)
        if total_cost < session_cost_thr:
            continue
        stats.high_cost_sessions += 1
        severity = _severity_score(total_cost, session_cost_thr)
        user_ids = sm.get("userIds") or []
        session_cases.append(
            {
                "ticket_id": sid,
                "entity": "session",
                "risk_types": [RiskType.HIGH_COST_SESSION.value],
                "risk_level": _severity_level(severity, 1.0),
                "severity_score": severity,
                "agent_name": None,
                "user_id": user_ids[0] if user_ids else None,
                "session_id": sid,
                "key_metrics": {
                    "session_cost_usd": round(total_cost, 4),
                    "trace_count": int(sm.get("trace_count") or sm.get("countTraces") or 0),
                    "total_observations": int(sm.get("total_observations") or 0),
                    "session_duration_s": round(float(sm.get("sessionDuration") or 0) / 1000, 1),
                    "input_tokens": int(sm.get("promptTokens") or 0),
                    "output_tokens": int(sm.get("completionTokens") or 0),
                },
                "triggered_at": _parse_langfuse_datetime(sm.get("createdAt")),
            }
        )

    logger.info(
        "[quality_risk] session scan: total=%d high_cost=%d",
        len(all_metrics),
        len(session_cases),
    )
    return session_cases


# -----------------------------------------------------------------------------
# Paginated scan primitives (traces / observations)
# -----------------------------------------------------------------------------


async def _scan_traces(start: datetime, end: datetime, agg: _TraceAggregator) -> None:
    client = get_langfuse_client()
    if client is None:
        return
    page = 1
    while page <= _MAX_SCAN_PAGES:
        try:
            data = await client.list_traces(
                from_timestamp=start.isoformat(),
                to_timestamp=end.isoformat(),
                page=page,
                limit=100,
                order_by="timestamp.desc",
            )
        except httpx.HTTPError as e:
            logger.warning("scan_traces: page %d HTTP error: %s", page, e)
            break
        except Exception:
            logger.warning("scan_traces: page %d failed", page, exc_info=True)
            break

        traces = data.get("data") or []
        if not traces:
            break
        for t in traces:
            if _is_self_generated_trace(t):
                continue
            agg.consume_trace(t)

        meta = data.get("meta") or {}
        if page >= meta.get("totalPages", 1):
            break
        page += 1


async def _scan_observations_by_type(
    start: datetime,
    end: datetime,
    agg: _TraceAggregator,
    *,
    exclude_trace_ids: set[str],
    observation_type: str,
    merge_fn,
) -> int:
    """Paginate observations of one ``type`` and feed each row to ``merge_fn``.

    ``merge_fn(trace_id, obs)`` is responsible for threshold check + aggregation.
    """
    client = get_langfuse_client()
    if client is None:
        return 0
    seen = 0
    page = 1
    while page <= _MAX_SCAN_PAGES:
        try:
            data = await client.list_observations(
                from_start_time=start.isoformat(),
                to_start_time=end.isoformat(),
                page=page,
                limit=100,
                observation_type=observation_type,
            )
        except httpx.HTTPError as e:
            logger.warning(
                "scan_observations(%s): page %d HTTP error: %s",
                observation_type,
                page,
                e,
            )
            break
        except Exception:
            logger.warning(
                "scan_observations(%s): page %d failed",
                observation_type,
                page,
                exc_info=True,
            )
            break

        rows = data.get("data") or []
        if not rows:
            break
        seen += len(rows)
        for obs in rows:
            trace_id = (obs.get("traceId") or "").strip()
            if not trace_id or trace_id in exclude_trace_ids:
                continue
            merge_fn(trace_id=trace_id, observation=obs)

        meta = data.get("meta") or {}
        if page >= meta.get("totalPages", 1):
            break
        page += 1
    return seen


async def _scan_error_observations(
    start: datetime,
    end: datetime,
    agg: _TraceAggregator,
    *,
    exclude_trace_ids: set[str],
) -> int:
    """Sweep ``level=ERROR`` observations (any type) and flag the owning trace."""
    client = get_langfuse_client()
    if client is None:
        return 0
    seen = 0
    page = 1
    while page <= _MAX_SCAN_PAGES:
        try:
            data = await client.list_observations(
                from_start_time=start.isoformat(),
                to_start_time=end.isoformat(),
                page=page,
                limit=100,
                level="ERROR",
            )
        except httpx.HTTPError as e:
            logger.warning("scan_error_observations: page %d HTTP error: %s", page, e)
            break
        except Exception:
            logger.warning(
                "scan_error_observations: page %d failed",
                page,
                exc_info=True,
            )
            break

        rows = data.get("data") or []
        if not rows:
            break
        seen += len(rows)
        for obs in rows:
            trace_id = (obs.get("traceId") or "").strip()
            if not trace_id or trace_id in exclude_trace_ids:
                continue
            if _is_rate_limit_error(obs):
                continue
            agg.merge_trace_failed(trace_id=trace_id, observation=obs)

        meta = data.get("meta") or {}
        if page >= meta.get("totalPages", 1):
            break
        page += 1
    return seen


# -----------------------------------------------------------------------------
# Finalization: blacklist / cap / ranking → CaseSummary
# -----------------------------------------------------------------------------


def _apply_blacklists(
    cases: list[dict[str, Any]],
    thresholds: dict[str, Any],
) -> list[dict[str, Any]]:
    agent_bl = set(thresholds.get("agent_name_blacklist") or [])
    user_bl = set(thresholds.get("user_id_blacklist") or [])
    if not agent_bl and not user_bl:
        return cases
    filtered: list[dict[str, Any]] = []
    for c in cases:
        if c.get("agent_name") and c["agent_name"] in agent_bl:
            continue
        if c.get("user_id") and c["user_id"] in user_bl:
            continue
        filtered.append(c)
    return filtered


def _to_case_summaries(cases: list[dict[str, Any]]) -> list[CaseSummary]:
    summaries: list[CaseSummary] = []
    for c in cases:
        entity = c.get("entity", "trace")
        entity_id = c.get("ticket_id", "")
        url = _build_langfuse_deeplink(entity, entity_id)
        summaries.append(
            CaseSummary(
                ticket_id=entity_id,
                entity=entity,
                risk_types=list(c.get("risk_types") or []),
                risk_level=c.get("risk_level", RiskLevel.WARNING),
                severity_score=float(c.get("severity_score") or 0.0),
                agent_name=c.get("agent_name"),
                user_id=c.get("user_id"),
                session_id=c.get("session_id"),
                langfuse_url=url,
                key_metrics=c.get("key_metrics") or {},
                triggered_at=c.get("triggered_at"),
            )
        )
    return summaries


# -----------------------------------------------------------------------------
# Public entry: collect_candidates
# -----------------------------------------------------------------------------


async def collect_candidates(start: datetime, end: datetime) -> ScanResult:
    """Single-pass scan over Langfuse in [start, end); apply rule-based triage.

    Args:
        start: UTC datetime (inclusive) — ``fromTimestamp`` boundary
        end:   UTC datetime (exclusive-ish) — ``toTimestamp`` boundary

    Returns ``ScanResult`` with ranked candidates ready for the Analyst Agent.
    """
    if not is_langfuse_enabled():
        return ScanResult()

    thresholds = get_thresholds()
    max_candidates = int(thresholds.get("max_candidates") or _DEFAULT_MAX_CANDIDATES)

    t0 = time.monotonic()
    agg = _TraceAggregator(thresholds)

    # Pre-fetch self-generated trace ids so the observation pass can skip them
    self_ids = await _fetch_self_trace_ids(start, end)

    await _scan_traces(start, end, agg)

    span_scanned = await _scan_observations_by_type(
        start,
        end,
        agg,
        exclude_trace_ids=self_ids,
        observation_type="SPAN",
        merge_fn=lambda *, trace_id, observation: agg.merge_long_tool(
            trace_id=trace_id,
            observation=observation,
        ),
    )
    gen_scanned = await _scan_observations_by_type(
        start,
        end,
        agg,
        exclude_trace_ids=self_ids,
        observation_type="GENERATION",
        merge_fn=lambda *, trace_id, observation: agg.merge_long_generation(
            trace_id=trace_id,
            observation=observation,
        ),
    )
    err_scanned = await _scan_error_observations(
        start,
        end,
        agg,
        exclude_trace_ids=self_ids,
    )
    obs_scanned = span_scanned + gen_scanned + err_scanned

    # Session-level cases: independent scan via tRPC sessions.all + sessions.metrics
    session_cases = await _scan_sessions(start, end, thresholds, agg.stats)

    all_cases: list[dict[str, Any]] = list(agg.trace_cases.values()) + session_cases

    # Update stats.total once all signals are collected
    agg.stats.total = (
        agg.stats.long_traces
        + agg.stats.long_tool_calls
        + agg.stats.long_generations
        + agg.stats.high_cost_traces
        + agg.stats.high_cost_sessions
        + agg.stats.trace_failed
    )

    filtered = _apply_blacklists(all_cases, thresholds)

    # Rank: CRITICAL first, then higher severity_score first
    filtered.sort(
        key=lambda c: (
            0 if c.get("risk_level") == RiskLevel.CRITICAL else 1,
            -float(c.get("severity_score") or 0.0),
        ),
    )

    dropped_by_cap = 0
    if 0 < max_candidates < len(filtered):
        dropped_by_cap = len(filtered) - max_candidates
        filtered = filtered[:max_candidates]

    candidates = _to_case_summaries(filtered)

    elapsed_ms = (time.monotonic() - t0) * 1000
    logger.info(
        "[quality_risk] collect_candidates: traces=%d observations=%d "
        "raw_cases=%d candidates=%d dropped_by_cap=%d in %.0fms",
        agg.traces_scanned,
        obs_scanned,
        len(all_cases),
        len(candidates),
        dropped_by_cap,
        elapsed_ms,
    )

    return ScanResult(
        candidates=candidates,
        dropped_by_cap=dropped_by_cap,
        total_traces_scanned=agg.traces_scanned,
        total_observations_scanned=obs_scanned,
        anomaly_stats=agg.stats,
    )
