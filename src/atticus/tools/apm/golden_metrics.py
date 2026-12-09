from __future__ import annotations

import asyncio
import json
import re
from typing import Any, Optional

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from atticus.tools.apm.appcenter_client import AppCenterClient
from atticus.tools.apm.rhino_client import RhinoAPMClient


class APMGoldenMetricsInput(BaseModel):
    """Input schema for querying Rhino golden metrics."""

    start_time_ms: int = Field(..., description="Start time (epoch ms).")
    end_time_ms: int = Field(..., description="End time (epoch ms).")
    app_name: str = Field(..., description="App name (required). Service name to query.")
    pod: Optional[str] = Field(default=None, description="Pod name for instance-level metrics.")

    include_overview: bool = Field(default=True, description="Include overview stats.")
    series: list[str] = Field(
        default_factory=lambda: ["sla", "qps", "latency_p99_ms", "upstream_error_qps", "downstream_error_qps", "gc", "cpu", "mem"],
        description="Timeseries: sla/qps/latency_p50-99_ms/upstream_*/downstream_*/gc/cpu/mem.",
    )


class RhinoGoldenMetricsTool:
    """Golden metrics tool backed by Rhino APM API."""

    _SERIES_TO_RHINO_TYPE: dict[str, str] = {
        "sla": "app-sla",
        "qps": "app-qps",
        "latency_p50_ms": "app-tp",
        "latency_p90_ms": "app-tp",
        "latency_p95_ms": "app-tp",
        "latency_p99_ms": "app-tp",
        "upstream_error_qps": "up-success-err-qps",
        "upstream_success_qps": "up-success-err-qps",
        "upstream_error_qps_by_type": "up-err-qps-groupby-code",
        "upstream_error_rate_by_type": "up-err-rate-groupby-code",
        "upstream_error_qps_biz_by_code": "up-err-qps-biz-group",
        "upstream_error_qps_sys_by_code": "up-err-qps-http-group",
        # Downstream totals: returns two series: errQps + successQps
        "downstream_error_qps": "down-success-err-qps",
        "downstream_success_qps": "down-success-err-qps",
        # Downstream failures split by type (biz/http)
        "downstream_error_qps_by_type": "down-err-qps-groupby-code",
        "downstream_error_rate_by_type": "down-err-rate-groupby-code",
        "downstream_error_qps_biz_by_code": "down-err-qps-biz-group",
        "downstream_error_qps_sys_by_code": "down-err-qps-http-group",
        "gc": "app-gc",
        "cpu": "app-cpu",
        "mem": "app-mem",
    }

    _LATENCY_SERIES_TO_PERCENTILE: dict[str, int] = {
        "latency_p50_ms": 50,
        "latency_p90_ms": 90,
        "latency_p95_ms": 95,
        "latency_p99_ms": 99,
    }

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
            name="apm_query_golden_metrics",
            description=(
                "Query golden metrics from Rhino APM (overview + timeseries). "
                "Returns JSON with meta/overview/timeseries/errors."
            ),
            func=lambda **_: None,  # sync placeholder
            coroutine=_runner,
            args_schema=APMGoldenMetricsInput,
        )

    async def _run(
        self,
        start_time_ms: int,
        end_time_ms: int,
        app_name: str,
        pod: Optional[str] = None,
        include_overview: bool = True,
        series: Optional[list[str]] = None,
    ) -> str:
        # deploy_stage is not exposed to LLM - always use None (all stages)
        deploy_stage: Optional[str] = None
        def _error_response(message: str) -> str:
            return json.dumps({"ok": False, "error": message}, ensure_ascii=False)

        resolved_name = app_name.strip() if app_name else ""
        if not resolved_name:
            return _error_response("Missing app_name. Please specify the service name to query.")

        # Resolve app_id from AppCenter by exact name match
        try:
            resolved_app_id = await self.appcenter_client.resolve_app_id_exact(name=resolved_name)
        except Exception as e:
            return _error_response(f"Failed to resolve app_id from AppCenter: {str(e)}")
        if not resolved_app_id:
            return _error_response(
                f"AppCenter has no exact match for '{resolved_name}'. "
                "Please verify the app_name is correct."
            )

        step_seconds = self._choose_step_seconds(start_time_ms, end_time_ms)
        result: dict[str, Any] = {
            "meta": {
                "app_id": resolved_app_id,
                "service_name": resolved_name,
                "start_time_ms": start_time_ms,
                "end_time_ms": end_time_ms,
                "step_seconds": step_seconds,
                "deploy_stage": deploy_stage,
                "pod": pod,
            },
            "overview": None,
            "timeseries": [],
            "errors": [],
        }

        base_payload: dict[str, Any] = {
            "appId": resolved_app_id,
            "name": resolved_name,
            "startTime": start_time_ms,
            "endTime": end_time_ms,
        }
        if deploy_stage:
            # Rhino dashboard uses 'deployStage' (camelCase)
            base_payload["deployStage"] = deploy_stage
        if pod:
            base_payload["pod"] = pod

        if include_overview:
            try:
                raw = await self.client.post_json("/api/apm/query/statisticsMetrics", base_payload)
                body = raw.get("body") or []
                result["overview"] = self._normalize_overview(body)
            except Exception as e:
                result["errors"].append({"where": "statisticsMetrics", "error": str(e)})

        semaphore = asyncio.Semaphore(5)
        valid_series: list[str] = []
        for s in (series or []):
            if s not in self._SERIES_TO_RHINO_TYPE:
                result["errors"].append({"where": "apmMetrics", "error": f"unsupported series: {s}"})
            else:
                valid_series.append(s)

        async def _fetch_series(s: str) -> tuple[str, list[dict[str, Any]], Optional[str]]:
            rhino_type = self._SERIES_TO_RHINO_TYPE[s]
            payload = {
                **base_payload,
                "type": rhino_type,
                **(
                    {"topPercentile": self._LATENCY_SERIES_TO_PERCENTILE[s]}
                    if rhino_type == "app-tp" and s in self._LATENCY_SERIES_TO_PERCENTILE
                    else {}
                ),
            }
            async with semaphore:
                try:
                    raw = await self.client.post_json("/api/apm/query/apmMetrics", payload)
                except Exception as e:
                    return s, [], str(e)
            body = raw.get("body") or {}
            items = self._post_process_series(s, body, deploy_stage)
            return s, items, None

        for s, items, error in await asyncio.gather(*[_fetch_series(s) for s in valid_series]):
            if error:
                result["errors"].append({"where": f"apmMetrics:{self._SERIES_TO_RHINO_TYPE.get(s, s)}", "error": error})
            else:
                result["timeseries"].extend(items)

        return json.dumps(result, ensure_ascii=False)

    _UPSTREAM_DOWNSTREAM_SERIES = frozenset({
        "upstream_error_qps", "upstream_success_qps",
        "downstream_error_qps", "downstream_success_qps",
    })

    @classmethod
    def _post_process_series(
        cls, s: str, body: dict, deploy_stage: Optional[str],
    ) -> list[dict[str, Any]]:
        """Extract timeseries items from a raw API body, applying series-specific filtering."""
        if s == "sla":
            items = cls._normalize_matrix("sla", body, deploy_stage)
            for item in cls._normalize_matrix("slo", body, deploy_stage):
                dn = (item.get("display_name") or "").lower()
                if dn == "slo" or "slo" in dn:
                    items.append(item)
            return items

        if s in cls._UPSTREAM_DOWNSTREAM_SERIES:
            want = "errqps" if s in ("upstream_error_qps", "downstream_error_qps") else "successqps"
            return [
                item for item in cls._normalize_matrix(s, body, deploy_stage)
                if (item.get("display_name") or "").strip().lower() == want
            ]

        return cls._normalize_matrix(s, body, deploy_stage)

    @staticmethod
    def _parse_percent(s: str) -> Optional[float]:
        s = (s or "").strip()
        if not s:
            return None
        if s.endswith("%"):
            try:
                return float(s[:-1].strip())
            except ValueError:
                return None
        try:
            return float(s)
        except ValueError:
            return None

    @staticmethod
    def _parse_ms(s: str) -> Optional[float]:
        s = (s or "").strip().lower()
        if not s:
            return None
        m = re.match(r"^\s*([0-9]*\.?[0-9]+)\s*(ms|s)?\s*$", s)
        if not m:
            return None
        val = float(m.group(1))
        unit = m.group(2) or "ms"
        if unit == "s":
            return val * 1000.0
        return val

    @staticmethod
    def _parse_float(s: str) -> Optional[float]:
        s = (s or "").strip().lower().replace(",", "")
        if not s:
            return None
        # Support humanized suffixes commonly returned by dashboards:
        # - k = thousand, m = million, g = billion
        # - w = 10k (wan, 万) sometimes used in Chinese dashboards
        multipliers = {"k": 1_000.0, "m": 1_000_000.0, "g": 1_000_000_000.0, "w": 10_000.0}
        if s[-1] in multipliers:
            base = s[:-1].strip()
            try:
                return float(base) * multipliers[s[-1]]
            except ValueError:
                return None
        try:
            return float(s)
        except ValueError:
            return None

    @classmethod
    def _normalize_overview(cls, items: list[dict]) -> dict[str, Any]:
        mapping = {i.get("type"): i.get("value") for i in (items or []) if isinstance(i, dict)}
        overview: dict[str, Any] = {
            "request_count_total": int(cls._parse_float(mapping.get("request") or "") or 0),
            "qps_avg": cls._parse_float(mapping.get("qps") or ""),
            "latency_avg_ms": cls._parse_ms(mapping.get("latency") or ""),
            # Return error_rate as ratio (0..1)
            "error_rate": None,
            "extras": {},
        }
        err_pct = cls._parse_percent(mapping.get("err") or "")
        if err_pct is not None:
            overview["error_rate"] = err_pct / 100.0

        overview["extras"] = {
            "log_error_count": int(cls._parse_float(mapping.get("logErr") or "") or 0),
            "gc_count": int(cls._parse_float(mapping.get("gc") or "") or 0),
            "cpu_avg_pct": cls._parse_percent(mapping.get("cpu") or ""),
            "mem_avg_pct": cls._parse_percent(mapping.get("mem") or ""),
        }
        return overview

    @staticmethod
    def _downsample_points(points: list[dict[str, Any]], max_points: int = 120) -> list[dict[str, Any]]:
        if len(points) <= max_points:
            return points
        step = max(1, int(len(points) / max_points))
        sampled = points[::step]
        if sampled and sampled[-1] != points[-1]:
            sampled.append(points[-1])
        return sampled[:max_points]

    @staticmethod
    def _normalize_matrix(metric_name: str, body: dict, deploy_stage: Optional[str]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        result = (body or {}).get("result") or []
        for item in result:
            metric = (item or {}).get("metric") or {}
            if deploy_stage and metric.get("deploy_stage") != deploy_stage:
                continue
            unit = (metric.get("unit") or "").strip()
            points = []
            for v in (item or {}).get("values") or []:
                try:
                    ts = int(v.get("time"))
                    val = float(v.get("value"))
                except Exception:
                    continue
                points.append({"ts": ts, "value": val})
            points = RhinoGoldenMetricsTool._downsample_points(points)
            out.append(
                {
                    "metric": metric_name,
                    "unit": unit,
                    "tags": {k: metric.get(k) for k in ("deploy_stage",) if metric.get(k) is not None},
                    "display_name": metric.get("name"),
                    "points": points,
                }
            )
        return out
