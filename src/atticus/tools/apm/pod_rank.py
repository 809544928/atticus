"""Unified Pod ranking tool — replaces apm_rank_pods_by_runtime and apm_rank_pods_by_jvm.

A single ``apm_rank_pods`` tool with a ``scope`` parameter (``runtime`` or ``jvm``)
that dispatches to the corresponding Rhino APM endpoint.
"""

from __future__ import annotations

import json
import re
from typing import Any, Literal, Optional

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from atticus.tools.apm.appcenter_client import AppCenterClient
from atticus.tools.apm.rhino_client import RhinoAPMClient

Scope = Literal["runtime", "jvm"]
Order = Literal["asc", "desc"]

_RUNTIME_ORDER_BY: set[str] = {
    "age", "memUsage", "cpuUsage", "nodeName", "restartCount", "unhealthyCount",
}
_JVM_ORDER_BY: set[str] = {
    "age", "nodeName", "gcCount", "gcCost", "heapUsage", "nonHeapUsed",
}
_DEFAULT_ORDER_BY: dict[str, str] = {"runtime": "cpuUsage", "jvm": "gcCount"}
_ORDER_BY_FOR_SCOPE: dict[str, set[str]] = {"runtime": _RUNTIME_ORDER_BY, "jvm": _JVM_ORDER_BY}


class APMRankPodsInput(BaseModel):
    """Input schema for the unified pod ranking tool."""

    start_time_ms: int = Field(..., description="Start time (epoch ms).")
    end_time_ms: int = Field(..., description="End time (epoch ms).")
    app_name: str = Field(..., description="App name (required). Service name to query.")

    scope: Scope = Field(
        ...,
        description=(
            "runtime: rank by CPU/mem/restart/unhealthy (all services). "
            "jvm: rank by GC/heap/nonHeap (Java services only)."
        ),
    )
    order_by: Optional[str] = Field(
        default=None,
        description=(
            "Sort field. "
            "runtime: cpuUsage(default)/memUsage/restartCount/unhealthyCount/age/nodeName. "
            "jvm: gcCount(default)/gcCost/heapUsage/nonHeapUsed/age/nodeName."
        ),
    )
    order: Order = Field(default="desc", description="Sort order: asc/desc.")
    top_n: int = Field(default=10, ge=1, le=50, description="Top N pods.")


class APMRankPodsTool:
    """Unified pod ranking tool backed by Rhino APM runtime / jvm endpoints."""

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
            name="apm_rank_pods",
            description=(
                "Rank pods by runtime or JVM metrics. "
                "scope=runtime: cpuUsage/memUsage/restartCount/unhealthyCount. "
                "scope=jvm: gcCount/gcCost/heapUsage/nonHeapUsed (Java only)."
            ),
            func=lambda **_: None,
            coroutine=_runner,
            args_schema=APMRankPodsInput,
        )

    # ------------------------------------------------------------------
    # Parsing helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_percent(s: Any) -> Optional[float]:
        if s is None:
            return None
        if isinstance(s, (int, float)):
            return float(s)
        txt = str(s).strip()
        if not txt:
            return None
        if txt.endswith("%"):
            txt = txt[:-1].strip()
        try:
            return float(txt)
        except Exception:
            return None

    @staticmethod
    def _safe_int(v: Any) -> Optional[int]:
        if v is None:
            return None
        try:
            return int(v)
        except Exception:
            return None

    @staticmethod
    def _parse_duration_seconds(v: Any) -> Optional[float]:
        if v is None:
            return None
        if isinstance(v, (int, float)):
            return float(v)
        s = str(v).strip().lower()
        if not s or s == "-":
            return None
        m = re.match(r"^\s*([0-9]*\.?[0-9]+)\s*(ms|s)?\s*$", s)
        if not m:
            return None
        val = float(m.group(1))
        unit = m.group(2) or "s"
        if unit == "ms":
            return val / 1000.0
        return val

    @staticmethod
    def _parse_bytes(v: Any) -> Optional[int]:
        if v is None:
            return None
        if isinstance(v, (int, float)):
            return int(v)
        s = str(v).strip().lower()
        if not s or s == "-":
            return None
        m = re.match(r"^\s*([0-9]*\.?[0-9]+)\s*(b|kb|mb|gb)\s*$", s)
        if not m:
            return None
        val = float(m.group(1))
        unit = m.group(2)
        mult = {"b": 1, "kb": 1024, "mb": 1024**2, "gb": 1024**3}[unit]
        return int(val * mult)

    # ------------------------------------------------------------------
    # Compare extractors
    # ------------------------------------------------------------------

    @staticmethod
    def _pick_runtime_compare(item: dict[str, Any]) -> dict[str, Any]:
        return {
            "cpu": item.get("comCpuUsage"),
            "mem": item.get("comMemUsage"),
            "restart": item.get("comRestart"),
            "unhealthy": item.get("comUnhealthy"),
        }

    @staticmethod
    def _pick_jvm_compare(item: dict[str, Any]) -> dict[str, Any]:
        return {
            "gc_count": item.get("comGcCount"),
            "gc_cost": item.get("comGcCost"),
            "heap_usage": item.get("comHeapUsage"),
            "nonheap_used": item.get("comNonHeapUsed"),
        }

    # ------------------------------------------------------------------
    # Row parsers
    # ------------------------------------------------------------------

    def _parse_runtime_pod(self, item: dict[str, Any]) -> dict[str, Any]:
        return {
            "pod_name": item.get("podName"),
            "ip": item.get("ip") or None,
            "phase": item.get("phase") or None,
            "age_seconds": self._safe_int(item.get("age")),
            "age_str": item.get("ageStr") or None,
            "node_name": item.get("nodeName") or None,
            "restart_count": self._safe_int(item.get("restartCount")) or 0,
            "unhealthy_count": self._safe_int(item.get("unhealthyCount")) or 0,
            "cpu_usage_pct": self._parse_percent(item.get("cpuUsage")),
            "mem_usage_pct": self._parse_percent(item.get("memUsage")),
            "compare": self._pick_runtime_compare(item),
        }

    def _parse_runtime_overall(self, item: dict[str, Any]) -> dict[str, Any]:
        return {
            "cpu_usage_pct": self._parse_percent(item.get("cpuUsage")),
            "mem_usage_pct": self._parse_percent(item.get("memUsage")),
            "restart_count": self._safe_int(item.get("restartCount")) or 0,
            "unhealthy_count": self._safe_int(item.get("unhealthyCount")) or 0,
            "compare": self._pick_runtime_compare(item),
        }

    def _parse_jvm_pod(self, item: dict[str, Any]) -> dict[str, Any]:
        return {
            "pod_name": item.get("podName"),
            "ip": item.get("ip") or None,
            "phase": item.get("phase") or None,
            "age_seconds": self._safe_int(item.get("age")),
            "age_str": item.get("ageStr") or None,
            "node_name": item.get("nodeName") or None,
            "gc_count": self._safe_int(item.get("gcCount")),
            "gc_cost_seconds": self._parse_duration_seconds(item.get("gcCost")),
            "heap_usage_bytes": self._parse_bytes(item.get("heapUsage")),
            "nonheap_used_bytes": self._parse_bytes(item.get("nonHeapUsed")),
            "compare": self._pick_jvm_compare(item),
        }

    def _parse_jvm_overall(self, item: dict[str, Any]) -> dict[str, Any]:
        return {
            "gc_count": self._safe_int(item.get("gcCount")),
            "gc_cost_seconds": self._parse_duration_seconds(item.get("gcCost")),
            "heap_usage_bytes": self._parse_bytes(item.get("heapUsage")),
            "nonheap_used_bytes": self._parse_bytes(item.get("nonHeapUsed")),
            "compare": self._pick_jvm_compare(item),
        }

    # ------------------------------------------------------------------
    # Main entry
    # ------------------------------------------------------------------

    async def _run(
        self,
        start_time_ms: int,
        end_time_ms: int,
        app_name: str,
        scope: str = "runtime",
        order_by: Optional[str] = None,
        order: str = "desc",
        top_n: int = 10,
    ) -> str:
        resolved_name = (app_name or "").strip()
        errors: list[dict[str, Any]] = []

        if scope not in ("runtime", "jvm"):
            return json.dumps(
                {"ok": False, "error": f"Invalid scope '{scope}'. Must be 'runtime' or 'jvm'."},
                ensure_ascii=False,
            )

        # Resolve order_by
        allowed = _ORDER_BY_FOR_SCOPE[scope]
        effective_order_by = order_by or _DEFAULT_ORDER_BY[scope]
        if effective_order_by not in allowed:
            errors.append({"where": "input", "error": f"unsupported order_by '{effective_order_by}' for scope={scope}"})
            effective_order_by = _DEFAULT_ORDER_BY[scope]

        if order not in ("asc", "desc"):
            errors.append({"where": "input", "error": f"unsupported order: {order}"})
            order = "desc"

        top_n_int = max(1, min(int(top_n), 50))

        if not resolved_name:
            return json.dumps(
                {
                    "meta": self._build_meta(None, None, start_time_ms, end_time_ms, scope, effective_order_by, order, top_n_int),
                    "overall": None,
                    "pods": [],
                    "errors": [{"where": "input", "error": "Missing app_name. Please specify the service name."}],
                },
                ensure_ascii=False,
            )

        # Resolve app_id
        try:
            resolved_app_id = await self.appcenter_client.resolve_app_id_exact(name=resolved_name)
        except Exception as e:
            return json.dumps(
                {
                    "meta": self._build_meta(None, resolved_name, start_time_ms, end_time_ms, scope, effective_order_by, order, top_n_int),
                    "overall": None,
                    "pods": [],
                    "errors": [{"where": "resolve_app_id", "error": str(e)}],
                },
                ensure_ascii=False,
            )
        if not resolved_app_id:
            return json.dumps(
                {
                    "meta": self._build_meta(None, resolved_name, start_time_ms, end_time_ms, scope, effective_order_by, order, top_n_int),
                    "overall": None,
                    "pods": [],
                    "errors": [{"where": "resolve_app_id", "error": f"AppCenter has no exact match for '{resolved_name}'"}],
                },
                ensure_ascii=False,
            )

        # Build payload
        payload: dict[str, Any] = {
            "appId": resolved_app_id,
            "startTime": start_time_ms,
            "endTime": end_time_ms,
            "orderBy": effective_order_by,
            "order": order,
            "pageNo": 1,
            "pageSize": top_n_int,
        }
        if resolved_name:
            payload["name"] = resolved_name

        endpoint = "/api/apm/query/runtime" if scope == "runtime" else "/api/apm/query/jvm"

        result: dict[str, Any] = {
            "meta": self._build_meta(resolved_app_id, resolved_name, start_time_ms, end_time_ms, scope, effective_order_by, order, top_n_int),
            "overall": None,
            "pods": [],
            "errors": errors,
        }

        try:
            raw = await self.client.post_json(endpoint, payload)
        except Exception as e:
            result["errors"].append({"where": scope, "error": str(e)})
            return json.dumps(result, ensure_ascii=False)

        status = raw.get("status") if isinstance(raw, dict) else None
        if isinstance(status, dict):
            result["meta"]["server_response_time"] = status.get("serverResponseTime")
            code = status.get("code")
            if code not in (0, "0", None):
                result["errors"].append({"where": scope, "error": f"status.code={code}"})

        body = raw.get("body") if isinstance(raw, dict) else None
        if not isinstance(body, dict):
            result["errors"].append({"where": scope, "error": "unexpected response body shape"})
            return json.dumps(result, ensure_ascii=False)

        data = body.get("data")
        result["meta"]["total"] = body.get("total")

        if not isinstance(data, list):
            result["errors"].append({"where": scope, "error": "body.data is not a list"})
            return json.dumps(result, ensure_ascii=False)

        parse_pod = self._parse_runtime_pod if scope == "runtime" else self._parse_jvm_pod
        parse_overall = self._parse_runtime_overall if scope == "runtime" else self._parse_jvm_overall

        for item in data:
            if not isinstance(item, dict):
                continue
            if item.get("podName") == "overall":
                result["overall"] = parse_overall(item)
                continue
            result["pods"].append(parse_pod(item))

        return json.dumps(result, ensure_ascii=False)

    @staticmethod
    def _build_meta(
        app_id: Any,
        service_name: Optional[str],
        start_time_ms: int,
        end_time_ms: int,
        scope: str,
        order_by: str,
        order: str,
        top_n: int,
    ) -> dict[str, Any]:
        return {
            "app_id": app_id,
            "service_name": service_name,
            "start_time_ms": start_time_ms,
            "end_time_ms": end_time_ms,
            "scope": scope,
            "order_by": order_by,
            "order": order,
            "top_n": top_n,
            "total": None,
            "server_response_time": None,
        }
