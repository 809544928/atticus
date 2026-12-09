"""Istio sidecar access log tool for service mesh observability.

Provides structured analysis of Envoy/Istio access logs with field-aware queries:
- error_overview: HTTP error code distribution and top failing paths
- latency_analysis: Latency percentile breakdown by path/downstream
- traffic_query: Filtered access log retrieval with structured output

Unlike application log tools (log_stats/log_search), this tool understands Istio's
structured access log schema and can perform precise SQL aggregations on fields like
response_code, duration, downstream_cluster, path, etc.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any, Literal, Optional

from pydantic import BaseModel, Field

from atticus.infra.config import dynamic_settings
from atticus.tools.apm.appcenter_client import AppCenterClient
from atticus.tools.logs.sls_client import SLSClient

if TYPE_CHECKING:
    from atticus.tools.base import ToolDef

logger = logging.getLogger(__name__)

_MAX_OUTPUT_BYTES = 48_000


def _truncate_output(text: str, max_bytes: int = _MAX_OUTPUT_BYTES) -> str:
    if len(text.encode("utf-8", errors="ignore")) <= max_bytes:
        return text
    truncated = text.encode("utf-8", errors="ignore")[:max_bytes].decode("utf-8", errors="ignore")
    return truncated + "\n... [output truncated]"


def _safe_int(val: Any, default: int = 0) -> int:
    """Parse an int from SLS row values, handling 'null' / None / empty strings."""
    if val is None or val == "null" or val == "":
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _safe_float(val: Any, default: float = 0.0) -> float:
    """Parse a float from SLS row values, handling 'null' / None / empty strings."""
    if val is None or val == "null" or val == "":
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _resolve_istio_logstore() -> str:
    """Resolve the Istio logstore name from config, falling back to a sensible default."""
    return getattr(dynamic_settings, "istio_logstore", None) or "istio"


# =============================================================================
# Input Schema
# =============================================================================


class IstioAccessLogInput(BaseModel):
    """Input schema for istio_access_log tool."""

    start_time_ms: int = Field(..., description="Start time (epoch ms).")
    end_time_ms: int = Field(..., description="End time (epoch ms).")
    analysis_type: Literal["error_overview", "latency_analysis", "traffic_query"] = Field(
        ...,
        description=(
            "Analysis type:\n"
            "- error_overview: HTTP error code distribution + top failing paths\n"
            "- latency_analysis: Latency distribution by path/downstream\n"
            "- traffic_query: Filtered raw access log retrieval"
        ),
    )
    app_name: str = Field(
        ...,
        description=(
            "Target service name to query Istio access logs for "
            "(maps to the _app_ field in Istio logs, e.g., 'java-yqg-risk-internal-api-offline')."
        ),
    )
    region: Optional[str] = Field(
        default=None,
        description=(
            "SLS region override (e.g., 'cn', 'id', 'sea'). "
            "If omitted, auto-resolved from app_name via AppCenter (same region as the target service). "
            "Only pass explicitly when you know the region differs or AppCenter lookup might fail."
        ),
    )
    response_code: Optional[str] = Field(
        default=None,
        description=(
            "Filter by exact HTTP response code, e.g. '503', '502', '500', '404'. "
            "For error_overview you usually don't need this — it already breaks down "
            "all error codes; use it in traffic_query to filter logs for one specific code."
        ),
    )
    path: Optional[str] = Field(
        default=None,
        description="Filter by request path (exact or keyword, e.g., '/api/loan/apply').",
    )
    downstream_cluster: Optional[str] = Field(
        default=None,
        description=(
            "Filter by caller service (downstream_cluster field). "
            "Format: 'service-name.namespace' (e.g., 'java-loan-risk-stat-scheduler.cashloan')."
        ),
    )
    top_n: int = Field(default=20, description="Top N results for aggregation queries.")
    limit: int = Field(default=50, description="Max logs for traffic_query mode.")


# =============================================================================
# Tool Implementation
# =============================================================================


class IstioAccessLogTool:
    """Istio sidecar access log analysis tool."""

    def __init__(
        self,
        *,
        client: Optional[SLSClient] = None,
        appcenter_client: Optional[AppCenterClient] = None,
    ):
        self.client = client or SLSClient()
        self.appcenter_client = appcenter_client or AppCenterClient()

    async def _resolve_region(self, app_name: str, region_override: Optional[str]) -> Optional[str]:
        """Resolve region: explicit override > AppCenter lookup on app_name."""
        if region_override:
            return region_override
        try:
            return await self.appcenter_client.resolve_app_region_exact(name=app_name)
        except Exception as exc:
            logger.warning("Failed to resolve region for '%s' via AppCenter: %s", app_name, exc)
            return None

    async def _resolve_istio_app_name(self, app_name: str) -> str:
        """Resolve the _app_ value used in Istio logs (= k8s deployment_name).

        Istio logs record ``_app_`` = deployment_name which may differ from
        the AppCenter app_name due to historical naming conventions.
        Falls back to app_name if lookup fails.
        """
        try:
            deployment_name = await self.appcenter_client.resolve_deployment_name(app_name=app_name)
            if deployment_name:
                logger.debug("Resolved deployment_name for '%s': '%s'", app_name, deployment_name)
                return deployment_name
        except Exception as exc:
            logger.warning("Failed to resolve deployment_name for '%s': %s", app_name, exc)
        return app_name

    async def _run(
        self,
        start_time_ms: int,
        end_time_ms: int,
        analysis_type: str,
        app_name: str,
        region: Optional[str] = None,
        response_code: Optional[str] = None,
        path: Optional[str] = None,
        downstream_cluster: Optional[str] = None,
        top_n: int = 20,
        limit: int = 50,
    ) -> str:
        def _error(msg: str) -> str:
            return json.dumps({"ok": False, "error": msg}, ensure_ascii=False)

        resolved_region = await self._resolve_region(app_name, region)
        if not resolved_region:
            return _error(
                f"Cannot resolve region for app '{app_name}'. "
                "Pass the region explicitly, e.g., region='cn'."
            )

        istio_app_name = await self._resolve_istio_app_name(app_name)

        logstore = _resolve_istio_logstore()

        configured, err_msg = self.client.check_configured(resolved_region)
        if not configured:
            return _error(err_msg)

        base_filter = self._build_base_filter(
            istio_app_name, response_code, path, downstream_cluster
        )

        if analysis_type == "error_overview":
            return await self._error_overview(
                base_filter,
                start_time_ms,
                end_time_ms,
                top_n,
                resolved_region,
                logstore,
            )
        elif analysis_type == "latency_analysis":
            return await self._latency_analysis(
                base_filter,
                start_time_ms,
                end_time_ms,
                top_n,
                resolved_region,
                logstore,
            )
        elif analysis_type == "traffic_query":
            return await self._traffic_query(
                base_filter,
                start_time_ms,
                end_time_ms,
                limit,
                resolved_region,
                logstore,
            )
        else:
            return _error(f"Unknown analysis_type: {analysis_type}")

    @staticmethod
    def _build_base_filter(
        app_name: str,
        response_code: Optional[str],
        path: Optional[str],
        downstream_cluster: Optional[str],
    ) -> str:
        parts: list[str] = [f'_app_: "{app_name}"']
        if response_code:
            parts.append(f"response_code = {response_code}")
        if path:
            parts.append(f'path: "{path}"')
        if downstream_cluster:
            parts.append(f'downstream_cluster: "{downstream_cluster}"')
        return " AND ".join(parts)

    async def _error_overview(
        self,
        base_filter: str,
        start_time_ms: int,
        end_time_ms: int,
        top_n: int,
        region: str,
        logstore: str,
    ) -> str:
        """HTTP error code distribution + top failing paths.

        Only counts non-2xx responses. Returns:
        - error_by_code: count per response_code
        - error_by_path: top paths with highest error count
        - error_by_downstream: top callers triggering errors
        """
        error_filter = base_filter + " AND (response_code < 200 OR response_code >= 300)"

        sql_by_code = (
            f"{error_filter} | SELECT response_code, count(*) as count "
            f"GROUP BY response_code ORDER BY count DESC LIMIT {top_n}"
        )
        sql_by_path = (
            f"{error_filter} | SELECT path, response_code, count(*) as count "
            f"GROUP BY path, response_code ORDER BY count DESC LIMIT {top_n}"
        )
        sql_by_downstream = (
            f"{error_filter} | SELECT downstream_cluster, count(*) as count "
            f"GROUP BY downstream_cluster ORDER BY count DESC LIMIT {top_n}"
        )
        sql_total = (
            f"{base_filter} | SELECT count(*) as total, "
            f"sum(CASE WHEN response_code >= 400 THEN 1 ELSE 0 END) as error_count"
        )

        result_code = await self.client.execute_sql(
            sql_by_code,
            start_time_ms,
            end_time_ms,
            region=region,
            logstore=logstore,
        )
        result_path = await self.client.execute_sql(
            sql_by_path,
            start_time_ms,
            end_time_ms,
            region=region,
            logstore=logstore,
        )
        result_downstream = await self.client.execute_sql(
            sql_by_downstream,
            start_time_ms,
            end_time_ms,
            region=region,
            logstore=logstore,
        )
        result_total = await self.client.execute_sql(
            sql_total,
            start_time_ms,
            end_time_ms,
            region=region,
            logstore=logstore,
        )

        total_info = {}
        if result_total.get("ok") and result_total.get("rows"):
            row = result_total["rows"][0]
            total = _safe_int(row.get("total"))
            error_count = _safe_int(row.get("error_count"))
            total_info = {
                "total_requests": total,
                "error_requests": error_count,
                "error_rate": f"{error_count / total * 100:.2f}%" if total > 0 else "0%",
            }

        response: dict[str, Any] = {
            "ok": True,
            "analysis_type": "error_overview",
            "app_name": self._extract_app_name(base_filter),
            "region": region,
            **total_info,
        }

        if result_code.get("ok"):
            response["error_by_code"] = [
                {"response_code": r.get("response_code"), "count": _safe_int(r.get("count"))}
                for r in result_code.get("rows", [])
            ]

        if result_path.get("ok"):
            response["error_by_path"] = [
                {
                    "path": r.get("path"),
                    "response_code": r.get("response_code"),
                    "count": _safe_int(r.get("count")),
                }
                for r in result_path.get("rows", [])
            ]

        if result_downstream.get("ok"):
            response["error_by_downstream"] = [
                {
                    "downstream_cluster": r.get("downstream_cluster"),
                    "count": _safe_int(r.get("count")),
                }
                for r in result_downstream.get("rows", [])
            ]

        return _truncate_output(json.dumps(response, ensure_ascii=False))

    async def _latency_analysis(
        self,
        base_filter: str,
        start_time_ms: int,
        end_time_ms: int,
        top_n: int,
        region: str,
        logstore: str,
    ) -> str:
        """Latency percentile breakdown by path and downstream caller."""
        latency_filter = f"{base_filter} AND NOT path: null"

        sql_by_path = (
            f"{latency_filter} | SELECT path, count(*) as count, "
            f"avg(duration) as avg_ms, "
            f"approx_percentile(duration, 0.50) as p50_ms, "
            f"approx_percentile(duration, 0.90) as p90_ms, "
            f"approx_percentile(duration, 0.99) as p99_ms, "
            f"max(duration) as max_ms "
            f"GROUP BY path ORDER BY count DESC LIMIT {top_n}"
        )
        sql_by_downstream = (
            f"{latency_filter} | SELECT downstream_cluster, count(*) as count, "
            f"avg(duration) as avg_ms, "
            f"approx_percentile(duration, 0.50) as p50_ms, "
            f"approx_percentile(duration, 0.90) as p90_ms, "
            f"approx_percentile(duration, 0.99) as p99_ms, "
            f"max(duration) as max_ms "
            f"GROUP BY downstream_cluster ORDER BY count DESC LIMIT {top_n}"
        )

        result_path = await self.client.execute_sql(
            sql_by_path,
            start_time_ms,
            end_time_ms,
            region=region,
            logstore=logstore,
        )
        result_downstream = await self.client.execute_sql(
            sql_by_downstream,
            start_time_ms,
            end_time_ms,
            region=region,
            logstore=logstore,
        )

        response: dict[str, Any] = {
            "ok": True,
            "analysis_type": "latency_analysis",
            "app_name": self._extract_app_name(base_filter),
            "region": region,
            "filter_note": "已排除 path=null 的非 HTTP 连接样本，避免 passthrough/长连接拉高 P99",
        }

        def _format_latency_rows(rows: list[dict]) -> list[dict]:
            formatted = []
            for r in rows:
                entry: dict[str, Any] = {}
                for k, v in r.items():
                    if k == "count":
                        entry[k] = _safe_int(v)
                    elif k.endswith("_ms"):
                        entry[k] = round(_safe_float(v), 1)
                    else:
                        entry[k] = v
                formatted.append(entry)
            return formatted

        if result_path.get("ok"):
            response["latency_by_path"] = _format_latency_rows(result_path.get("rows", []))

        if result_downstream.get("ok"):
            response["latency_by_downstream"] = _format_latency_rows(
                result_downstream.get("rows", [])
            )

        return _truncate_output(json.dumps(response, ensure_ascii=False))

    async def _traffic_query(
        self,
        base_filter: str,
        start_time_ms: int,
        end_time_ms: int,
        limit: int,
        region: str,
        logstore: str,
    ) -> str:
        """Retrieve filtered Istio access log entries with key fields."""
        result = await self.client.query_logs(
            query=base_filter,
            from_time_ms=start_time_ms,
            to_time_ms=end_time_ms,
            limit=min(limit, 50),
            reverse=True,
            region=region,
            logstore=logstore,
        )

        if not result.get("ok"):
            return json.dumps(result, ensure_ascii=False)

        _KEEP_FIELDS = {
            "_app_",
            "_pod_name_",
            "_namespace_",
            "cluster_name",
            "downstream_cluster",
            "upstream_cluster",
            "method",
            "path",
            "response_code",
            "duration",
            "trace_id",
            "fintopia_error_code",
            "server_error",
            "fintopia_request_path",
            "fintopia_deploy_stage",
            "start_time",
            "time",
            "__time__",
        }

        logs = []
        for raw_log in result.get("logs", []):
            entry = {k: v for k, v in raw_log.items() if k in _KEEP_FIELDS}
            logs.append(entry)

        output = json.dumps(
            {
                "ok": True,
                "analysis_type": "traffic_query",
                "app_name": self._extract_app_name(base_filter),
                "region": region,
                "logs": logs,
                "count": len(logs),
            },
            ensure_ascii=False,
        )
        return _truncate_output(output)

    @staticmethod
    def _extract_app_name(base_filter: str) -> str:
        """Extract app_name from the base filter for response metadata."""
        import re

        m = re.search(r'_app_:\s*"([^"]+)"', base_filter)
        return m.group(1) if m else ""


# =============================================================================
# Tool registration
# =============================================================================


def get_istio_tool_defs() -> list["ToolDef"]:
    """Get framework-agnostic tool definition for the Istio access log tool."""
    from atticus.tools.base import ToolDef

    tool = IstioAccessLogTool()

    return [
        ToolDef(
            name="istio_access_log",
            description=(
                "Query and analyze Istio sidecar (Envoy) access logs. "
                "Use this tool when investigating service mesh layer issues: "
                "5xx gateway errors (502/503/504), upstream connect failures, "
                "connection resets, circuit breaking, or request routing problems.\n\n"
                "Analysis types:\n"
                "- error_overview: HTTP error code distribution + top failing paths + top error-triggering callers\n"
                "- latency_analysis: Latency percentiles (p50/p90/p99) by path and by downstream caller\n"
                "- traffic_query: Raw access log entries with structured fields "
                "(response_code, duration, downstream_cluster, path, trace_id, etc.)\n\n"
                "Region is auto-resolved from app_name via AppCenter (same region as the target service). "
                "Only pass region explicitly if AppCenter lookup is unreliable for your case."
            ),
            parameters=IstioAccessLogInput,
            handler=tool._run,
        ),
    ]
