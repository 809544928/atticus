"""Service Topology tools (internal HTTP, replaces the old MCP integration).

Direct HTTPS calls to ``topology_api_base_url`` (default
``https://rhino.fintopia.tech``). Exposes 9 focused tools covering the
scenarios used in incident investigation / topology drill-down.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from langchain_core.tools import StructuredTool

from atticus.tools.topology.tools import (
    TopologyDomainMetricsInput,
    TopologyDomainMetricsTool,
    TopologyDsMetricSummaryInput,
    TopologyDsMetricSummaryTool,
    TopologyEdgeCompDrillDownInput,
    TopologyEdgeCompDrillDownTool,
    TopologyEdgeCompEntListInput,
    TopologyEdgeCompEntListTool,
    TopologyEdgeDrillDownInput,
    TopologyEdgeDrillDownTool,
    TopologyEdgeIfaceListInput,
    TopologyEdgeIfaceListTool,
    TopologyEdgeIfaceMetricsInput,
    TopologyEdgeIfaceMetricsTool,
    TopologySubgraphInput,
    TopologySubgraphTool,
    TopologyTraceInput,
    TopologyTraceTool,
)

if TYPE_CHECKING:
    from atticus.tools.base import ToolDef

__all__ = [
    "get_tool_defs",
    "get_topology_tools",
    "TopologySubgraphTool",
    "TopologyTraceTool",
    "TopologyEdgeDrillDownTool",
    "TopologyEdgeIfaceListTool",
    "TopologyEdgeIfaceMetricsTool",
    "TopologyEdgeCompDrillDownTool",
    "TopologyEdgeCompEntListTool",
    "TopologyDomainMetricsTool",
    "TopologyDsMetricSummaryTool",
]


def get_tool_defs() -> list["ToolDef"]:
    """Return the framework-agnostic tool definitions for Service Topology."""
    from atticus.tools.base import ToolDef

    subgraph = TopologySubgraphTool()
    trace = TopologyTraceTool()
    edge_drill_down = TopologyEdgeDrillDownTool()
    edge_iface_list = TopologyEdgeIfaceListTool()
    edge_iface_metrics = TopologyEdgeIfaceMetricsTool()
    edge_comp_drill_down = TopologyEdgeCompDrillDownTool()
    edge_comp_ent_list = TopologyEdgeCompEntListTool()
    domain_metrics = TopologyDomainMetricsTool()
    ds_metric_summary = TopologyDsMetricSummaryTool()

    return [
        ToolDef(
            name="topology_subgraph",
            description=(
                "1-hop bidirectional topology subgraph around a service. "
                "Returns flattened {nodes:[{id,type,...}], edges:[{src,dst,protocol}]}. "
                "Node types: Service / Component / Domain / External. "
                "Use scope to filter (default Service+Component) and maxNodes to cap size. "
                "Always run first."
            ),
            parameters=TopologySubgraphInput,
            handler=subgraph._run,
        ),
        ToolDef(
            name="topology_trace",
            description=(
                "Reconstruct topology for a single traceId. Requires region "
                "and env. Set detail=true for raw Jaeger spans / Istio logs."
            ),
            parameters=TopologyTraceInput,
            handler=trace._run,
        ),
        ToolDef(
            name="topology_edge_drill_down",
            description=(
                "List upstream or downstream services of a service with "
                "per-peer QPS / error / latency."
            ),
            parameters=TopologyEdgeDrillDownInput,
            handler=edge_drill_down._run,
        ),
        ToolDef(
            name="topology_edge_iface_list",
            description=(
                "Interfaces the callee exposes to the caller, with per-iface "
                "QPS / error / latency. serviceId=callee, callerApp=caller."
            ),
            parameters=TopologyEdgeIfaceListInput,
            handler=edge_iface_list._run,
        ),
        ToolDef(
            name="topology_edge_iface_metrics",
            description=(
                "QPS/error timeseries for one caller->callee interface "
                "(omit url for aggregate). serviceId=callee, callerApp=caller. "
                "Returns {series:[{name,unit,points:[{ts,value}]}], tsUnit:'epoch_ms'}."
            ),
            parameters=TopologyEdgeIfaceMetricsInput,
            handler=edge_iface_metrics._run,
        ),
        ToolDef(
            name="topology_edge_comp_drill_down",
            description=(
                "Aggregate QPS + qpsTimeSeries for service->component cluster "
                "(mysql/redis/mongodb/kafka). No latency field. "
                "Kafka MUST set role. Returns note if no data in range."
            ),
            parameters=TopologyEdgeCompDrillDownInput,
            handler=edge_comp_drill_down._run,
        ),
        ToolDef(
            name="topology_edge_comp_ent_list",
            description=(
                "Per-entity metrics under a service->component edge "
                "(MySQL db:table / Redis keyPrefix / Mongo db:collection / "
                "Kafka topic). Kafka MUST set role."
            ),
            parameters=TopologyEdgeCompEntListInput,
            handler=edge_comp_ent_list._run,
        ),
        ToolDef(
            name="topology_domain_metrics",
            description=(
                "Domain-level WAF or DDoS metric timeseries (kind=waf|ddos). "
                "One statistic per call; call twice for combos."
            ),
            parameters=TopologyDomainMetricsInput,
            handler=domain_metrics._run,
        ),
        ToolDef(
            name="topology_ds_metric_summary",
            description=(
                "List scanned metrics for a service, grouped by datasource "
                "and category. Use before composing PromQL/InfluxQL."
            ),
            parameters=TopologyDsMetricSummaryInput,
            handler=ds_metric_summary._run,
        ),
    ]


def get_topology_tools() -> list[StructuredTool]:
    """Return LangChain StructuredTools for Service Topology."""
    from atticus.tools.adapters.langchain import to_langchain_list

    return to_langchain_list(get_tool_defs())
