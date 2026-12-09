"""Service Topology tool implementations.

Each tool: pydantic ``Input`` schema + ``Tool._run`` that validates params,
calls :class:`TopologyAPIClient.get`, normalizes the response for AI
consumption, and returns ``{"ok": bool, "data"|"error": ...}`` as a JSON
string. Normalization goals:

* drop graph-database internal IDs in favor of business IDs
* unify timeseries point shape to ``{"ts": <epoch_ms>, "value": <number>}``
* lift duplicate ``units`` blocks from per-item lists to the response root
* drop high-noise / low-signal metadata (deploymentName, UI links per row);
  Service nodes keep ``repo`` so callers can map a service to its source repo
"""

from __future__ import annotations

import json
from typing import Any, Callable, Literal, Optional

from pydantic import BaseModel, Field

from atticus.tools.topology.client import TopologyAPIClient, TopologyAPIError

# ---------------------------------------------------------------------------
# Shared types
# ---------------------------------------------------------------------------


ComponentKind = Literal["mysql", "redis", "mongodb", "kafka"]
ComponentRole = Literal["producer", "consumer"]
DomainStatistic = Literal["QPS", "AVG", "P50", "P90", "P95", "P99"]
DomainKind = Literal["waf", "ddos"]
Region = Literal["cn", "indo", "phi", "mex", "eu", "sea"]
Env = Literal["test", "feat", "prod"]
Direction = Literal["upstream", "downstream"]
Percentile = Literal[50, 90, 95, 99]
SubgraphScope = Literal["services_only", "default", "include_domain", "all"]


# ---------------------------------------------------------------------------
# Result helpers
# ---------------------------------------------------------------------------


def _err(msg: str) -> str:
    return json.dumps({"ok": False, "error": msg}, ensure_ascii=False)


def _ok(data: Any) -> str:
    return json.dumps({"ok": True, "data": data}, ensure_ascii=False)


def _validate_time_range(start: int, end: int) -> Optional[str]:
    if start <= 0 or end <= 0:
        return "start_time_ms/end_time_ms must be positive epoch ms."
    if end <= start:
        return "end_time_ms must be greater than start_time_ms."
    return None


def _validate_kafka_role(component_kind: str, role: Optional[str]) -> Optional[str]:
    if component_kind == "kafka" and not (role or "").strip():
        return "componentKind=kafka requires role ('producer' or 'consumer')."
    return None


async def _safe_call(
    client: TopologyAPIClient,
    path: str,
    params: dict[str, Any],
    normalize: Optional[Callable[[Any], Any]] = None,
) -> str:
    """Call the API and apply optional normalization, wrapping all errors."""
    try:
        body = await client.get(path, params=params)
    except TopologyAPIError as e:
        return _err(str(e))
    except Exception as e:
        return _err(f"{path} request failed: {e}")
    if normalize is not None:
        try:
            body = normalize(body)
        except Exception as e:
            return _err(f"{path} response normalization failed: {e}")
    return _ok(body)


# ---------------------------------------------------------------------------
# Normalization helpers
# ---------------------------------------------------------------------------


def _to_float(v: Any) -> Optional[float]:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _seconds_to_ms(ts: Any) -> Optional[int]:
    try:
        return int(ts) * 1000
    except (TypeError, ValueError):
        return None


def _normalize_pair_series(pairs: Any) -> list[dict[str, Any]]:
    """``[[ts_seconds, "val_str"], ...]`` -> ``[{"ts": <ms>, "value": <num>}]``."""
    out: list[dict[str, Any]] = []
    for p in pairs or []:
        if not isinstance(p, (list, tuple)) or len(p) < 2:
            continue
        ts = _seconds_to_ms(p[0])
        if ts is None:
            continue
        out.append({"ts": ts, "value": _to_float(p[1])})
    return out


def _normalize_promql_matrix(matrix: Any) -> dict[str, Any]:
    """``{result:[{metric, values:[{time,value,...}]}]}`` -> ``{series:[...]}``."""
    series_out: list[dict[str, Any]] = []
    if isinstance(matrix, dict):
        for s in matrix.get("result") or []:
            if not isinstance(s, dict):
                continue
            meta = s.get("metric") or {}
            points: list[dict[str, Any]] = []
            for p in s.get("values") or []:
                if not isinstance(p, dict):
                    continue
                ts = _seconds_to_ms(p.get("time"))
                if ts is None:
                    continue
                points.append({"ts": ts, "value": _to_float(p.get("value"))})
            unit = (meta.get("unit") or "").strip() or None
            series_out.append(
                {
                    "name": meta.get("name"),
                    "unit": unit,
                    "points": points,
                }
            )
    return {
        "series": series_out,
        "tsUnit": "epoch_ms",
    }


def _lift_units(
    items: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], Optional[dict[str, Any]]]:
    """If every item carries the same ``units`` dict, lift it out and strip per-item."""
    if not items:
        return items, None
    first = items[0]
    units = first.get("units") if isinstance(first, dict) else None
    if not units:
        return items, None
    if not all(isinstance(i, dict) and i.get("units") == units for i in items):
        return items, None
    stripped = [{k: v for k, v in i.items() if k != "units"} for i in items]
    return stripped, units


def _strip_nones(value: Any) -> Any:
    """Recursively drop dict keys with ``None`` value (lists preserved)."""
    if isinstance(value, dict):
        return {k: _strip_nones(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_strip_nones(v) for v in value]
    return value


# ---------------------------------------------------------------------------
# 1) topology_subgraph
# ---------------------------------------------------------------------------


_SCOPE_ALLOWED: dict[str, set[str]] = {
    "services_only": {"Service"},
    "default": {"Service", "Component"},
    "include_domain": {"Service", "Component", "Domain"},
    "all": {"Service", "Component", "Domain", "External"},
}

_NODE_KEEP_PROPS = ("region", "namespace", "kind", "subtype", "repo")


def _flatten_subgraph(
    body: Any, scope: str, max_nodes: Optional[int]
) -> dict[str, Any]:
    if not isinstance(body, dict):
        return {"nodes": [], "edges": []}

    raw_nodes = body.get("nodes") or []
    raw_edges = body.get("edges") or []
    allowed = _SCOPE_ALLOWED.get(scope, _SCOPE_ALLOWED["default"])

    nodes: list[dict[str, Any]] = []
    id_map: dict[str, str] = {}
    for n in raw_nodes:
        if not isinstance(n, dict):
            continue
        labels = n.get("labels") or []
        node_type = labels[0] if labels else "Unknown"
        if node_type not in allowed:
            continue
        props = n.get("properties") or {}
        biz_id = props.get("id") or n.get("id")
        flat: dict[str, Any] = {"id": biz_id, "type": node_type}
        for k in _NODE_KEEP_PROPS:
            v = props.get(k)
            if v is not None:
                flat[k] = v
        nodes.append(flat)
        id_map[n.get("id")] = biz_id

    truncated = False
    if max_nodes is not None and max_nodes > 0 and len(nodes) > max_nodes:
        nodes = nodes[:max_nodes]
        truncated = True
        kept = {n["id"] for n in nodes}
        id_map = {gid: bid for gid, bid in id_map.items() if bid in kept}

    edges: list[dict[str, Any]] = []
    for e in raw_edges:
        if not isinstance(e, dict):
            continue
        src = id_map.get(e.get("startId"))
        dst = id_map.get(e.get("endId"))
        if not src or not dst:
            continue
        props = e.get("properties") or {}
        edges.append(
            {
                "src": src,
                "dst": dst,
                "label": e.get("label"),
                "protocol": props.get("protocol"),
            }
        )

    out: dict[str, Any] = {"nodes": nodes, "edges": edges}
    if truncated:
        out["truncated"] = True
        out["note"] = (
            f"Result truncated to first {max_nodes} nodes. "
            "Increase maxNodes or narrow scope to see more."
        )
    return out


class TopologySubgraphInput(BaseModel):
    serviceId: str = Field(..., description="Target service name.")
    scope: SubgraphScope = Field(
        default="default",
        description=(
            "What node types to include. default=Service+Component; "
            "services_only=just services; include_domain=+Domain; all=+External."
        ),
    )
    maxNodes: int = Field(
        default=50,
        description="Cap on returned nodes (default 50). Set 0 to disable.",
    )


class TopologySubgraphTool:
    def __init__(self, *, client: Optional[TopologyAPIClient] = None):
        self.client = client or TopologyAPIClient()

    async def _run(
        self,
        serviceId: str,
        scope: str = "default",
        maxNodes: int = 50,
    ) -> str:
        sid = (serviceId or "").strip()
        if not sid:
            return _err("Missing serviceId.")
        if scope not in _SCOPE_ALLOWED:
            return _err(
                "scope must be one of: services_only, default, include_domain, all."
            )
        if maxNodes < 0:
            return _err("maxNodes must be >= 0 (use 0 to disable cap).")

        max_nodes = None if maxNodes == 0 else int(maxNodes)
        return await _safe_call(
            self.client,
            "/topology/subgraph",
            {"serviceId": sid},
            normalize=lambda b: _flatten_subgraph(b, scope, max_nodes),
        )


# ---------------------------------------------------------------------------
# 2) topology_trace
# ---------------------------------------------------------------------------


class TopologyTraceInput(BaseModel):
    traceId: str = Field(..., description="Trace ID.")
    region: Region = Field(..., description="Business region.")
    env: Env = Field(..., description="Environment.")
    start_time_ms: int = Field(..., description="Start time (epoch ms).")
    end_time_ms: int = Field(..., description="End time (epoch ms).")
    detail: bool = Field(
        default=False,
        description="If true, return raw Jaeger spans / Istio logs.",
    )


class TopologyTraceTool:
    def __init__(self, *, client: Optional[TopologyAPIClient] = None):
        self.client = client or TopologyAPIClient()

    async def _run(
        self,
        traceId: str,
        region: str,
        env: str,
        start_time_ms: int,
        end_time_ms: int,
        detail: bool = False,
    ) -> str:
        if not (traceId or "").strip():
            return _err("Missing traceId.")
        if (time_err := _validate_time_range(start_time_ms, end_time_ms)):
            return _err(time_err)

        params = {
            "traceId": traceId.strip(),
            "region": region,
            "env": env,
            "startTime": int(start_time_ms),
            "endTime": int(end_time_ms),
            "detail": bool(detail),
        }
        return await _safe_call(self.client, "/topology/trace", params)


# ---------------------------------------------------------------------------
# 3) topology_edge_drill_down
# ---------------------------------------------------------------------------


def _normalize_drill_down(body: Any) -> Any:
    if not isinstance(body, dict):
        return body
    items, units = _lift_units(body.get("items") or [])
    out: dict[str, Any] = {"items": items}
    if units is not None:
        out["units"] = units
    overview = body.get("rhinoStreamUrl")
    if overview:
        out["_links"] = {"overview": overview}
    return out


class TopologyEdgeDrillDownInput(BaseModel):
    serviceId: str = Field(..., description="Current service id.")
    start_time_ms: int = Field(..., description="Start time (epoch ms).")
    end_time_ms: int = Field(..., description="End time (epoch ms).")
    direction: Direction = Field(
        default="downstream",
        description="upstream = callers, downstream = dependencies.",
    )
    url: Optional[str] = Field(
        default=None,
        description="Optional interface path on the current service to filter peers.",
    )
    topPercentile: Optional[Percentile] = Field(
        default=None, description="Latency percentile (default 50)."
    )
    page: Optional[int] = Field(default=None, description="Page, default 1.")
    pageSize: Optional[int] = Field(default=None, description="Page size, default 20.")


class TopologyEdgeDrillDownTool:
    def __init__(self, *, client: Optional[TopologyAPIClient] = None):
        self.client = client or TopologyAPIClient()

    async def _run(
        self,
        serviceId: str,
        start_time_ms: int,
        end_time_ms: int,
        direction: str = "downstream",
        url: Optional[str] = None,
        topPercentile: Optional[int] = None,
        page: Optional[int] = None,
        pageSize: Optional[int] = None,
    ) -> str:
        if not (serviceId or "").strip():
            return _err("Missing serviceId.")
        if (time_err := _validate_time_range(start_time_ms, end_time_ms)):
            return _err(time_err)

        params = {
            "serviceId": serviceId.strip(),
            "startTime": int(start_time_ms),
            "endTime": int(end_time_ms),
            "direction": direction,
            "url": url,
            "topPercentile": topPercentile,
            "page": page,
            "pageSize": pageSize,
        }
        return await _safe_call(
            self.client,
            "/topology/edge/drill-down",
            params,
            normalize=_normalize_drill_down,
        )


# ---------------------------------------------------------------------------
# 4) topology_edge_iface_list
# ---------------------------------------------------------------------------


def _normalize_list_with_units(body: Any) -> Any:
    """Wrap raw list responses as ``{items, units?}`` with units lifted."""
    if not isinstance(body, list):
        return body
    items, units = _lift_units(body)
    out: dict[str, Any] = {"items": items}
    if units is not None:
        out["units"] = units
    return out


class TopologyEdgeIfaceListInput(BaseModel):
    serviceId: str = Field(..., description="Callee (provider) id.")
    callerApp: str = Field(..., description="Caller (client) id.")
    start_time_ms: int = Field(..., description="Start time (epoch ms).")
    end_time_ms: int = Field(..., description="End time (epoch ms).")
    topPercentile: Optional[Percentile] = Field(
        default=None, description="Latency percentile (default 50)."
    )
    page: Optional[int] = Field(default=None, description="Page, default 1.")
    pageSize: Optional[int] = Field(default=None, description="Page size, default 20.")


class TopologyEdgeIfaceListTool:
    def __init__(self, *, client: Optional[TopologyAPIClient] = None):
        self.client = client or TopologyAPIClient()

    async def _run(
        self,
        serviceId: str,
        callerApp: str,
        start_time_ms: int,
        end_time_ms: int,
        topPercentile: Optional[int] = None,
        page: Optional[int] = None,
        pageSize: Optional[int] = None,
    ) -> str:
        if not (serviceId or "").strip():
            return _err("Missing serviceId (callee).")
        if not (callerApp or "").strip():
            return _err("Missing callerApp (caller).")
        if (time_err := _validate_time_range(start_time_ms, end_time_ms)):
            return _err(time_err)

        params = {
            "serviceId": serviceId.strip(),
            "callerApp": callerApp.strip(),
            "startTime": int(start_time_ms),
            "endTime": int(end_time_ms),
            "topPercentile": topPercentile,
            "page": page,
            "pageSize": pageSize,
        }
        return await _safe_call(
            self.client,
            "/topology/edge/iface-list",
            params,
            normalize=_normalize_list_with_units,
        )


# ---------------------------------------------------------------------------
# 5) topology_edge_iface_metrics
# ---------------------------------------------------------------------------


class TopologyEdgeIfaceMetricsInput(BaseModel):
    serviceId: str = Field(..., description="Callee (provider) id.")
    callerApp: str = Field(..., description="Caller (client) id.")
    start_time_ms: int = Field(..., description="Start time (epoch ms).")
    end_time_ms: int = Field(..., description="End time (epoch ms).")
    url: Optional[str] = Field(
        default=None,
        description="Interface path. Omit for caller->callee aggregate.",
    )


class TopologyEdgeIfaceMetricsTool:
    def __init__(self, *, client: Optional[TopologyAPIClient] = None):
        self.client = client or TopologyAPIClient()

    async def _run(
        self,
        serviceId: str,
        callerApp: str,
        start_time_ms: int,
        end_time_ms: int,
        url: Optional[str] = None,
    ) -> str:
        if not (serviceId or "").strip():
            return _err("Missing serviceId (callee).")
        if not (callerApp or "").strip():
            return _err("Missing callerApp (caller).")
        if (time_err := _validate_time_range(start_time_ms, end_time_ms)):
            return _err(time_err)

        params = {
            "serviceId": serviceId.strip(),
            "callerApp": callerApp.strip(),
            "startTime": int(start_time_ms),
            "endTime": int(end_time_ms),
            "url": url,
        }
        return await _safe_call(
            self.client,
            "/topology/edge/iface-metrics",
            params,
            normalize=_normalize_promql_matrix,
        )


# ---------------------------------------------------------------------------
# 6) topology_edge_comp_drill_down
# ---------------------------------------------------------------------------


def _normalize_comp_drill_down(body: Any) -> Any:
    if not isinstance(body, dict):
        return body
    out: dict[str, Any] = {
        "serviceId": body.get("serviceId"),
        "componentId": body.get("componentId"),
        "componentKind": body.get("componentKind"),
    }
    qps = _to_float(body.get("qps"))
    series = body.get("qpsTimeSeries")
    has_series = bool(series)
    if qps is None and not has_series:
        out["note"] = "No data in this time range."
        return out
    out["qps"] = qps
    out["qpsTimeSeries"] = _normalize_pair_series(series)
    out["units"] = {"qps": "requests/sec", "ts": "epoch_ms"}
    return out


class TopologyEdgeCompDrillDownInput(BaseModel):
    serviceId: str = Field(..., description="Calling service id.")
    componentId: str = Field(..., description="Component cluster id.")
    componentKind: ComponentKind = Field(..., description="Component kind.")
    start_time_ms: int = Field(..., description="Start time (epoch ms).")
    end_time_ms: int = Field(..., description="End time (epoch ms).")
    role: Optional[ComponentRole] = Field(
        default=None,
        description="Required for kafka; ignored otherwise.",
    )


class TopologyEdgeCompDrillDownTool:
    def __init__(self, *, client: Optional[TopologyAPIClient] = None):
        self.client = client or TopologyAPIClient()

    async def _run(
        self,
        serviceId: str,
        componentId: str,
        componentKind: str,
        start_time_ms: int,
        end_time_ms: int,
        role: Optional[str] = None,
    ) -> str:
        if not (serviceId or "").strip():
            return _err("Missing serviceId.")
        if not (componentId or "").strip():
            return _err("Missing componentId.")
        if not (componentKind or "").strip():
            return _err("Missing componentKind.")
        if (time_err := _validate_time_range(start_time_ms, end_time_ms)):
            return _err(time_err)
        if (role_err := _validate_kafka_role(componentKind, role)):
            return _err(role_err)

        params = {
            "serviceId": serviceId.strip(),
            "componentId": componentId.strip(),
            "componentKind": componentKind.strip(),
            "startTime": int(start_time_ms),
            "endTime": int(end_time_ms),
            "role": role,
        }
        return await _safe_call(
            self.client,
            "/topology/edge/comp-drill-down",
            params,
            normalize=_normalize_comp_drill_down,
        )


# ---------------------------------------------------------------------------
# 7) topology_edge_comp_ent_list
# ---------------------------------------------------------------------------


class TopologyEdgeCompEntListInput(BaseModel):
    serviceId: str = Field(..., description="Calling service id.")
    componentId: str = Field(..., description="Component cluster id.")
    componentKind: ComponentKind = Field(..., description="Component kind.")
    start_time_ms: int = Field(..., description="Start time (epoch ms).")
    end_time_ms: int = Field(..., description="End time (epoch ms).")
    role: Optional[ComponentRole] = Field(
        default=None, description="Required for kafka; ignored otherwise."
    )
    topPercentile: Optional[Percentile] = Field(
        default=None, description="Latency percentile (default 50)."
    )


class TopologyEdgeCompEntListTool:
    def __init__(self, *, client: Optional[TopologyAPIClient] = None):
        self.client = client or TopologyAPIClient()

    async def _run(
        self,
        serviceId: str,
        componentId: str,
        componentKind: str,
        start_time_ms: int,
        end_time_ms: int,
        role: Optional[str] = None,
        topPercentile: Optional[int] = None,
    ) -> str:
        if not (serviceId or "").strip():
            return _err("Missing serviceId.")
        if not (componentId or "").strip():
            return _err("Missing componentId.")
        if not (componentKind or "").strip():
            return _err("Missing componentKind.")
        if (time_err := _validate_time_range(start_time_ms, end_time_ms)):
            return _err(time_err)
        if (role_err := _validate_kafka_role(componentKind, role)):
            return _err(role_err)

        params = {
            "serviceId": serviceId.strip(),
            "componentId": componentId.strip(),
            "componentKind": componentKind.strip(),
            "startTime": int(start_time_ms),
            "endTime": int(end_time_ms),
            "role": role,
            "topPercentile": topPercentile,
        }
        return await _safe_call(
            self.client,
            "/topology/edge/comp-ent-list",
            params,
            normalize=_normalize_list_with_units,
        )


# ---------------------------------------------------------------------------
# 8) topology_domain_metrics (merged WAF + DDoS)
# ---------------------------------------------------------------------------


_DOMAIN_PATH = {
    "waf": "/topology/domain/waf-metrics",
    "ddos": "/topology/domain/ddos-metrics",
}


def _normalize_domain_metrics(body: Any) -> Any:
    if not isinstance(body, dict):
        return body
    points_in = body.get("points") or []
    points_out: list[dict[str, Any]] = []
    for p in points_in:
        if not isinstance(p, dict):
            continue
        ts = p.get("timestampMs")
        try:
            ts_int = int(ts)
        except (TypeError, ValueError):
            continue
        points_out.append({"ts": ts_int, "value": _to_float(p.get("value"))})
    return {
        "host": body.get("host"),
        "requestUri": body.get("requestUri"),
        "statistics": body.get("statistics"),
        "unit": body.get("unit"),
        "points": points_out,
        "tsUnit": "epoch_ms",
    }


class TopologyDomainMetricsInput(BaseModel):
    kind: DomainKind = Field(
        ..., description="waf for WAF metrics, ddos for DDoS metrics."
    )
    domain: str = Field(..., description="Target domain (host).")
    url: str = Field(..., description='URI path, exact match. Use "/" for root.')
    region: Region = Field(..., description="SLS region / business region.")
    statistics: DomainStatistic = Field(
        ..., description="One statistic per call. Call twice for combos."
    )
    start_time_ms: int = Field(..., description="Start time (epoch ms).")
    end_time_ms: int = Field(..., description="End time (epoch ms).")
    limit: int = Field(default=100, description="Max data points (default 100).")


class TopologyDomainMetricsTool:
    def __init__(self, *, client: Optional[TopologyAPIClient] = None):
        self.client = client or TopologyAPIClient()

    async def _run(
        self,
        kind: str,
        domain: str,
        url: str,
        region: str,
        statistics: str,
        start_time_ms: int,
        end_time_ms: int,
        limit: int = 100,
    ) -> str:
        if kind not in _DOMAIN_PATH:
            return _err("kind must be 'waf' or 'ddos'.")
        if not (domain or "").strip():
            return _err("Missing domain.")
        if (time_err := _validate_time_range(start_time_ms, end_time_ms)):
            return _err(time_err)
        if limit <= 0:
            return _err("limit must be a positive integer.")

        params = {
            "domain": domain.strip(),
            "url": url if url else "/",
            "region": region,
            "statistics": statistics,
            "startTime": int(start_time_ms),
            "endTime": int(end_time_ms),
            "limit": int(limit),
        }
        return await _safe_call(
            self.client,
            _DOMAIN_PATH[kind],
            params,
            normalize=_normalize_domain_metrics,
        )


# ---------------------------------------------------------------------------
# 9) topology_ds_metric_summary
# ---------------------------------------------------------------------------


class TopologyDsMetricSummaryInput(BaseModel):
    serviceId: str = Field(..., description="AppCenter service name.")


class TopologyDsMetricSummaryTool:
    def __init__(self, *, client: Optional[TopologyAPIClient] = None):
        self.client = client or TopologyAPIClient()

    async def _run(self, serviceId: str) -> str:
        sid = (serviceId or "").strip()
        if not sid:
            return _err("Missing serviceId.")
        return await _safe_call(
            self.client,
            "/topology/ds/metric-summary",
            {"serviceId": sid},
            normalize=_strip_nones,
        )
