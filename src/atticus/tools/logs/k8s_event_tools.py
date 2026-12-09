"""K8s Event query tool for Kubernetes cluster event analysis.

Queries the ``k8s-event`` SLS logstore to retrieve Kubernetes events
(Warning/Normal) for pods belonging to a given application. Primary use
case is alert-driven investigation: the agent already knows the app name
(and optionally the exact pod name) and wants to see recent K8s events
such as OOMKilled, CrashLoopBackOff, Unhealthy probes, FailedScheduling,
image pull failures, etc.

Design mirrors ``istio_tools.py``:
- Shared ``SLSClient`` for SLS access (region resolved via AppCenter)
- Fixed logstore name from ``dynamic_settings.k8s_event_logstore``
- Single query mode (no analysis_type) — returns raw events, agent summarises
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Optional

from pydantic import BaseModel, Field

from atticus.infra.config import dynamic_settings
from atticus.tools.apm.appcenter_client import AppCenterClient
from atticus.tools.logs.sls_client import SLSClient

if TYPE_CHECKING:
    from atticus.tools.base import ToolDef

logger = logging.getLogger(__name__)

_MAX_OUTPUT_BYTES = 48_000
_DEFAULT_LOGSTORE = "k8s-event"


def _truncate_output(text: str, max_bytes: int = _MAX_OUTPUT_BYTES) -> str:
    if len(text.encode("utf-8", errors="ignore")) <= max_bytes:
        return text
    truncated = text.encode("utf-8", errors="ignore")[:max_bytes].decode("utf-8", errors="ignore")
    return truncated + "\n... [output truncated]"


def _resolve_k8s_event_logstore() -> str:
    return getattr(dynamic_settings, "k8s_event_logstore", None) or _DEFAULT_LOGSTORE


# =============================================================================
# Input Schema
# =============================================================================

_KEEP_FIELDS = {
    "pod_name",
    "pod_id",
    "reason",
    "message",
    "level",
    "type",
    "hostname",
    "cluster_id",
    "source",
    "count",
    "firstTimestamp",
    "lastTimestamp",
    "time",
    "__time__",
}


class K8sEventInput(BaseModel):
    """Input schema for k8s_event_query tool."""

    start_time_ms: int = Field(..., description="Start time (epoch ms).")
    end_time_ms: int = Field(..., description="End time (epoch ms).")
    app_name: str = Field(
        ...,
        description=(
            "Application name. Used to resolve the SLS region via AppCenter "
            "and to derive the K8s deployment name for pod_name prefix matching "
            "(e.g., 'java-yqg-risk-internal-api-offline')."
        ),
    )
    pod_name: Optional[str] = Field(
        default=None,
        description=(
            "Exact or prefix pod name to filter events. "
            "If provided, used directly (e.g., 'cn-risk-model-serve-offline-3-dfb44844f-mxb82'). "
            "If omitted, derived from app_name via AppCenter deployment name lookup."
        ),
    )
    region: Optional[str] = Field(
        default=None,
        description=(
            "SLS region override (e.g., 'cn', 'id', 'sea'). "
            "If omitted, auto-resolved from app_name via AppCenter."
        ),
    )
    level: Optional[str] = Field(
        default=None,
        description=(
            "Event level filter: 'Warning' or 'Normal'. "
            "Defaults to 'Warning' when omitted (most useful for alert analysis)."
        ),
    )
    reason: Optional[str] = Field(
        default=None,
        description=(
            "Filter by event reason, e.g., 'Unhealthy', 'OOMKilled', "
            "'CrashLoopBackOff', 'FailedScheduling', 'BackOff', 'FailedMount'."
        ),
    )
    keyword: Optional[str] = Field(
        default=None,
        description="Keyword to search in event message field.",
    )
    limit: int = Field(default=50, description="Max number of events to return (capped at 100).")


# =============================================================================
# Tool Implementation
# =============================================================================


class K8sEventTool:
    """K8s event query tool backed by SLS."""

    def __init__(
        self,
        *,
        client: Optional[SLSClient] = None,
        appcenter_client: Optional[AppCenterClient] = None,
    ):
        self.client = client or SLSClient()
        self.appcenter_client = appcenter_client or AppCenterClient()

    async def _resolve_region(self, app_name: str, region_override: Optional[str]) -> Optional[str]:
        if region_override:
            return region_override
        try:
            return await self.appcenter_client.resolve_app_region_exact(name=app_name)
        except Exception as exc:
            logger.warning("Failed to resolve region for '%s' via AppCenter: %s", app_name, exc)
            return None

    async def _resolve_pod_name_filter(self, app_name: str, pod_name: Optional[str]) -> str:
        """Build the pod_name SLS filter clause.

        If *pod_name* is given, use it directly.  Otherwise resolve the K8s
        deployment name from AppCenter and use it as a wildcard prefix so that
        all pods of the deployment are matched.

        ``pod_name`` is a top-level indexed field in the k8s-event logstore,
        so field:value syntax is safe here.
        """
        if pod_name:
            return f'pod_name: "{pod_name}"'
        try:
            deployment = await self.appcenter_client.resolve_deployment_name(app_name=app_name)
            if deployment:
                return f"pod_name: {deployment}*"
        except Exception as exc:
            logger.warning("Failed to resolve deployment_name for '%s': %s", app_name, exc)
        return f"pod_name: {app_name}*"

    async def _run(
        self,
        start_time_ms: int,
        end_time_ms: int,
        app_name: str,
        pod_name: Optional[str] = None,
        region: Optional[str] = None,
        level: Optional[str] = None,
        reason: Optional[str] = None,
        keyword: Optional[str] = None,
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

        logstore = _resolve_k8s_event_logstore()

        configured, err_msg = self.client.check_configured(resolved_region)
        if not configured:
            return _error(err_msg)

        query = await self._build_query(app_name, pod_name, level, reason, keyword)

        result = await self.client.query_logs(
            query=query,
            from_time_ms=start_time_ms,
            to_time_ms=end_time_ms,
            limit=min(limit, 100),
            reverse=True,
            region=resolved_region,
            logstore=logstore,
        )

        if not result.get("ok"):
            return json.dumps(result, ensure_ascii=False)

        events = []
        for raw in result.get("logs", []):
            entry = {k: v for k, v in raw.items() if k in _KEEP_FIELDS}
            events.append(entry)

        output = json.dumps(
            {
                "ok": True,
                "app_name": app_name,
                "region": resolved_region,
                "query": query,
                "events": events,
                "count": len(events),
            },
            ensure_ascii=False,
        )
        return _truncate_output(output)

    async def _build_query(
        self,
        app_name: str,
        pod_name: Optional[str],
        level: Optional[str],
        reason: Optional[str],
        keyword: Optional[str],
    ) -> str:
        """Build SLS query for the k8s-event logstore.

        Top-level indexed fields (``pod_name``, ``level``) use field:value
        syntax for precise filtering.  Fields that live inside the nested
        ``eventId`` JSON (``reason``, ``message``) are NOT top-level indexes,
        so they fall back to quoted fulltext search.
        """
        parts: list[str] = []

        parts.append(await self._resolve_pod_name_filter(app_name, pod_name))

        effective_level = level or "Warning"
        parts.append(f'level: "{effective_level}"')

        if reason:
            parts.append(f'"{reason}"')
        if keyword:
            parts.append(f'"{keyword}"')

        return " AND ".join(parts)


# =============================================================================
# Tool registration
# =============================================================================


def get_k8s_event_tool_defs() -> list["ToolDef"]:
    """Get framework-agnostic tool definition for the K8s event query tool."""
    from atticus.tools.base import ToolDef

    tool = K8sEventTool()

    return [
        ToolDef(
            name="k8s_event_query",
            description=(
                "Query Kubernetes cluster events from SLS. "
                "Use this tool when investigating pod-level issues during alert analysis: "
                "OOMKilled, CrashLoopBackOff, probe failures (Unhealthy), FailedScheduling, "
                "image pull errors, volume mount failures, node pressure evictions, etc.\n\n"
                "Returns recent K8s Warning events for pods matching the given app. "
                "By default only Warning events are returned; pass level='Normal' to include "
                "normal events like Pulled, Started, Created.\n\n"
                "The pod_name filter is derived from app_name automatically (via deployment name). "
                "Pass pod_name explicitly only when you need to target a specific pod instance."
            ),
            parameters=K8sEventInput,
            handler=tool._run,
        ),
    ]
