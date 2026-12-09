"""SLS Log Tools - 3 aggregated tools for log analysis.

Tools:
- log_stats: Statistical analysis (error_trend, error_classify, pattern_detect)
- log_search: Log search with sampling and clustering
- log_trace: Trace-based log query and context retrieval
"""

from __future__ import annotations

import json
import logging
import math
import re
import time
from typing import TYPE_CHECKING, Any, Literal, Optional

import httpx
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from atticus.infra.config import dynamic_settings
from atticus.infra.request_context import get_effective_atticus_context
from atticus.tools.apm.appcenter_client import AppCenterClient
from atticus.tools.logs.sls_client import SLSClient

if TYPE_CHECKING:
    from atticus.tools.base import ToolDef

logger = logging.getLogger(__name__)

# Hard ceiling for tool output size (bytes).  Prevents checkpoint bloat.
_MAX_OUTPUT_BYTES = 48_000


def _truncate_output(text: str, max_bytes: int = _MAX_OUTPUT_BYTES) -> str:
    """Truncate serialized tool output to stay within *max_bytes*.

    If the text is already within budget, return as-is.
    Otherwise truncate and append a notice so the agent knows data was cut.
    """
    if len(text.encode("utf-8", errors="ignore")) <= max_bytes:
        return text
    truncated = text.encode("utf-8", errors="ignore")[:max_bytes].decode("utf-8", errors="ignore")
    return truncated + "\n... [output truncated — refine your query or use cluster mode to reduce volume]"


def _trim_log_entry(log: dict[str, Any], max_content_chars: int = 2000) -> dict[str, Any]:
    """Trim verbose fields in a single log entry to cap per-record size."""
    trimmed = dict(log)
    for key in ("message", "content"):
        val = trimmed.get(key)
        if isinstance(val, str) and len(val) > max_content_chars:
            trimmed[key] = val[:max_content_chars] + f"... [truncated, original {len(val)} chars]"
    return trimmed


# =============================================================================
# Common resolution: app_name -> (region, logstore)
# =============================================================================

_INVALID_APP_NAMES = frozenset({"app_name", "service_name", "logstore"})

_logstore_cache: dict[tuple[str, str], tuple[float, Optional[str]]] = {}
_LOGSTORE_CACHE_TTL = 600  # seconds


async def _fetch_logstore_from_rhino(
    app_name: str,
    region: Optional[str],
) -> Optional[str]:
    """Query Rhino logstore API to resolve the real SLS logstore name.

    GET {apm_rhino_base_url}/api/v1/logservice/logstore/list
        ?project={region}&name={app_name}&pageSize=20&page=1

    Returns the ``logstore`` field from the first matching record, or None.
    """
    base_url = (
        getattr(dynamic_settings, "apm_rhino_base_url", "") or ""
    ).rstrip("/")
    if not base_url:
        return None

    region = region or getattr(dynamic_settings, "sls_default_region", None) or "cn"
    raw_config = getattr(dynamic_settings, "sls_region_config", None)
    config_json: Optional[dict] = None
    if raw_config is not None:
        try:
            if isinstance(raw_config, str):
                config_json = json.loads(raw_config)
            elif isinstance(raw_config, dict):
                config_json = raw_config
        except (json.JSONDecodeError, TypeError):
            pass
    project = (config_json.get(region, {}) or {}).get("projectName") if config_json else region
    project = project or region

    cache_key = (project, app_name)
    now = time.monotonic()
    cached = _logstore_cache.get(cache_key)
    if cached is not None:
        expires_at, value = cached
        if now < expires_at:
            return value

    try:
        url = f"{base_url}/api/v1/logservice/logstore/list"
        params = {"project": project, "name": app_name, "pageSize": 20, "page": 1}
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()

        logstores = (data.get("body") or {}).get("logstores") or []
        logstore_name: Optional[str] = None
        for item in logstores:
            if isinstance(item, dict) and item.get("logstore"):
                if item.get("app") == app_name:
                    logstore_name = item["logstore"]
                    break
        if logstore_name is None:
            for item in logstores:
                if isinstance(item, dict) and item.get("logstore"):
                    logstore_name = item["logstore"]
                    break

        _logstore_cache[cache_key] = (now + _LOGSTORE_CACHE_TTL, logstore_name)
        return logstore_name
    except Exception as exc:
        logger.warning("Failed to fetch logstore from Rhino for app '%s': %s", app_name, exc)
        return None


async def _resolve_app_context(
    app_name: str,
    appcenter_client: AppCenterClient,
) -> tuple[str, Optional[str], str]:
    """Resolve (app_name, region, logstore) from the user-provided app_name.

    Steps:
      1. Validate / fallback app_name (from request context if empty).
      2. Resolve region via AppCenterClient.
      3. Resolve real logstore via Rhino logstore API.
      4. If Rhino lookup fails, degrade to using app_name as logstore.

    Raises ValueError when app_name is invalid or missing.
    """
    resolved_name = (app_name or "").strip()
    if not resolved_name:
        ctx = get_effective_atticus_context()
        resolved_name = ctx.get("target_app_name") or ctx.get("app_name") or ""
    if not resolved_name:
        raise ValueError("app_name not provided and default not configured.")
    if resolved_name in _INVALID_APP_NAMES:
        raise ValueError(
            f"Invalid app_name '{resolved_name}' — please provide the actual "
            "service name (e.g., 'loan-risk-scheduler')."
        )

    # Region
    resolved_region: Optional[str] = None
    try:
        resolved_region = await appcenter_client.resolve_app_region_exact(name=resolved_name)
    except Exception as exc:
        logger.warning("Failed to resolve region for '%s': %s", resolved_name, exc)

    # Logstore (via Rhino API, degrade to app_name)
    logstore = await _fetch_logstore_from_rhino(resolved_name, resolved_region)
    if not logstore:
        logger.info(
            "Rhino logstore lookup returned nothing for '%s', degrading to app_name as logstore",
            resolved_name,
        )
        logstore = resolved_name

    return resolved_name, resolved_region, logstore


# =============================================================================
# Utility functions for log normalization and clustering
# =============================================================================


def normalize_message(msg: str) -> str:
    """Normalize log message by replacing variable parts with placeholders.

    Replaces:
    - UUIDs -> <UUID>
    - Numbers -> <NUM>
    - IP addresses -> <IP>
    - Timestamps -> <TS>
    - Hex strings (8+ chars) -> <HEX>
    """
    if not msg:
        return msg

    # UUID pattern (8-4-4-4-12)
    msg = re.sub(
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
        "<UUID>",
        msg,
    )
    # IP addresses
    msg = re.sub(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", "<IP>", msg)
    # ISO timestamps
    msg = re.sub(
        r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?",
        "<TS>",
        msg,
    )
    # Long hex strings (likely IDs)
    msg = re.sub(r"\b[0-9a-fA-F]{8,}\b", "<HEX>", msg)
    # Numbers (integers and floats)
    msg = re.sub(r"\b\d+\.?\d*\b", "<NUM>", msg)

    return msg


def cluster_logs(logs: list[dict[str, Any]], top_n: int = 10) -> list[dict[str, Any]]:
    """Cluster logs by normalized message pattern.

    Args:
        logs: List of log entries
        top_n: Number of top clusters to return

    Returns:
        List of clusters with pattern, count, and sample logs
    """
    pattern_to_logs: dict[str, list[dict[str, Any]]] = {}

    for log in logs:
        msg = log.get("message") or log.get("content") or ""
        pattern = normalize_message(msg)

        if pattern not in pattern_to_logs:
            pattern_to_logs[pattern] = []
        pattern_to_logs[pattern].append(log)

    # Sort by count descending
    sorted_patterns = sorted(pattern_to_logs.items(), key=lambda x: len(x[1]), reverse=True)

    clusters = []
    for pattern, pattern_logs in sorted_patterns[:top_n]:
        clusters.append({
            "pattern": pattern,
            "count": len(pattern_logs),
            "samples": pattern_logs[:3],  # Include up to 3 sample logs
        })

    return clusters


# =============================================================================
# Tool 1: log_stats - Statistical Analysis
# =============================================================================


class LogStatsInput(BaseModel):
    """Input schema for log_stats tool."""

    start_time_ms: int = Field(..., description="Start time (epoch ms).")
    end_time_ms: int = Field(..., description="End time (epoch ms).")
    analysis_type: Literal["error_trend", "error_classify", "pattern_detect"] = Field(
        ..., description="Analysis: error_trend/error_classify/pattern_detect."
    )
    query: Optional[str] = Field(
        default=None,
        description=(
            "SLS query filter. Use fulltext search (e.g., 'error timeout') or "
            "Boolean (AND/OR/NOT). AVOID field:value syntax. Use '*' for all logs."
        ),
    )
    app_name: str = Field(..., description="App name (required). Service name to query, e.g., 'loan-risk-scheduler'.")
    group_by: Optional[str] = Field(
        default="level",
        description="Group field for error_classify. Use 'content:field' to extract from content.",
    )
    bucket_seconds: int = Field(default=60, ge=1, description="Bucket size for error_trend.")
    top_n: int = Field(default=20, description="Top N results.")
    compare_periods: Optional[list[Literal["yesterday", "last_week"]]] = Field(
        default=None,
        description=(
            "Period comparison for error_trend only. "
            "Pass ['yesterday'] and/or ['last_week'] to compare with the same duration shifted by 1d or 7d. "
            "Default: no comparison."
        ),
    )


class LogStatsTool:
    """Log statistics analysis tool."""

    def __init__(
            self,
            *,
            client: Optional[SLSClient] = None,
            appcenter_client: Optional[AppCenterClient] = None,
    ):
        self.client = client or SLSClient()
        self.appcenter_client = appcenter_client or AppCenterClient()

    def as_tool(self) -> StructuredTool:
        async def _runner(**kwargs):
            return await self._run(**kwargs)

        return StructuredTool.from_function(
            name="log_stats",
            description=(
                "Statistical analysis of logs:\n"
                "- error_trend: Time-bucketed ERROR counts with auto-computed summary "
                "(total/min/max/avg, spike detection, trend direction). "
                "Supports optional compare_periods=['yesterday','last_week'] for period comparison.\n"
                "- error_classify: Group ERROR logs by field (auto-filters level:ERROR). "
                "Use group_by='content:field' to extract patterns from log content.\n"
                "- pattern_detect: Detect common log patterns via clustering (searches ALL logs).\n\n"
                "Use error_trend + error_classify to understand ERROR landscape before log_search."
            ),
            func=lambda **_: None,
            coroutine=_runner,
            args_schema=LogStatsInput,
        )

    async def _run(
            self,
            start_time_ms: int,
            end_time_ms: int,
            analysis_type: str,
            app_name: str,
            query: Optional[str] = None,
            group_by: Optional[str] = "level",
            bucket_seconds: int = 60,
            top_n: int = 20,
            compare_periods: Optional[list[str]] = None,
    ) -> str:

        def _error(msg: str) -> str:
            return json.dumps({"ok": False, "error": msg}, ensure_ascii=False)

        try:
            _, resolved_region, resolved_logstore = await _resolve_app_context(
                app_name, self.appcenter_client
            )
        except ValueError as exc:
            return _error(str(exc))

        # Check if SLS is configured
        configured, err_msg = self.client.check_configured(resolved_region)
        if not configured:
            return _error(err_msg)

        base_query = query or "*"

        if analysis_type == "error_trend":
            return await self._error_trend(
                base_query, start_time_ms, end_time_ms, bucket_seconds, top_n,
                resolved_region, resolved_logstore, compare_periods=compare_periods,
            )
        elif analysis_type == "error_classify":
            return await self._error_classify(
                base_query, start_time_ms, end_time_ms, group_by or "level", top_n,
                resolved_region, resolved_logstore
            )
        elif analysis_type == "pattern_detect":
            return await self._pattern_detect(
                base_query, start_time_ms, end_time_ms, top_n, resolved_region, resolved_logstore
            )
        else:
            return _error(f"Unknown analysis_type: {analysis_type}")

    # Period offsets in milliseconds for compare_periods
    _PERIOD_OFFSETS: dict[str, int] = {
        "yesterday": 86_400_000,   # 24h
        "last_week": 604_800_000,  # 7d
    }

    async def _error_trend(
            self,
            query: str,
            start_time_ms: int,
            end_time_ms: int,
            bucket_seconds: int,
            top_n: int,
            region: Optional[str],
            logstore: str,
            compare_periods: Optional[list[str]] = None,
    ) -> str:
        """Time-bucketed ERROR log count trend with summary analytics.

        Automatically filters for ERROR level logs.
        Returns trend data plus summary (total/min/max/avg/peak, spike detection,
        trend direction) and optional period comparisons.
        """
        if "level" not in query.lower():
            query = f"level:ERROR AND ({query})" if query != "*" else "level:ERROR"

        trend, result_meta = await self._fetch_trend_buckets(
            query, start_time_ms, end_time_ms, bucket_seconds, top_n, region, logstore,
        )
        if trend is None:
            return json.dumps(result_meta, ensure_ascii=False)

        summary = self._compute_trend_summary(trend)

        duration_s = max(end_time_ms - start_time_ms, 0) / 1000
        expected_buckets = math.ceil(duration_s / bucket_seconds) if bucket_seconds > 0 else 0

        response: dict[str, Any] = {
            "ok": True,
            "analysis_type": "error_trend",
            "bucket_seconds": bucket_seconds,
            "trend": trend,
            "total_buckets": len(trend),
            "summary": summary,
            "region": result_meta.get("region"),
        }

        if expected_buckets > self._MAX_TREND_BUCKETS:
            response["warning"] = (
                f"Time range produces ~{expected_buckets} buckets, exceeding limit {self._MAX_TREND_BUCKETS}. "
                f"Results may be truncated. Consider increasing bucket_seconds."
            )

        all_periods = compare_periods or []
        valid_periods = [p for p in all_periods if p in self._PERIOD_OFFSETS]
        invalid_periods = [p for p in all_periods if p not in self._PERIOD_OFFSETS]

        if valid_periods or invalid_periods:
            comparisons: dict[str, Any] = {}
            for period in invalid_periods:
                comparisons[period] = {
                    "error": f"Unknown period '{period}', valid values: {', '.join(sorted(self._PERIOD_OFFSETS))}"
                }
            for period in valid_periods:
                offset = self._PERIOD_OFFSETS[period]
                cmp_trend, cmp_meta = await self._fetch_trend_buckets(
                    query,
                    start_time_ms - offset,
                    end_time_ms - offset,
                    bucket_seconds, top_n, region, logstore,
                )
                if cmp_trend is not None:
                    cmp_summary = self._compute_trend_summary(cmp_trend)
                    comparisons[period] = {
                        "summary": {
                            "total_errors": cmp_summary["total_errors"],
                            "min": cmp_summary["min"],
                            "max": cmp_summary["max"],
                            "avg": cmp_summary["avg"],
                        },
                        "diff": self._compute_diff(summary, cmp_summary),
                    }
                else:
                    comparisons[period] = {"error": "Failed to fetch comparison data"}
            response["comparisons"] = comparisons

        return _truncate_output(json.dumps(response, ensure_ascii=False))

    _MAX_TREND_BUCKETS = 1440

    async def _fetch_trend_buckets(
            self,
            query: str,
            start_time_ms: int,
            end_time_ms: int,
            bucket_seconds: int,
            top_n: int,
            region: Optional[str],
            logstore: str,
    ) -> tuple[Optional[list[dict]], dict]:
        """Execute the trend SQL and return (trend_list, raw_result_or_error)."""
        duration_s = max(end_time_ms - start_time_ms, 0) / 1000
        expected_buckets = math.ceil(duration_s / bucket_seconds) if bucket_seconds > 0 else self._MAX_TREND_BUCKETS
        limit = min(expected_buckets + 10, self._MAX_TREND_BUCKETS)

        sql_query = (
            f"{query} | SELECT "
            f"__time__ - __time__ % {bucket_seconds} as time_bucket, "
            f"count(*) as count "
            f"GROUP BY time_bucket "
            f"ORDER BY time_bucket "
            f"LIMIT {limit}"
        )
        result = await self.client.execute_sql(
            sql_query, start_time_ms, end_time_ms, region=region, logstore=logstore,
        )
        if not result.get("ok"):
            return None, result

        trend = [
            {"time_bucket": int(row.get("time_bucket", 0)), "count": int(row.get("count", 0))}
            for row in result.get("rows", [])
        ]
        return trend, result

    @staticmethod
    def _compute_trend_summary(trend: list[dict]) -> dict[str, Any]:
        """Compute summary statistics, spike detection and trend direction."""
        counts = [b["count"] for b in trend]
        if not counts:
            return {
                "total_errors": 0, "min": 0, "max": 0, "avg": 0.0,
                "peak_bucket": None, "trend": "stable", "trend_detail": None, "spikes": [],
            }

        total = sum(counts)
        avg = total / len(counts)
        max_count = max(counts)
        min_count = min(counts)
        peak_idx = counts.index(max_count)
        peak_bucket = trend[peak_idx]

        # --- Spike detection: sliding window (size=3), 2x multiplier ---
        abs_threshold = max(5, avg)
        spikes: list[dict] = []
        window_size = 3
        for i in range(window_size, len(counts)):
            window_avg = sum(counts[i - window_size:i]) / window_size
            if window_avg == 0:
                if counts[i] >= abs_threshold:
                    spikes.append({
                        "time_bucket": trend[i]["time_bucket"],
                        "count": counts[i],
                        "window_avg": 0,
                        "increase_ratio": "from_zero",
                    })
                continue
            if counts[i] > window_avg * 2 and (counts[i] - window_avg) >= abs_threshold:
                spikes.append({
                    "time_bucket": trend[i]["time_bucket"],
                    "count": counts[i],
                    "window_avg": round(window_avg, 1),
                    "increase_ratio": round(counts[i] / window_avg, 1),
                })

        # --- Trend direction: first-third vs last-third ---
        n = len(counts)
        third = max(n // 3, 1)
        first_avg = sum(counts[:third]) / third
        last_avg = sum(counts[-third:]) / third

        if first_avg == 0:
            trend_dir = "rising" if last_avg > 0 else "stable"
            change_ratio = None
        else:
            ratio = last_avg / first_avg
            change_ratio = round((ratio - 1) * 100, 1)
            if ratio >= 2:
                trend_dir = "rising"
            elif ratio <= 0.5:
                trend_dir = "falling"
            else:
                trend_dir = "stable"

        trend_detail = {
            "first_third_avg": round(first_avg, 1),
            "last_third_avg": round(last_avg, 1),
            "change_pct": f"{'+' if (change_ratio or 0) >= 0 else ''}{change_ratio}%" if change_ratio is not None else "N/A",
        }

        return {
            "total_errors": total,
            "min": min_count,
            "max": max_count,
            "avg": round(avg, 1),
            "peak_bucket": peak_bucket,
            "trend": trend_dir,
            "trend_detail": trend_detail,
            "spikes": spikes,
        }

    @staticmethod
    def _compute_diff(current: dict, compare: dict) -> dict[str, str]:
        """Compute percentage differences between current and comparison summaries."""
        def _pct(cur: float, cmp: float) -> str:
            if cmp == 0:
                return "+∞" if cur > 0 else "0%"
            ratio = (cur - cmp) / cmp * 100
            return f"{'+' if ratio >= 0 else ''}{round(ratio, 1)}%"

        return {
            "total_change": _pct(current["total_errors"], compare["total_errors"]),
            "peak_change": _pct(current["max"], compare["max"]),
            "avg_change": _pct(current["avg"], compare["avg"]),
        }

    async def _error_classify(
            self,
            query: str,
            start_time_ms: int,
            end_time_ms: int,
            group_by: str,
            top_n: int,
            region: Optional[str],
            logstore: str,
    ) -> str:
        """Classify ERROR logs by field and count.

        Automatically filters for ERROR level logs (name = error_classify).

        Supports two modes:
        1. Direct field: group_by="level" -> uses SQL GROUP BY (requires Standard logstore)
        2. Extract from content: group_by="content:field_name"
           -> fetches logs and extracts field=value pattern client-side (works on Query logstore)
        """
        # Auto-filter for ERROR level (error_classify should only classify errors)
        if "level" not in query.lower():
            query = f"level:ERROR AND ({query})" if query != "*" else "level:ERROR"

        # Normalize group_by
        group_by_normalized = group_by.strip().lower()

        # Check if we need to extract from content field (client-side processing)
        if group_by_normalized.startswith("content:"):
            # Use original group_by to preserve field name casing
            return await self._error_classify_from_content(
                query, start_time_ms, end_time_ms, group_by.strip(), top_n, region, logstore
            )

        # Check for invalid characters in field name (colon not allowed in SLS SQL identifiers)
        if ":" in group_by:
            return json.dumps({
                "ok": False,
                "error": f"Invalid group_by '{group_by}'. Use 'content:field_name' format to extract from content, or use a plain field name like 'level'.",
            }, ensure_ascii=False)

        # Direct field access via SQL (requires Standard logstore)
        sql_query = (
            f"{query} | SELECT "
            f"{group_by}, count(*) as count "
            f"GROUP BY {group_by} "
            f"ORDER BY count DESC "
            f"LIMIT {top_n}"
        )

        result = await self.client.execute_sql(
            sql_query, start_time_ms, end_time_ms, region=region, logstore=logstore
        )

        if not result.get("ok"):
            return json.dumps(result, ensure_ascii=False)

        # Format classification data
        classification = []
        total_count = 0
        for row in result.get("rows", []):
            count = int(row.get("count", 0))
            total_count += count
            value = row.get(group_by, "unknown")
            # Skip empty extractions
            if value is None or value == "":
                value = "(empty)"
            classification.append({
                "value": value,
                "count": count,
            })

        return json.dumps({
            "ok": True,
            "analysis_type": "error_classify",
            "group_by": group_by,
            "classification": classification,
            "total_count": total_count,
            "region": result.get("region"),
        }, ensure_ascii=False)

    async def _error_classify_from_content(
            self,
            query: str,
            start_time_ms: int,
            end_time_ms: int,
            group_by: str,
            top_n: int,
            region: Optional[str],
            logstore: str,
    ) -> str:
        """Extract field from content and classify (client-side, works on Query logstore).

        Parses content field for patterns like 'field_name=value' and aggregates counts.
        When extraction fails for many logs, automatically clusters unmatched logs by pattern.
        """
        field_name = group_by.split(":", 1)[1]
        # Pattern to extract field=value from content
        pattern = re.compile(rf"{re.escape(field_name)}=([^\s,\]]+)")

        result = await self.client.query_logs(
            query=query,
            from_time_ms=start_time_ms,
            to_time_ms=end_time_ms,
            limit=1000,
            region=region,
            logstore=logstore,
        )

        if not result.get("ok"):
            return json.dumps(result, ensure_ascii=False)

        logs = result.get("logs", [])
        if not logs:
            return json.dumps({
                "ok": True,
                "analysis_type": "error_classify",
                "group_by": group_by,
                "classification": [],
                "total_count": 0,
                "message": "No logs found matching query",
                "region": result.get("region"),
            }, ensure_ascii=False)

        # Extract field values and count, separately track unmatched logs
        value_counts: dict[str, int] = {}
        unmatched_logs: list[dict[str, Any]] = []

        for log in logs:
            content = log.get("content") or log.get("message") or ""
            match = pattern.search(content)
            if match:
                value = match.group(1)
                value_counts[value] = value_counts.get(value, 0) + 1
            else:
                unmatched_logs.append(log)

        # Sort by count and take top_n (only matched values, no placeholder)
        sorted_items = sorted(value_counts.items(), key=lambda x: x[1], reverse=True)[:top_n]

        classification = [{"value": v, "count": c} for v, c in sorted_items]
        matched_count = sum(c for _, c in sorted_items)
        unmatched_count = len(unmatched_logs)

        response: dict[str, Any] = {
            "ok": True,
            "analysis_type": "error_classify",
            "group_by": group_by,
            "classification": classification,
            "matched_count": matched_count,
            "unmatched_count": unmatched_count,
            "total_logs_analyzed": len(logs),
            "extraction_mode": "client_side",
            "region": result.get("region"),
        }

        # Always cluster unmatched logs to show what patterns exist
        # This is critical for Java stack traces that don't have field=value format
        if unmatched_count > 0:
            unmatched_clusters = cluster_logs(unmatched_logs, top_n=min(5, top_n))
            response["unmatched_patterns"] = [
                {"pattern": c["pattern"], "count": c["count"]}
                for c in unmatched_clusters
            ]
            response["unmatched_samples"] = [
                (log.get("content") or log.get("message") or "")[:2000]
                for log in unmatched_logs[:3]
            ]
            if unmatched_count > matched_count:
                response["note"] = (
                    f"IMPORTANT: {unmatched_count}/{len(logs)} logs don't have '{field_name}=xxx' format. "
                    f"Check 'unmatched_patterns' for actual error types (e.g., Java exceptions)."
                )
            else:
                response["note"] = (
                    f"Field '{field_name}' extracted from {matched_count}/{len(logs)} logs. "
                    f"See 'unmatched_patterns' for logs without this field."
                )

        return _truncate_output(json.dumps(response, ensure_ascii=False))

    async def _pattern_detect(
            self,
            query: str,
            start_time_ms: int,
            end_time_ms: int,
            top_n: int,
            region: Optional[str],
            logstore: str,
    ) -> str:
        """Detect common log patterns using client-side clustering."""
        result = await self.client.query_logs(
            query=query,
            from_time_ms=start_time_ms,
            to_time_ms=end_time_ms,
            limit=1000,
            region=region,
            logstore=logstore,
        )

        if not result.get("ok"):
            return json.dumps(result, ensure_ascii=False)

        logs = result.get("logs", [])
        if not logs:
            return json.dumps({
                "ok": True,
                "analysis_type": "pattern_detect",
                "patterns": [],
                "message": "No logs found matching query",
                "region": result.get("region"),
            }, ensure_ascii=False)

        # Cluster by normalized message
        clusters = cluster_logs(logs, top_n=top_n)

        # Remove samples for pattern_detect (just return patterns)
        patterns = [
            {"pattern": c["pattern"], "count": c["count"]}
            for c in clusters
        ]

        output = json.dumps({
            "ok": True,
            "analysis_type": "pattern_detect",
            "patterns": patterns,
            "total_logs_analyzed": len(logs),
            "region": result.get("region"),
        }, ensure_ascii=False)
        return _truncate_output(output)


# =============================================================================
# Tool 2: log_search - Log Search with Sampling/Clustering
# =============================================================================


class LogSearchInput(BaseModel):
    """Input schema for log_search tool."""

    start_time_ms: int = Field(..., description="Start time (epoch ms).")
    end_time_ms: int = Field(..., description="End time (epoch ms).")
    query: str = Field(
        ...,
        description=(
            "SLS query string. Syntax:\n"
            "- Fulltext (recommended): 'error timeout', 'Exception', 'msgId'\n"
            "- Boolean: 'error AND timeout', 'error NOT debug'\n"
            "- Phrase: '\"connection refused\"'\n"
            "- AVOID field:value syntax (causes errors) - use fulltext instead"

        ),
    )
    app_name: str = Field(..., description="App name (required). Service name to query, e.g., 'loan-risk-scheduler'.")
    mode: Literal["sample", "cluster"] = Field(default="sample",
                                               description="sample: raw logs, cluster: grouped patterns.")
    limit: int = Field(default=50, description="Max logs for sample mode.")
    top_n: int = Field(default=10, description="Top clusters for cluster mode.")


class LogSearchTool:
    """Log search tool with sampling and clustering modes."""

    def __init__(
            self,
            *,
            client: Optional[SLSClient] = None,
            appcenter_client: Optional[AppCenterClient] = None,
    ):
        self.client = client or SLSClient()
        self.appcenter_client = appcenter_client or AppCenterClient()

    def as_tool(self) -> StructuredTool:
        async def _runner(**kwargs):
            return await self._run(**kwargs)

        return StructuredTool.from_function(
            name="log_search",
            description=(
                "Search logs with two modes:\n"
                "- mode='cluster': Group logs by pattern, returns top error patterns with counts. "
                "Use FIRST to understand error landscape before sampling.\n"
                "- mode='sample': Return raw logs matching query. Use AFTER clustering to get evidence.\n\n"
                "Best practice: cluster first to find patterns, then sample specific patterns.\n"
                "Anti-pattern: Don't use query='*' with sample mode - too broad, wastes tokens."
            ),
            func=lambda **_: None,
            coroutine=_runner,
            args_schema=LogSearchInput,
        )

    async def _run(
            self,
            start_time_ms: int,
            end_time_ms: int,
            query: str,
            app_name: str,
            mode: str = "sample",
            limit: int = 50,
            top_n: int = 10,
    ) -> str:
        def _error(msg: str) -> str:
            return json.dumps({"ok": False, "error": msg}, ensure_ascii=False)

        try:
            _, resolved_region, resolved_logstore = await _resolve_app_context(
                app_name, self.appcenter_client
            )
        except ValueError as exc:
            return _error(str(exc))

        # Check if SLS is configured
        configured, err_msg = self.client.check_configured(resolved_region)
        if not configured:
            return _error(err_msg)

        if mode == "sample":
            return await self._sample(
                query, start_time_ms, end_time_ms, limit, resolved_region, resolved_logstore
            )
        elif mode == "cluster":
            return await self._cluster(
                query, start_time_ms, end_time_ms, top_n, resolved_region, resolved_logstore
            )
        else:
            return _error(f"Unknown mode: {mode}")

    async def _sample(
            self,
            query: str,
            start_time_ms: int,
            end_time_ms: int,
            limit: int,
            region: Optional[str],
            logstore: str,
    ) -> str:
        """Return sample logs matching the query."""
        result = await self.client.query_logs(
            query=query,
            from_time_ms=start_time_ms,
            to_time_ms=end_time_ms,
            limit=min(limit, 50),
            reverse=True,
            region=region,
            logstore=logstore,
        )

        if not result.get("ok"):
            return json.dumps(result, ensure_ascii=False)

        raw_logs = result.get("logs", [])
        trimmed_logs = [_trim_log_entry(log) for log in raw_logs]

        output = json.dumps({
            "ok": True,
            "mode": "sample",
            "logs": trimmed_logs,
            "count": len(trimmed_logs),
            "query": query,
            "region": result.get("region"),
        }, ensure_ascii=False)
        return _truncate_output(output)

    async def _cluster(
            self,
            query: str,
            start_time_ms: int,
            end_time_ms: int,
            top_n: int,
            region: Optional[str],
            logstore: str,
    ) -> str:
        """Cluster logs by normalized message pattern."""
        result = await self.client.query_logs(
            query=query,
            from_time_ms=start_time_ms,
            to_time_ms=end_time_ms,
            limit=1000,
            region=region,
            logstore=logstore,
        )

        if not result.get("ok"):
            return json.dumps(result, ensure_ascii=False)

        logs = result.get("logs", [])
        if not logs:
            return json.dumps({
                "ok": True,
                "mode": "cluster",
                "clusters": [],
                "message": "No logs found matching query",
                "region": result.get("region"),
            }, ensure_ascii=False)

        clusters = cluster_logs(logs, top_n=top_n)
        for cluster in clusters:
            cluster["samples"] = [_trim_log_entry(s) for s in cluster.get("samples", [])]

        output = json.dumps({
            "ok": True,
            "mode": "cluster",
            "clusters": clusters,
            "total_logs_analyzed": len(logs),
            "cluster_count": len(clusters),
            "region": result.get("region"),
        }, ensure_ascii=False)
        return _truncate_output(output)


# =============================================================================
# Tool 3: log_trace - Trace-based Log Query
# =============================================================================


class LogTraceInput(BaseModel):
    """Input schema for log_trace tool."""

    start_time_ms: int = Field(..., description="Start time (epoch ms).")
    end_time_ms: int = Field(..., description="End time (epoch ms).")
    trace_id: Optional[str] = Field(default=None, description="Trace ID.")
    request_id: Optional[str] = Field(default=None, description="Request ID (alt to trace_id).")
    app_name: str = Field(..., description="App name (required). Service name to query, e.g., 'loan-risk-scheduler'.")
    anchor_time_ms: Optional[int] = Field(default=None, description="Anchor time for context query.")
    context_before: int = Field(default=10, description="Logs before anchor.")
    context_after: int = Field(default=10, description="Logs after anchor.")


class LogTraceTool:
    """Trace-based log query tool."""

    def __init__(
            self,
            *,
            client: Optional[SLSClient] = None,
            appcenter_client: Optional[AppCenterClient] = None,
    ):
        self.client = client or SLSClient()
        self.appcenter_client = appcenter_client or AppCenterClient()

    def as_tool(self) -> StructuredTool:
        async def _runner(**kwargs):
            return await self._run(**kwargs)

        return StructuredTool.from_function(
            name="log_trace",
            description=(
                "Query logs by trace_id or request_id for end-to-end request investigation.\n"
                "Use AFTER identifying specific patterns via log_search(mode='cluster').\n"
                "Supports context query: provide anchor_time_ms to get logs before/after a specific point."
            ),
            func=lambda **_: None,
            coroutine=_runner,
            args_schema=LogTraceInput,
        )

    async def _run(
            self,
            start_time_ms: int,
            end_time_ms: int,
            app_name: str,
            trace_id: Optional[str] = None,
            request_id: Optional[str] = None,
            anchor_time_ms: Optional[int] = None,
            context_before: int = 10,
            context_after: int = 10,
    ) -> str:
        def _error(msg: str) -> str:
            return json.dumps({"ok": False, "error": msg}, ensure_ascii=False)

        try:
            _, resolved_region, resolved_logstore = await _resolve_app_context(
                app_name, self.appcenter_client
            )
        except ValueError as exc:
            return _error(str(exc))

        # Check if SLS is configured
        configured, err_msg = self.client.check_configured(resolved_region)
        if not configured:
            return _error(err_msg)

        if not trace_id and not request_id:
            return _error("Either trace_id or request_id must be provided.")

        # Build query
        if trace_id:
            query = f'trace_id:"{trace_id}"'
        else:
            query = f'request_id:"{request_id}"'

        if anchor_time_ms:
            return await self._context_query(
                query, start_time_ms, end_time_ms, anchor_time_ms,
                context_before, context_after, resolved_region, resolved_logstore
            )
        else:
            return await self._basic_query(
                query, start_time_ms, end_time_ms, resolved_region, resolved_logstore
            )

    async def _basic_query(
            self,
            query: str,
            start_time_ms: int,
            end_time_ms: int,
            region: Optional[str],
            logstore: str,
    ) -> str:
        """Basic trace query without context."""
        result = await self.client.query_logs(
            query=query,
            from_time_ms=start_time_ms,
            to_time_ms=end_time_ms,
            limit=200,
            reverse=False,
            region=region,
            logstore=logstore,
        )

        if not result.get("ok"):
            return json.dumps(result, ensure_ascii=False)

        raw_logs = result.get("logs", [])
        trimmed_logs = [_trim_log_entry(log) for log in raw_logs]

        output = json.dumps({
            "ok": True,
            "mode": "trace",
            "logs": trimmed_logs,
            "count": len(trimmed_logs),
            "query": query,
            "region": result.get("region"),
        }, ensure_ascii=False)
        return _truncate_output(output)

    async def _context_query(
            self,
            query: str,
            start_time_ms: int,
            end_time_ms: int,
            anchor_time_ms: int,
            context_before: int,
            context_after: int,
            region: Optional[str],
            logstore: str,
    ) -> str:
        """Query logs around an anchor timestamp."""
        before_result = await self.client.query_logs(
            query=query,
            from_time_ms=start_time_ms,
            to_time_ms=anchor_time_ms,
            limit=context_before,
            reverse=True,
            region=region,
            logstore=logstore,
        )

        after_result = await self.client.query_logs(
            query=query,
            from_time_ms=anchor_time_ms,
            to_time_ms=end_time_ms,
            limit=context_after,
            reverse=False,
            region=region,
            logstore=logstore,
        )

        before_logs = before_result.get("logs", []) if before_result.get("ok") else []
        after_logs = after_result.get("logs", []) if after_result.get("ok") else []

        # Reverse before_logs to get chronological order
        before_logs = list(reversed(before_logs))

        trimmed_before = [_trim_log_entry(log) for log in before_logs]
        trimmed_after = [_trim_log_entry(log) for log in after_logs]

        output = json.dumps({
            "ok": True,
            "mode": "context",
            "anchor_time_ms": anchor_time_ms,
            "before_logs": trimmed_before,
            "after_logs": trimmed_after,
            "before_count": len(trimmed_before),
            "after_count": len(trimmed_after),
            "query": query,
            "region": before_result.get("region") or after_result.get("region"),
        }, ensure_ascii=False)
        return _truncate_output(output)


def get_tool_defs() -> list["ToolDef"]:
    """Get framework-agnostic tool definitions for log tools.

    Note: app_name is now a required parameter in each tool's input schema,
    allowing the LLM to specify which service to query (supports multi-service analysis).

    Returns:
        List of ToolDef instances that can be converted to various formats.
    """
    from atticus.tools.base import ToolDef

    # Create tool instances to get their handler methods
    stats_tool = LogStatsTool()
    search_tool = LogSearchTool()
    trace_tool = LogTraceTool()

    return [
        ToolDef(
            name="log_stats",
            description=(
                "Statistical analysis of logs:\n"
                "- error_trend: Time-bucketed ERROR counts with auto-computed summary "
                "(total/min/max/avg, spike detection, trend direction). "
                "Supports optional compare_periods=['yesterday','last_week'] for period comparison.\n"
                "- error_classify: Group ERROR logs by field (auto-filters level:ERROR). "
                "Use group_by='content:field' to extract patterns from log content.\n"
                "- pattern_detect: Detect common log patterns via clustering (searches ALL logs).\n\n"
                "Use error_trend + error_classify to understand ERROR landscape before log_search."
            ),
            parameters=LogStatsInput,
            handler=stats_tool._run,
        ),
        ToolDef(
            name="log_search",
            description=(
                "Search logs with two modes:\n"
                "- mode='cluster': Group logs by pattern, returns top error patterns with counts. "
                "Use FIRST to understand error landscape before sampling.\n"
                "- mode='sample': Return raw logs matching query. Use AFTER clustering to get evidence.\n\n"
                "Best practice: cluster first to find patterns, then sample specific patterns.\n"
                "Anti-pattern: Don't use query='*' with sample mode - too broad, wastes tokens."
            ),
            parameters=LogSearchInput,
            handler=search_tool._run,
        ),
        ToolDef(
            name="log_trace",
            description=(
                "Query logs by trace_id or request_id for end-to-end request investigation.\n"
                "Use AFTER identifying specific patterns via log_search(mode='cluster').\n"
                "Supports context query: provide anchor_time_ms to get logs before/after a specific point."
            ),
            parameters=LogTraceInput,
            handler=trace_tool._run,
        ),
    ]


def get_log_tools() -> list[StructuredTool]:
    """Factory to build SLS log tools.

    Note: app_name is now a required parameter in each tool's input schema.
    """
    from atticus.tools.adapters.langchain import to_langchain_list

    return to_langchain_list(get_tool_defs())
