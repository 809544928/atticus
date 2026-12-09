from __future__ import annotations

import asyncio
import json
import logging
from collections import defaultdict
from typing import Any, Optional

import httpx
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from atticus.infra.config import dynamic_settings
from atticus.tools.apm.appcenter_client import AppCenterClient
from atticus.tools.apm.rhino_client import RhinoAPMClient

logger = logging.getLogger(__name__)

# Maximum number of event groups to return (to prevent context overflow)
_MAX_EVENTS = 50

# Platforms whose events are noisy / not actionable for incident investigation.
# Filtered out automatically when trigger_platforms is not explicitly set.
DEFAULT_EXCLUDE_PLATFORMS: frozenset[str] = frozenset({"kubernetes"})


class APMChangeEventsInput(BaseModel):
    """Input schema for querying Rhino change events."""

    start_time_ms: int = Field(..., description="Start time (epoch ms).")
    end_time_ms: int = Field(..., description="End time (epoch ms).")
    app_name: str = Field(..., description="App name (required). Primary service name to query.")
    app_list: Optional[list[str]] = Field(default=None, description="Additional app names to query (optional).")
    trigger_platforms: Optional[list[str]] = Field(
        default=None,
        description="Only return events from these platforms (e.g. ['CICD', '配置中心']). "
                    "Default: all platforms (with noisy sources auto-filtered).",
    )
    page: int = Field(default=1, ge=1, description="Page number.")
    page_size: int = Field(default=50, ge=1, le=200, description="Page size.")


class RhinoChangeEventsTool:
    """Change event query tool backed by Rhino changeEvent OpenAPI."""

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
            name="apm_query_change_events",
            description="Query change events (deploy/config). Region auto-resolved.",
            func=lambda **_: None,  # sync placeholder
            coroutine=_runner,
            args_schema=APMChangeEventsInput,
        )

    async def _run(
        self,
        start_time_ms: int,
        end_time_ms: int,
        app_name: str,
        app_list: Optional[list[str]] = None,
        trigger_platforms: Optional[list[str]] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> str:
        def _error_response(message: str) -> str:
            return json.dumps({"ok": False, "error": message}, ensure_ascii=False)

        if page < 1:
            return _error_response(f"Invalid page={page}. Must be >= 1.")
        if page_size < 1 or page_size > 200:
            return _error_response(f"Invalid page_size={page_size}. Must be between 1 and 200.")

        # Build app list: start with app_name, add any additional apps from app_list
        resolved_name = (app_name or "").strip()
        if not resolved_name:
            return _error_response("Missing app_name. Please specify the service name to query.")
        
        resolved_list = [resolved_name]
        if app_list:
            for name in app_list:
                if (name or "").strip() and name.strip() not in resolved_list:
                    resolved_list.append(name.strip())

        # Auto-resolve region from AppCenter
        resolved_region: Optional[str] = None
        try:
            resolved_region = await self.appcenter_client.resolve_app_region_exact(
                name=resolved_list[0]
            )
        except Exception as e:
            return _error_response(f"Failed to resolve region from AppCenter: {str(e)}")
        if not resolved_region:
            return _error_response(
                f"Failed to resolve region for app '{resolved_list[0]}'. "
                "Please verify AppCenter app list includes region."
            )

        query_group: dict[str, Any] = {"appList": resolved_list}
        if trigger_platforms:
            query_group["triggerPlatformList"] = trigger_platforms

        payload: dict[str, Any] = {
            "queryGroup": [query_group],
            "beginTime": start_time_ms,
            "endTime": end_time_ms,
            "page": int(page),
            "pageSize": int(page_size),
        }
        headers = {
            "fintopia-rhino-env": "prod",
            "fintopia-rhino-region": resolved_region,
        }

        exclude = None if trigger_platforms else DEFAULT_EXCLUDE_PLATFORMS

        result: dict[str, Any] = {
            "meta": {
                "app_list": resolved_list,
                "region": resolved_region,
                "start_time_ms": start_time_ms,
                "end_time_ms": end_time_ms,
                "page": int(page),
                "page_size": int(page_size),
                "trigger_platforms": trigger_platforms,
                "excluded_platforms": sorted(exclude) if exclude else None,
            },
            "data": None,
            "errors": [],
        }

        try:
            raw = await self.client.post_json(
                "/api/v1/openApi/changeEvent/viewV2", payload, headers=headers
            )
        except Exception as e:
            result["errors"].append({"where": "changeEvent.viewV2", "error": str(e)})
            return json.dumps(result, ensure_ascii=False)

        if not isinstance(raw, dict):
            result["errors"].append({"where": "changeEvent.viewV2", "error": "unexpected response shape"})
            return json.dumps(result, ensure_ascii=False)

        status = raw.get("status")
        if isinstance(status, dict):
            code = status.get("code")
            if code not in (0, "0", None):
                result["errors"].append({"where": "changeEvent.viewV2", "error": f"status.code={code}"})

        body = raw.get("body") if "body" in raw else raw
        processed = self._process_events(body, exclude_platforms=exclude)
        result["data"] = processed["events"]
        result["summary"] = processed["summary"]

        await self._enrich_release_orders(result["data"])

        return json.dumps(result, ensure_ascii=False)

    # Fields to keep from the releaseOrder detail response
    _RELEASE_ORDER_FIELDS: tuple[str, ...] = (
        "id", "project", "module", "env", "repo", "branch", "branch_last", "image",
    )

    async def _enrich_release_orders(self, events: list[dict[str, Any]]) -> None:
        """Replace bare releaseOrder IDs with detail objects fetched from aone-extra."""
        base_url = (
            getattr(dynamic_settings, "apm_aone_extra_base_url", "") or ""
        ).rstrip("/")
        if not base_url:
            return

        id_to_detail: dict[int, dict[str, Any]] = {}
        events_with_orders: list[dict[str, Any]] = []

        for event in events:
            cd = event.get("change_detail")
            if not isinstance(cd, dict):
                continue
            orders = cd.get("releaseOrders")
            if isinstance(orders, list) and orders:
                events_with_orders.append(event)
                for oid in orders:
                    if isinstance(oid, int):
                        id_to_detail[oid] = {}

        if not id_to_detail:
            return

        sem = asyncio.Semaphore(4)

        async def _fetch_one(order_id: int) -> None:
            url = f"{base_url}/api/v1/releaseOrder/getDetail"
            async with sem:
                try:
                    async with httpx.AsyncClient(timeout=15) as client:
                        resp = await client.get(url, params={"id": order_id})
                        resp.raise_for_status()
                        data = resp.json()
                    ro = (data.get("body") or {}).get("releaseOrder") or {}
                    if isinstance(ro, dict) and ro:
                        id_to_detail[order_id] = {
                            k: ro[k] for k in self._RELEASE_ORDER_FIELDS if k in ro
                        }
                    else:
                        id_to_detail[order_id] = {"id": order_id, "error": "empty response"}
                except Exception as e:
                    logger.warning("Failed to fetch releaseOrder %s: %s", order_id, e)
                    id_to_detail[order_id] = {"id": order_id, "error": str(e)}

        await asyncio.gather(*[_fetch_one(oid) for oid in id_to_detail])

        for event in events_with_orders:
            orders = event["change_detail"]["releaseOrders"]
            event["change_detail"]["releaseOrders"] = [
                id_to_detail.get(oid, {"id": oid}) if isinstance(oid, int) else oid
                for oid in orders
            ]

    def _process_events(
        self,
        body: Any,
        exclude_platforms: frozenset[str] | None = None,
    ) -> dict[str, Any]:
        """Process raw change events: extract key fields, dedupe, and limit count."""
        if not isinstance(body, dict):
            return {"events": [], "summary": {"total_raw": 0, "total_after_processing": 0}}

        # Handle nested structure: body.data (which may contain another .data array)
        raw_data = body.get("data")
        if isinstance(raw_data, dict):
            # Structure: { data: { total: N, data: [...] } }
            raw_events = raw_data.get("data") or raw_data.get("content") or []
        elif isinstance(raw_data, list):
            # Structure: { data: [...] }
            raw_events = raw_data
        else:
            # Try other common keys
            raw_events = body.get("content") or body.get("list") or []
            for key in ("records", "items", "events", "changeEvents"):
                if key in body and isinstance(body[key], list):
                    raw_events = body[key]
                    break

        if not isinstance(raw_events, list):
            raw_events = [raw_events] if raw_events else []

        # Count total sub-events for summary
        total_sub_events = 0
        for event in raw_events:
            if isinstance(event, dict) and isinstance(event.get("events"), list):
                total_sub_events += len(event["events"])

        # Process each event group (already grouped by eventId from API)
        processed = []
        for event in raw_events:
            if not isinstance(event, dict):
                continue
            if exclude_platforms and event.get("triggerPlatform") in exclude_platforms:
                continue
            processed.append(self._extract_event_group(event))

        # Limit count
        truncated = len(processed) > _MAX_EVENTS
        final_events = processed[:_MAX_EVENTS]

        # Build summary
        summary = self._build_summary(
            final_events,
            total_raw=len(raw_events),
            total_sub_events=total_sub_events,
            truncated=truncated
        )

        return {"events": final_events, "summary": summary}

    @staticmethod
    def _extract_event_group(event_group: dict[str, Any]) -> dict[str, Any]:
        """
        Extract key info from an event group (already grouped by eventId).
        Compresses the internal 'events' array into a summary.
        """
        result: dict[str, Any] = {}

        # Event ID
        if event_group.get("eventId"):
            result["event_id"] = event_group["eventId"]

        # Type
        if event_group.get("type"):
            result["type"] = event_group["type"]

        # Description (truncate if too long)
        desc = event_group.get("desc") or ""
        if desc:
            result["desc"] = desc[:300] + "..." if len(desc) > 300 else desc

        # Time range
        if event_group.get("beginTime"):
            result["begin_time"] = event_group["beginTime"]
        if event_group.get("endTime"):
            result["end_time"] = event_group["endTime"]

        # App list
        app_list = event_group.get("appList") or []
        if app_list:
            result["apps"] = app_list if len(app_list) <= 3 else app_list[:3] + [f"...+{len(app_list)-3}"]

        # Operator
        if event_group.get("operator"):
            result["operator"] = event_group["operator"]

        # Env level
        if event_group.get("envLevel"):
            result["env"] = event_group["envLevel"]

        # Trigger platform
        if event_group.get("triggerPlatform"):
            result["platform"] = event_group["triggerPlatform"]

        # Link to source platform
        if event_group.get("link"):
            result["link"] = event_group["link"]

        # Process sub-events array - compress to summary
        sub_events = event_group.get("events") or []
        if isinstance(sub_events, list) and sub_events:
            result["trigger_count"] = len(sub_events)

            first_sub = sub_events[0]
            last_sub = sub_events[-1]
            if isinstance(last_sub, dict) and last_sub.get("status"):
                result["status"] = last_sub["status"]
            elif isinstance(first_sub, dict) and first_sub.get("status"):
                result["status"] = first_sub["status"]

            # Derive overall deploy result from all sub-events' stage results
            failed_stages: list[dict[str, str]] = []
            has_any_result = False
            for sub in sub_events:
                if not isinstance(sub, dict):
                    continue
                after = RhinoChangeEventsTool._coerce_json_dict(
                    (sub.get("data") or {}).get("after") if isinstance(sub.get("data"), dict) else None
                )
                stage_result = after.get("result")
                if stage_result:
                    has_any_result = True
                    if stage_result != "SUCCESS":
                        failed_stages.append({
                            "stage": after.get("display_name", "unknown"),
                            "result": stage_result,
                        })
            if has_any_result:
                if result.get("status") == "done":
                    result["deploy_result"] = "FAILURE" if failed_stages else "SUCCESS"
                else:
                    result["deploy_result"] = "IN_PROGRESS"
                if failed_stages:
                    result["failed_stages"] = failed_stages

            if isinstance(first_sub, dict):
                # change_detail: pass through data.before/after and top-level
                # siblings (e.g. deployType, isRollback, releaseOrders) from
                # the first sub-event so the LLM gets full structured context.
                data_raw = first_sub.get("data")
                if isinstance(data_raw, dict):
                    change_detail: dict[str, Any] = {}
                    for key in ("before", "after"):
                        val = data_raw.get(key)
                        parsed = RhinoChangeEventsTool._coerce_json_dict(val)
                        if parsed:
                            change_detail[key] = RhinoChangeEventsTool._truncate_deep(parsed)
                    for key, val in data_raw.items():
                        if key in ("before", "after"):
                            continue
                        change_detail[key] = RhinoChangeEventsTool._truncate_deep(val)
                    if change_detail:
                        result["change_detail"] = change_detail

            # Extract unique error messages and affected resources from sub-events
            messages: set[str] = set()
            pods: set[str] = set()
            clusters: set[str] = set()

            for sub in sub_events[:20]:  # Only scan first 20 to save time
                if not isinstance(sub, dict):
                    continue
                data_raw = sub.get("data")
                data = RhinoChangeEventsTool._coerce_json_dict(data_raw)

                # Scan both before and after for pod/cluster info
                for side in ("after", "before"):
                    side_raw = data.get(side) if data else None
                    if side_raw is None and side == "after" and isinstance(data_raw, str):
                        side_raw = data_raw
                    side_dict = RhinoChangeEventsTool._coerce_json_dict(
                        side_raw, fallback_key="message" if side == "after" else None,
                    )

                    if side == "after":
                        msg = side_dict.get("message") or ""
                        if msg:
                            short_msg = msg[:200] + "..." if len(msg) > 200 else msg
                            messages.add(short_msg)

                    # Pod name — check flat and nested (.pod.podName) locations
                    pod_name = side_dict.get("name") or ""
                    if not pod_name:
                        pod_info = side_dict.get("pod")
                        if isinstance(pod_info, dict):
                            pod_name = pod_info.get("podName") or ""
                    if pod_name:
                        pods.add(pod_name)

                    # Cluster — check flat and nested (.pod.cluster) locations
                    cluster = side_dict.get("cluster") or ""
                    if not cluster:
                        pod_info = side_dict.get("pod")
                        if isinstance(pod_info, dict):
                            cluster = pod_info.get("cluster") or ""
                    if cluster:
                        clusters.add(cluster)

            if messages:
                result["error_messages"] = list(messages)[:3]
            if pods:
                result["affected_pods"] = list(pods)[:5]
            if clusters:
                result["clusters"] = list(clusters)[:3]

        return result

    @staticmethod
    def _truncate_deep(
        obj: Any,
        *,
        max_str_len: int = 300,
        max_list_items: int = 5,
        _depth: int = 4,
    ) -> Any:
        """Recursively truncate nested structures to keep change_detail within reasonable size."""
        if _depth <= 0:
            return "{...}" if isinstance(obj, dict) else "[...]" if isinstance(obj, list) else obj
        if isinstance(obj, str):
            return obj[:max_str_len] + "..." if len(obj) > max_str_len else obj
        if isinstance(obj, dict):
            return {
                k: RhinoChangeEventsTool._truncate_deep(
                    v, max_str_len=max_str_len, max_list_items=max_list_items, _depth=_depth - 1,
                )
                for k, v in obj.items()
            }
        if isinstance(obj, list):
            items = [
                RhinoChangeEventsTool._truncate_deep(
                    v, max_str_len=max_str_len, max_list_items=max_list_items, _depth=_depth - 1,
                )
                for v in obj[:max_list_items]
            ]
            if len(obj) > max_list_items:
                items.append(f"...+{len(obj) - max_list_items} more")
            return items
        return obj

    @staticmethod
    def _coerce_json_dict(value: Any, *, fallback_key: str | None = None) -> dict[str, Any]:
        """Best-effort parse for dict or JSON-encoded dict."""
        if isinstance(value, dict):
            return value
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except json.JSONDecodeError:
                return {fallback_key: value} if fallback_key else {}
            if isinstance(parsed, dict):
                return parsed
            return {fallback_key: value} if fallback_key else {}
        return {}

    @staticmethod
    def _build_summary(
        events: list[dict[str, Any]],
        total_raw: int,
        total_sub_events: int,
        truncated: bool
    ) -> dict[str, Any]:
        """Build a summary of the change events."""
        summary: dict[str, Any] = {
            "event_groups": total_raw,
            "total_triggers": total_sub_events,
            "returned_groups": len(events),
            "truncated": truncated,
        }

        if not events:
            return summary

        # Count by type
        type_counts: dict[str, int] = defaultdict(int)
        for event in events:
            event_type = event.get("type", "unknown")
            type_counts[event_type] += event.get("trigger_count", 1)

        summary["triggers_by_type"] = dict(type_counts)

        # Count by platform
        platform_counts: dict[str, int] = defaultdict(int)
        for event in events:
            platform = event.get("platform", "unknown")
            platform_counts[platform] += 1

        if len(platform_counts) > 1 or "unknown" not in platform_counts:
            summary["by_platform"] = dict(platform_counts)

        return summary
