from __future__ import annotations

import asyncio
import json
import re
from typing import Any, Literal, Optional

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from atticus.tools.apm.appcenter_client import AppCenterClient
from atticus.tools.apm.rhino_client import RhinoAPMClient


RuntimeMetric = Literal[
    "cpu",
    "mem",
    "podNet",
    "podIn",
    "podOut",
    "podCnt",
    "cpuThrottled",
    "file",
]


class APMRuntimeMetricsInput(BaseModel):
    """Input schema for pod runtime metrics."""

    start_time_ms: int = Field(..., description="Start time (epoch ms).")
    end_time_ms: int = Field(..., description="End time (epoch ms).")
    app_name: str = Field(..., description="App name (required). Service name to query.")

    pod: str = Field(..., description="Pod name.")
    container: Optional[str] = Field(default=None, description="Container name (defaults to app_name if not provided).")

    metrics: list[RuntimeMetric] = Field(default=["cpu"], description="Metrics to query: cpu/mem/podNet/podIn/podOut/podCnt/cpuThrottled/file.")
    max_concurrency: int = Field(default=3, ge=1, le=10, description="Max concurrent requests.")


class RhinoRuntimeMetricsTool:
    """Pod runtime metrics tool backed by /api/apm/query/runtimeMetrics."""

    _METRIC_TO_TYPE: dict[str, str] = {
        "cpu": "cpu",
        "mem": "mem",
        "podNet": "podNet",
        "podIn": "podIn",
        "podOut": "podOut",
        "podCnt": "podCnt",
        "cpuThrottled": "cpuThrottled",
        "file": "file",
    }

    _POD_NAME_RE = re.compile(r"^(.+)-[a-z0-9]{6,10}-[a-z0-9]{5}$")

    def __init__(
        self,
        *,
        client: Optional[RhinoAPMClient] = None,
        appcenter_client: Optional[AppCenterClient] = None,
    ):
        self.client = client or RhinoAPMClient()
        self.appcenter_client = appcenter_client or AppCenterClient()

    @classmethod
    def _infer_container_from_pod(cls, pod: str) -> Optional[str]:
        """Infer container name from K8s Deployment pod name (e.g. java-alert-api-79ccc9dbd9-79xcb -> java-alert-api)."""
        m = cls._POD_NAME_RE.match((pod or "").strip())
        return m.group(1) if m else None

    def as_tool(self) -> StructuredTool:
        async def _runner(**kwargs):
            return await self._run(**kwargs)

        return StructuredTool.from_function(
            name="apm_query_runtime_metrics",
            description="Query pod runtime timeseries: cpu/mem/podNet/podIn/podOut/podCnt/cpuThrottled/file.",
            func=lambda **_: None,  # sync placeholder
            coroutine=_runner,
            args_schema=APMRuntimeMetricsInput,
        )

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
    def _normalize_matrix(metric_key: str, body: dict) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        result = (body or {}).get("result") or []
        for item in result:
            metric = (item or {}).get("metric") or {}
            unit = (metric.get("unit") or "").strip()
            points = []
            for v in (item or {}).get("values") or []:
                try:
                    ts = int(v.get("time"))
                    val = float(v.get("value"))
                except Exception:
                    continue
                points.append({"ts": ts, "value": val})
            points = RhinoRuntimeMetricsTool._downsample_points(points)
            out.append(
                {
                    "metric": metric_key,
                    "unit": unit,
                    "tags": {k: metric.get(k) for k in ("container",) if metric.get(k) is not None},
                    "display_name": metric.get("name"),
                    "points": points,
                }
            )
        return out

    async def _run(
        self,
        start_time_ms: int,
        end_time_ms: int,
        pod: str,
        app_name: str,
        metrics: Optional[list[str]] = None,
        container: Optional[str] = None,
        max_concurrency: int = 3,
    ) -> str:
        resolved_name = (app_name or "").strip()
        resolved_container = (container or "").strip() or self._infer_container_from_pod(pod) or resolved_name or None
        metrics_to_query = metrics or ["cpu"]

        result: dict[str, Any] = {
            "meta": {
                "app_id": None,
                "service_name": resolved_name,
                "pod": pod,
                "container": resolved_container,
                "start_time_ms": start_time_ms,
                "end_time_ms": end_time_ms,
                "metrics": metrics_to_query,
                "types": [self._METRIC_TO_TYPE.get(m) for m in metrics_to_query],
            },
            "series": [],
            "errors": [],
        }

        if not resolved_name:
            result["errors"].append({"where": "input", "error": "Missing app_name. Please specify the service name."})
            return json.dumps(result, ensure_ascii=False)

        invalid = [m for m in metrics_to_query if m not in self._METRIC_TO_TYPE]
        if invalid:
            result["errors"].append({"where": "input", "error": f"unsupported metrics: {', '.join(invalid)}"})
            metrics_to_query = [m for m in metrics_to_query if m in self._METRIC_TO_TYPE]
        if not metrics_to_query:
            return json.dumps(result, ensure_ascii=False)

        # Resolve app_id from AppCenter
        try:
            resolved_app_id = await self.appcenter_client.resolve_app_id_exact(name=resolved_name)
        except Exception as e:
            result["errors"].append({"where": "resolve_app_id", "error": str(e)})
            return json.dumps(result, ensure_ascii=False)
        if not resolved_app_id:
            result["errors"].append(
                {"where": "resolve_app_id", "error": f"AppCenter has no exact match for '{resolved_name}'"}
            )
            return json.dumps(result, ensure_ascii=False)
        result["meta"]["app_id"] = resolved_app_id

        if not resolved_container:
            result["errors"].append(
                {
                    "where": "input",
                    "error": "container is required (or provide service_name to infer it).",
                }
            )
            return json.dumps(result, ensure_ascii=False)

        semaphore = asyncio.Semaphore(max(1, min(int(max_concurrency), 10)))

        async def _fetch(metric_key: str) -> tuple[str, list[dict[str, Any]], Optional[str]]:
            payload: dict[str, Any] = {
                "appId": resolved_app_id,
                "name": resolved_name,
                "startTime": start_time_ms,
                "endTime": end_time_ms,
                "pod": pod,
                "container": resolved_container,
                "type": self._METRIC_TO_TYPE[metric_key],
            }
            async with semaphore:
                try:
                    raw = await self.client.post_json("/api/apm/query/runtimeMetrics", payload)
                except Exception as e:
                    return metric_key, [], str(e)

            status = raw.get("status") if isinstance(raw, dict) else None
            if isinstance(status, dict):
                code = status.get("code")
                if code not in (0, "0", None):
                    return metric_key, [], f"status.code={code}"

            body = raw.get("body") if isinstance(raw, dict) else None
            if not isinstance(body, dict):
                return metric_key, [], "unexpected response body shape"

            return metric_key, self._normalize_matrix(metric_key, body), None

        tasks = [_fetch(m) for m in metrics_to_query]
        for metric_key, series, error in await asyncio.gather(*tasks):
            if error:
                result["errors"].append({"where": "runtimeMetrics", "metric": metric_key, "error": error})
                continue
            result["series"].extend(series)
        return json.dumps(result, ensure_ascii=False)

