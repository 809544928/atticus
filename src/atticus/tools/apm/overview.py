"""APM Overview Tool - One-shot overview for common performance issues.

This tool combines multiple APM queries into a single call to reduce LLM round-trips:
1. Golden metrics with statistical summaries (QPS, latency, SLA, error QPS)
2. Change events (deployments, config changes)
3. Anomaly detection with automatic thresholds + SLO breach detection

Reduces typical 3-5 tool calls to 1, saving ~10-20s of LLM inference time.
"""

from __future__ import annotations

import asyncio
import json
import statistics
from dataclasses import dataclass
from typing import Any, Optional

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from atticus.tools.apm.appcenter_client import AppCenterClient
from atticus.tools.apm.change_events import DEFAULT_EXCLUDE_PLATFORMS
from atticus.tools.apm.rhino_client import RhinoAPMClient


class APMOverviewInput(BaseModel):
    """Input schema for apm_overview tool."""

    start_time_ms: int = Field(..., description="Start time (epoch ms).")
    end_time_ms: int = Field(..., description="End time (epoch ms).")
    app_name: str = Field(..., description="App name (required). Service name to diagnose.")
    # Thresholds from SOP (optional)
    latency_p99_threshold_ms: Optional[float] = Field(
        default=None, description="P99 latency threshold in ms (from SOP)."
    )
    error_rate_threshold: Optional[float] = Field(
        default=None, description="Error rate threshold as ratio 0-1 (from SOP)."
    )
    sla_threshold: Optional[float] = Field(
        default=None, description="SLA threshold as ratio 0-1 (from SOP)."
    )


@dataclass
class DiagnoseResult:
    """Result of apm_overview."""

    golden_metrics: dict[str, Any]
    change_events: list[dict[str, Any]]
    anomalies: list[dict[str, Any]]
    errors: list[dict[str, Any]]


class APMOverviewTool:
    """One-shot APM overview tool that combines multiple queries."""

    # Default thresholds if not provided
    DEFAULT_LATENCY_P99_THRESHOLD_MS = 500.0
    DEFAULT_ERROR_RATE_THRESHOLD = 0.01  # 1%
    DEFAULT_SLA_THRESHOLD = 0.999  # 99.9%

    def __init__(
        self,
        *,
        client: Optional[RhinoAPMClient] = None,
        appcenter_client: Optional[AppCenterClient] = None,
    ):
        self.client = client or RhinoAPMClient()
        self.appcenter_client = appcenter_client or AppCenterClient()

    def as_tool(self) -> StructuredTool:
        async def _runner(**kwargs):
            return await self._run(**kwargs)

        return StructuredTool.from_function(
            name="apm_overview",
            description=(
                "One-shot APM overview: fetches golden metrics + change events + anomaly detection. "
                "Use this FIRST to get a comprehensive view before drilling down. "
                "Optionally pass SOP thresholds (latency_p99_threshold_ms, error_rate_threshold, sla_threshold)."
            ),
            func=lambda **_: None,  # sync placeholder
            coroutine=_runner,
            args_schema=APMOverviewInput,
        )

    @staticmethod
    def _choose_step_seconds(start_time_ms: int, end_time_ms: int) -> int:
        duration_seconds = max(0, int((end_time_ms - start_time_ms) / 1000))
        if duration_seconds <= 2 * 60 * 60:
            return 60
        if duration_seconds <= 6 * 60 * 60:
            return 120
        if duration_seconds <= 24 * 60 * 60:
            return 300
        if duration_seconds <= 3 * 24 * 60 * 60:
            return 900
        return 3600

    async def _run(
        self,
        start_time_ms: int,
        end_time_ms: int,
        app_name: str,
        latency_p99_threshold_ms: Optional[float] = None,
        error_rate_threshold: Optional[float] = None,
        sla_threshold: Optional[float] = None,
    ) -> str:
        resolved_name = (app_name or "").strip()
        if not resolved_name:
            return json.dumps(
                {"ok": False, "error": "Missing app_name. Please specify the service name to diagnose."},
                ensure_ascii=False,
            )

        # Resolve app_id from AppCenter
        try:
            resolved_app_id = await self.appcenter_client.resolve_app_id_exact(name=resolved_name)
        except Exception as e:
            return json.dumps(
                {"ok": False, "error": f"Failed to resolve app_id: {e}"},
                ensure_ascii=False,
            )
        if not resolved_app_id:
            return json.dumps(
                {"ok": False, "error": f"AppCenter has no exact match for '{resolved_name}'"},
                ensure_ascii=False,
            )

        # Use thresholds from input or defaults
        thresholds = {
            "latency_p99_ms": latency_p99_threshold_ms if latency_p99_threshold_ms is not None else self.DEFAULT_LATENCY_P99_THRESHOLD_MS,
            "error_rate": error_rate_threshold if error_rate_threshold is not None else self.DEFAULT_ERROR_RATE_THRESHOLD,
            "sla": sla_threshold if sla_threshold is not None else self.DEFAULT_SLA_THRESHOLD,
        }

        step_seconds = self._choose_step_seconds(start_time_ms, end_time_ms)
        base_payload = {
            "appId": resolved_app_id,
            "name": resolved_name,
            "startTime": start_time_ms,
            "endTime": end_time_ms,
        }

        result: dict[str, Any] = {
            "ok": True,
            "meta": {
                "app_id": resolved_app_id,
                "service_name": resolved_name,
                "start_time_ms": start_time_ms,
                "end_time_ms": end_time_ms,
                "step_seconds": step_seconds,
                "thresholds": thresholds,
            },
            "overview": None,
            "key_metrics": {},
            "change_events": [],
            "anomalies": [],
            "errors": [],
        }

        # Parallel fetch: overview, key timeseries, and change events
        async def fetch_overview():
            try:
                raw = await self.client.post_json("/api/apm/query/statisticsMetrics", base_payload)
                return self._parse_overview(raw.get("body") or [])
            except Exception as e:
                return {"error": str(e)}

        async def fetch_timeseries(
            series_type: str,
            rhino_type: str,
            extra_params: dict = None,
            *,
            filter_display_name: str | None = None,
        ):
            try:
                payload = {**base_payload, "type": rhino_type, **(extra_params or {})}
                raw = await self.client.post_json("/api/apm/query/apmMetrics", payload)
                body = raw.get("body") or {}
                all_series = body.get("result") or []

                target_series = None
                slo_target = None

                if filter_display_name:
                    for s in all_series:
                        dn = ((s.get("metric") or {}).get("name") or "").strip().lower()
                        if dn == filter_display_name:
                            target_series = s
                            break
                elif series_type == "sla":
                    for s in all_series:
                        dn = ((s.get("metric") or {}).get("name") or "").strip().lower()
                        if "slo" in dn:
                            slo_values = s.get("values") or []
                            if slo_values:
                                try:
                                    slo_target = float(slo_values[0].get("value", 0))
                                except (ValueError, TypeError):
                                    pass
                        elif target_series is None:
                            target_series = s
                else:
                    target_series = all_series[0] if all_series else None

                if target_series is None:
                    return series_type, {"latest": None, "points_count": 0}

                data_points = target_series.get("values") or []
                summary = self._summarize_timeseries(data_points)

                if series_type == "sla" and slo_target is not None:
                    summary["slo_target"] = slo_target
                    violations = self._detect_slo_violations(
                        data_points, slo_target, step_seconds
                    )
                    if violations:
                        summary["slo_violations"] = violations

                return series_type, summary
            except Exception as e:
                return series_type, {"error": str(e)}

        async def fetch_change_events():
            try:
                resolved_region = await self.appcenter_client.resolve_app_region_exact(
                    name=resolved_name
                )
                ce_payload = {
                    "queryGroup": [{"appList": [resolved_name]}],
                    "beginTime": start_time_ms,
                    "endTime": end_time_ms,
                    "page": 1,
                    "pageSize": 20,
                }
                ce_headers = {
                    "fintopia-rhino-env": "prod",
                    "fintopia-rhino-region": resolved_region or "",
                }
                raw = await self.client.post_json(
                    "/api/v1/openApi/changeEvent/viewV2",
                    ce_payload,
                    headers=ce_headers,
                )
                return self._parse_change_events(raw.get("body") or {})
            except Exception as e:
                return [{"error": str(e)}]

        # Execute all fetches in parallel
        tasks = [
            fetch_overview(),
            fetch_timeseries("latency_p99_ms", "app-tp", {"topPercentile": 99}),
            fetch_timeseries("qps", "app-qps"),
            fetch_timeseries("sla", "app-sla"),
            fetch_timeseries(
                "upstream_error_qps", "up-success-err-qps",
                filter_display_name="errqps",
            ),
            fetch_timeseries(
                "downstream_error_qps", "down-success-err-qps",
                filter_display_name="errqps",
            ),
            fetch_change_events(),
        ]

        results = await asyncio.gather(*tasks, return_exceptions=True)

        # Process results
        overview_result = results[0]
        if isinstance(overview_result, dict) and "error" not in overview_result:
            result["overview"] = overview_result
        elif isinstance(overview_result, dict):
            result["errors"].append({"where": "overview", "error": overview_result.get("error")})

        # Process timeseries results (indices 1..5)
        for i in range(1, 6):
            ts_result = results[i]
            if isinstance(ts_result, tuple):
                series_name, value = ts_result
                if isinstance(value, dict) and "error" in value:
                    result["errors"].append({"where": series_name, "error": value["error"]})
                else:
                    result["key_metrics"][series_name] = value

        # Process change events
        change_events_result = results[6]
        if isinstance(change_events_result, list):
            result["change_events"] = change_events_result
        elif isinstance(change_events_result, Exception):
            result["errors"].append({"where": "change_events", "error": str(change_events_result)})

        # Anomaly detection
        result["anomalies"] = self._detect_anomalies(result, thresholds)

        return json.dumps(result, ensure_ascii=False)

    @staticmethod
    def _parse_overview(items: list) -> dict[str, Any]:
        """Parse overview statistics."""
        mapping = {i.get("type"): i.get("value") for i in (items or []) if isinstance(i, dict)}

        def parse_float(s: str) -> Optional[float]:
            s = (s or "").strip().replace(",", "")
            if not s:
                return None
            # Handle k/m/g suffixes
            multipliers = {"k": 1_000, "m": 1_000_000, "g": 1_000_000_000, "w": 10_000}
            if s and s[-1].lower() in multipliers:
                try:
                    return float(s[:-1]) * multipliers[s[-1].lower()]
                except ValueError:
                    return None
            try:
                return float(s)
            except ValueError:
                return None

        def parse_percent(s: str) -> Optional[float]:
            s = (s or "").strip()
            if s.endswith("%"):
                try:
                    return float(s[:-1]) / 100.0
                except ValueError:
                    return None
            return parse_float(s)

        def parse_ms(s: str) -> Optional[float]:
            import re
            s = (s or "").strip().lower()
            m = re.match(r"^\s*([0-9]*\.?[0-9]+)\s*(ms|s)?\s*$", s)
            if not m:
                return None
            val = float(m.group(1))
            unit = m.group(2) or "ms"
            return val * 1000.0 if unit == "s" else val

        return {
            "request_count": int(parse_float(mapping.get("request") or "") or 0),
            "qps_avg": parse_float(mapping.get("qps") or ""),
            "latency_avg_ms": parse_ms(mapping.get("latency") or ""),
            "error_rate": parse_percent(mapping.get("err") or ""),
            "gc_count": int(parse_float(mapping.get("gc") or "") or 0),
            "cpu_avg_pct": parse_percent(mapping.get("cpu") or ""),
            "mem_avg_pct": parse_percent(mapping.get("mem") or ""),
        }

    @staticmethod
    def _summarize_timeseries(data_points: list[dict]) -> dict[str, Any]:
        """Compute statistical summary from time series data points.

        Each data_point is expected to have 'time' (epoch seconds) and 'value'.
        Returns: latest, latest_ts, points_count, min, max, avg, trend,
                 change_pct (if computable), peak_ts (if peak != latest),
                 spikes (if detected, up to 5).
        """
        if not data_points:
            return {"latest": None, "points_count": 0}

        vals: list[float] = []
        times: list[int] = []
        for pt in data_points:
            try:
                vals.append(float(pt.get("value", 0)))
                times.append(int(pt.get("time", 0)))
            except (ValueError, TypeError):
                continue

        n = len(vals)
        if n == 0:
            return {"latest": None, "points_count": 0}

        latest = vals[-1]
        latest_ts = times[-1]
        min_val = min(vals)
        max_val = max(vals)
        avg_val = round(statistics.mean(vals), 4)

        peak_idx = vals.index(max_val)
        summary: dict[str, Any] = {
            "points_count": n,
            "latest": latest,
            "latest_ts": latest_ts,
            "min": min_val,
            "max": max_val,
            "avg": avg_val,
        }

        if peak_idx != n - 1:
            summary["peak_ts"] = times[peak_idx]

        # --- Trend detection (std-dev adaptive) ---
        std_dev = statistics.pstdev(vals) if n >= 2 else 0.0
        third = max(1, n // 3)
        first_avg = statistics.mean(vals[:third])
        last_avg = statistics.mean(vals[-third:])
        delta = last_avg - first_avg

        if std_dev == 0:
            trend = "stable"
        elif abs(delta) > 1.5 * std_dev:
            trend = "rising" if delta > 0 else "falling"
        else:
            trend = "stable"

        summary["trend"] = trend

        if first_avg != 0:
            summary["change_pct"] = round((last_avg - first_avg) / first_avg * 100, 1)

        # --- Spike detection (sliding window + z-score) ---
        if n >= 3 and std_dev > 0:
            window_size = 5 if n > 50 else 3 if n > 10 else 2
            spikes: list[dict[str, Any]] = []
            for i in range(window_size, n):
                baseline = statistics.mean(vals[i - window_size : i])
                deviation = vals[i] - baseline
                z_score = deviation / std_dev
                if abs(z_score) >= 3.0:
                    spikes.append({
                        "ts": times[i],
                        "value": vals[i],
                        "baseline": round(baseline, 4),
                        "z_score": round(z_score, 2),
                    })
            if spikes:
                spikes.sort(key=lambda s: abs(s["z_score"]), reverse=True)
                summary["spikes"] = spikes[:5]

        return summary

    @staticmethod
    def _detect_slo_violations(
        data_points: list[dict], slo_target: float, step_seconds: int,
    ) -> list[dict[str, Any]]:
        """Find continuous time ranges where SLA drops below SLO target."""
        violations: list[dict[str, Any]] = []
        in_violation = False
        start_ts = 0
        min_value = float("inf")

        for pt in data_points:
            try:
                ts = int(pt.get("time", 0))
                val = float(pt.get("value", 0))
            except (ValueError, TypeError):
                continue

            if val < slo_target:
                if not in_violation:
                    in_violation = True
                    start_ts = ts
                    min_value = val
                else:
                    min_value = min(min_value, val)
            else:
                if in_violation:
                    end_ts = ts - step_seconds
                    violations.append({
                        "start_ts": start_ts,
                        "end_ts": end_ts,
                        "min_value": min_value,
                        "duration_sec": end_ts - start_ts + step_seconds,
                    })
                    in_violation = False

        if in_violation:
            try:
                last_ts = int(data_points[-1].get("time", 0))
            except (ValueError, TypeError):
                last_ts = ts  # fall back to last successfully parsed timestamp
            violations.append({
                "start_ts": start_ts,
                "end_ts": last_ts,
                "min_value": min_value,
                "duration_sec": last_ts - start_ts + step_seconds,
            })

        return violations

    @staticmethod
    def _parse_change_events(body: dict) -> list[dict[str, Any]]:
        """Parse change events."""
        raw_data = body.get("data")
        if isinstance(raw_data, dict):
            raw_events = raw_data.get("data") or raw_data.get("content") or []
        elif isinstance(raw_data, list):
            raw_events = raw_data
        else:
            raw_events = body.get("records") or body.get("content") or body.get("list") or []

        if not isinstance(raw_events, list):
            raw_events = []

        events = []
        for record in raw_events[:10]:
            if not isinstance(record, dict):
                continue
            if record.get("triggerPlatform") in DEFAULT_EXCLUDE_PLATFORMS:
                continue
            events.append({
                "type": record.get("type"),
                "time_ms": record.get("time"),
                "description": record.get("desc") or record.get("description"),
                "operator": record.get("operator"),
                "platform": record.get("triggerPlatform"),
            })
        return events

    @staticmethod
    def _detect_anomalies(result: dict, thresholds: dict) -> list[dict[str, Any]]:
        """Detect anomalies based on thresholds and SLO violations."""
        anomalies = []
        key_metrics = result.get("key_metrics", {})
        overview = result.get("overview") or {}

        p99 = key_metrics.get("latency_p99_ms", {}).get("latest")
        if p99 is not None and p99 > thresholds["latency_p99_ms"]:
            anomalies.append({
                "type": "latency_high",
                "metric": "latency_p99_ms",
                "value": p99,
                "threshold": thresholds["latency_p99_ms"],
                "severity": "critical" if p99 > thresholds["latency_p99_ms"] * 2 else "warning",
            })

        error_rate = overview.get("error_rate")
        if error_rate is not None and error_rate > thresholds["error_rate"]:
            anomalies.append({
                "type": "error_rate_high",
                "metric": "error_rate",
                "value": error_rate,
                "threshold": thresholds["error_rate"],
                "severity": "critical" if error_rate > thresholds["error_rate"] * 2 else "warning",
            })

        sla_summary = key_metrics.get("sla", {})
        sla = sla_summary.get("latest")
        if sla is not None:
            sla_ratio = sla / 100.0 if sla > 1 else sla
            if sla_ratio < thresholds["sla"]:
                anomalies.append({
                    "type": "sla_violation",
                    "metric": "sla",
                    "value": sla_ratio,
                    "threshold": thresholds["sla"],
                    "severity": "critical",
                })

        slo_violations = sla_summary.get("slo_violations")
        if slo_violations:
            total_duration = sum(v.get("duration_sec", 0) for v in slo_violations)
            anomalies.append({
                "type": "slo_breach",
                "metric": "sla",
                "violation_count": len(slo_violations),
                "total_duration_sec": total_duration,
                "slo_target": sla_summary.get("slo_target"),
                "severity": "critical" if total_duration > 600 else "warning",
            })

        change_events = result.get("change_events", [])
        recent_deploys = [e for e in change_events if e.get("type") in ("deploy", "deployment", "release")]
        if recent_deploys and anomalies:
            anomalies.append({
                "type": "recent_deployment",
                "metric": "change_event",
                "value": len(recent_deploys),
                "description": f"Found {len(recent_deploys)} recent deployment(s) - may correlate with anomalies",
                "severity": "info",
            })

        return anomalies