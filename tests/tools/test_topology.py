"""Tests for Service Topology tools (direct HTTP, replaces MCP integration)."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from atticus.tools.topology.client import TopologyAPIClient, TopologyAPIError


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


class TestTopologyAPIClient:
    def test_init_strips_trailing_slash(self):
        client = TopologyAPIClient(base_url="https://rhino.fintopia.tech/")
        assert client.base_url == "https://rhino.fintopia.tech"

    def test_url_with_leading_slash(self):
        client = TopologyAPIClient(base_url="https://rhino.fintopia.tech")
        assert client._url("/topology/subgraph") == "https://rhino.fintopia.tech/topology/subgraph"

    def test_url_without_leading_slash(self):
        client = TopologyAPIClient(base_url="https://rhino.fintopia.tech")
        assert client._url("topology/subgraph") == "https://rhino.fintopia.tech/topology/subgraph"

    def test_url_raises_when_base_missing(self):
        with patch("atticus.tools.topology.client.dynamic_settings") as mock_settings:
            mock_settings.topology_api_base_url = ""
            client = TopologyAPIClient(base_url="")
            with pytest.raises(RuntimeError, match="Topology API base URL not configured"):
                client._url("/topology/subgraph")

    def test_clean_params_drops_none_and_coerces_bool(self):
        out = TopologyAPIClient._clean_params({"a": 1, "b": None, "c": True, "d": False, "e": "x"})
        assert out == {"a": 1, "c": "true", "d": "false", "e": "x"}

    @pytest.mark.asyncio
    async def test_get_strips_envelope_body(self):
        client = TopologyAPIClient(base_url="https://example.com")

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "status": {"code": 0, "detail": ""},
            "body": {"totalNodes": 3, "nodes": []},
        }
        mock_response.raise_for_status = MagicMock()

        with patch("httpx.AsyncClient") as mock_client_cls:
            mock_client = AsyncMock()
            mock_client.get = AsyncMock(return_value=mock_response)
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock()
            mock_client_cls.return_value = mock_client

            result = await client.get("/topology/subgraph", params={"serviceId": "svc"})

        assert result == {"totalNodes": 3, "nodes": []}
        called_url = mock_client.get.call_args.args[0]
        called_params = mock_client.get.call_args.kwargs["params"]
        assert called_url == "https://example.com/topology/subgraph"
        assert called_params == {"serviceId": "svc"}

    @pytest.mark.asyncio
    async def test_get_raises_on_nonzero_status(self):
        client = TopologyAPIClient(base_url="https://example.com")

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "status": {"code": 500, "detail": "boom"},
            "body": None,
        }
        mock_response.raise_for_status = MagicMock()

        with patch("httpx.AsyncClient") as mock_client_cls:
            mock_client = AsyncMock()
            mock_client.get = AsyncMock(return_value=mock_response)
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock()
            mock_client_cls.return_value = mock_client

            with pytest.raises(TopologyAPIError, match="status.code=500"):
                await client.get("/topology/subgraph", params={"serviceId": "svc"})

    @pytest.mark.asyncio
    async def test_get_returns_full_payload_when_no_body_key(self):
        client = TopologyAPIClient(base_url="https://example.com")

        mock_response = MagicMock()
        mock_response.json.return_value = {"foo": "bar"}
        mock_response.raise_for_status = MagicMock()

        with patch("httpx.AsyncClient") as mock_client_cls:
            mock_client = AsyncMock()
            mock_client.get = AsyncMock(return_value=mock_response)
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock()
            mock_client_cls.return_value = mock_client

            result = await client.get("/some/path", params=None)

        assert result == {"foo": "bar"}

    @pytest.mark.asyncio
    async def test_get_strips_double_envelope(self):
        """``iface-metrics`` returns ``{status, body:{status, body:<data>}}``."""
        client = TopologyAPIClient(base_url="https://example.com")

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "status": {"code": 0, "detail": ""},
            "body": {
                "status": {"code": 0, "detail": ""},
                "body": {"resultType": "matrix", "result": []},
            },
        }
        mock_response.raise_for_status = MagicMock()

        with patch("httpx.AsyncClient") as mock_client_cls:
            mock_client = AsyncMock()
            mock_client.get = AsyncMock(return_value=mock_response)
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock()
            mock_client_cls.return_value = mock_client

            result = await client.get("/topology/edge/iface-metrics", params=None)

        assert result == {"resultType": "matrix", "result": []}

    @pytest.mark.asyncio
    async def test_get_raises_on_inner_envelope_error(self):
        client = TopologyAPIClient(base_url="https://example.com")

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "status": {"code": 0, "detail": ""},
            "body": {
                "status": {"code": 503, "detail": "inner boom"},
                "body": None,
            },
        }
        mock_response.raise_for_status = MagicMock()

        with patch("httpx.AsyncClient") as mock_client_cls:
            mock_client = AsyncMock()
            mock_client.get = AsyncMock(return_value=mock_response)
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock()
            mock_client_cls.return_value = mock_client

            with pytest.raises(TopologyAPIError, match="status.code=503"):
                await client.get("/topology/edge/iface-metrics", params=None)


# ---------------------------------------------------------------------------
# Normalization helpers
# ---------------------------------------------------------------------------


class TestNormalizationHelpers:
    def test_pair_series_seconds_to_ms_and_str_to_float(self):
        from atticus.tools.topology.tools import _normalize_pair_series

        out = _normalize_pair_series([[1776739318, "2137.17"], [1776739378, "2200"]])
        assert out == [
            {"ts": 1776739318000, "value": 2137.17},
            {"ts": 1776739378000, "value": 2200.0},
        ]

    def test_pair_series_skips_malformed(self):
        from atticus.tools.topology.tools import _normalize_pair_series

        out = _normalize_pair_series([None, [1, "x"], "bad", [2, "3"]])
        assert out == [{"ts": 1000, "value": None}, {"ts": 2000, "value": 3.0}]

    def test_promql_matrix_flatten(self):
        from atticus.tools.topology.tools import _normalize_promql_matrix

        raw = {
            "resultType": "matrix",
            "result": [
                {
                    "metric": {"name": "errQps", "unit": " req/s "},
                    "values": [
                        {"time": 100, "value": 0, "unit": "", "valueStr": ""},
                        {"time": 160, "value": "1.5", "unit": "", "valueStr": ""},
                    ],
                }
            ],
        }
        out = _normalize_promql_matrix(raw)
        assert out["tsUnit"] == "epoch_ms"
        assert out["series"] == [
            {
                "name": "errQps",
                "unit": "req/s",
                "points": [
                    {"ts": 100000, "value": 0.0},
                    {"ts": 160000, "value": 1.5},
                ],
            }
        ]

    def test_lift_units_when_uniform(self):
        from atticus.tools.topology.tools import _lift_units

        items = [
            {"name": "a", "qps": 1, "units": {"qps": "rps"}},
            {"name": "b", "qps": 2, "units": {"qps": "rps"}},
        ]
        out, units = _lift_units(items)
        assert units == {"qps": "rps"}
        assert out == [{"name": "a", "qps": 1}, {"name": "b", "qps": 2}]

    def test_lift_units_keeps_per_item_when_inconsistent(self):
        from atticus.tools.topology.tools import _lift_units

        items = [
            {"name": "a", "units": {"qps": "rps"}},
            {"name": "b", "units": {"qps": "OTHER"}},
        ]
        out, units = _lift_units(items)
        assert units is None
        assert out == items

    def test_strip_nones_recursive(self):
        from atticus.tools.topology.tools import _strip_nones

        d = {"a": 1, "b": None, "c": {"x": None, "y": [{"k": None, "z": 0}]}}
        assert _strip_nones(d) == {"a": 1, "c": {"y": [{"z": 0}]}}

    def test_promql_matrix_skips_malformed_series(self):
        from atticus.tools.topology.tools import _normalize_promql_matrix

        out = _normalize_promql_matrix(
            {"result": [None, "bad", {"metric": {"name": "qps"}, "values": []}]}
        )
        assert out["series"] == [{"name": "qps", "unit": None, "points": []}]

    def test_promql_matrix_non_dict_input(self):
        from atticus.tools.topology.tools import _normalize_promql_matrix

        assert _normalize_promql_matrix(None) == {"series": [], "tsUnit": "epoch_ms"}
        assert _normalize_promql_matrix([]) == {"series": [], "tsUnit": "epoch_ms"}


# ---------------------------------------------------------------------------
# Subgraph flattening
# ---------------------------------------------------------------------------


_SUBGRAPH_RAW = {
    "nodes": [
        {
            "id": "3_85",
            "labels": ["Service"],
            "properties": {
                "id": "cash-loan-api",
                "app": "11",
                "name": "cash-loan-api",
                "repo": "git@example",
                "region": "cn",
                "namespace": "cashloan",
                "deploymentName": "java-cash-loan-api",
            },
        },
        {
            "id": "5_14",
            "labels": ["Component"],
            "properties": {
                "id": "loan_customer_flow_prod",
                "kind": "redis",
                "subtype": "cluster",
            },
        },
        {
            "id": "6_22",
            "labels": ["Domain"],
            "properties": {"id": "api.example.com"},
        },
        {
            "id": "7_99",
            "labels": ["External"],
            "properties": {"id": "third-party"},
        },
    ],
    "edges": [
        {
            "id": "4_1",
            "label": "DEPENDS_ON",
            "startId": "3_85",
            "endId": "5_14",
            "properties": {
                "src_id": "cash-loan-api",
                "dst_id": "loan_customer_flow_prod",
                "edge_key": "k",
                "protocol": "redis",
                "first_seen_at": 1,
                "last_seen_at": 2,
            },
        },
        {
            "id": "4_2",
            "label": "DEPENDS_ON",
            "startId": "3_85",
            "endId": "7_99",
            "properties": {"protocol": "http"},
        },
    ],
    "totalNodes": 4,
    "totalEdges": 2,
}


class TestSubgraphFlatten:
    def test_default_scope_drops_domain_and_external(self):
        from atticus.tools.topology.tools import _flatten_subgraph

        out = _flatten_subgraph(_SUBGRAPH_RAW, scope="default", max_nodes=None)
        node_ids = [n["id"] for n in out["nodes"]]
        assert node_ids == ["cash-loan-api", "loan_customer_flow_prod"]
        assert all(n["type"] in {"Service", "Component"} for n in out["nodes"])
        assert out["edges"] == [
            {
                "src": "cash-loan-api",
                "dst": "loan_customer_flow_prod",
                "label": "DEPENDS_ON",
                "protocol": "redis",
            }
        ]
        assert "totalNodes" not in out and "totalEdges" not in out

    def test_node_drops_noise_keeps_signal(self):
        from atticus.tools.topology.tools import _flatten_subgraph

        out = _flatten_subgraph(_SUBGRAPH_RAW, scope="default", max_nodes=None)
        svc = next(n for n in out["nodes"] if n["id"] == "cash-loan-api")
        assert svc == {
            "id": "cash-loan-api",
            "type": "Service",
            "region": "cn",
            "namespace": "cashloan",
            "repo": "git@example",
        }
        comp = next(n for n in out["nodes"] if n["id"] == "loan_customer_flow_prod")
        assert comp == {
            "id": "loan_customer_flow_prod",
            "type": "Component",
            "kind": "redis",
            "subtype": "cluster",
        }

    def test_scope_all_includes_external(self):
        from atticus.tools.topology.tools import _flatten_subgraph

        out = _flatten_subgraph(_SUBGRAPH_RAW, scope="all", max_nodes=None)
        node_ids = sorted(n["id"] for n in out["nodes"])
        assert node_ids == [
            "api.example.com",
            "cash-loan-api",
            "loan_customer_flow_prod",
            "third-party",
        ]

    def test_services_only(self):
        from atticus.tools.topology.tools import _flatten_subgraph

        out = _flatten_subgraph(_SUBGRAPH_RAW, scope="services_only", max_nodes=None)
        assert [n["id"] for n in out["nodes"]] == ["cash-loan-api"]
        assert out["edges"] == []

    def test_max_nodes_truncates_and_filters_edges(self):
        from atticus.tools.topology.tools import _flatten_subgraph

        out = _flatten_subgraph(_SUBGRAPH_RAW, scope="all", max_nodes=2)
        assert out["truncated"] is True
        assert len(out["nodes"]) == 2
        for edge in out["edges"]:
            assert edge["src"] in {n["id"] for n in out["nodes"]}
            assert edge["dst"] in {n["id"] for n in out["nodes"]}


# ---------------------------------------------------------------------------
# Per-tool normalize: drill_down + comp_drill_down + domain_metrics
# ---------------------------------------------------------------------------


class TestPerToolNormalize:
    def test_drill_down_lifts_units_and_links(self):
        from atticus.tools.topology.tools import _normalize_drill_down

        body = {
            "rhinoStreamUrl": "https://ui/overview",
            "items": [
                {
                    "targetId": "a",
                    "qps": 1.0,
                    "units": {"qps": "rps", "latency": "ms"},
                },
                {
                    "targetId": "b",
                    "qps": 2.0,
                    "units": {"qps": "rps", "latency": "ms"},
                },
            ],
        }
        out = _normalize_drill_down(body)
        assert out["units"] == {"qps": "rps", "latency": "ms"}
        assert all("units" not in i for i in out["items"])
        assert out["_links"] == {"overview": "https://ui/overview"}

    def test_comp_drill_down_no_data_note(self):
        from atticus.tools.topology.tools import _normalize_comp_drill_down

        body = {
            "serviceId": "svc",
            "componentId": "db",
            "componentKind": "mysql",
            "qps": None,
            "qpsTimeSeries": None,
        }
        out = _normalize_comp_drill_down(body)
        assert out.get("note") == "No data in this time range."
        assert "qpsTimeSeries" not in out

    def test_comp_drill_down_normalizes_series(self):
        from atticus.tools.topology.tools import _normalize_comp_drill_down

        body = {
            "serviceId": "svc",
            "componentId": "rds",
            "componentKind": "redis",
            "qps": 100,
            "qpsTimeSeries": [[10, "1.5"], [70, "2.5"]],
        }
        out = _normalize_comp_drill_down(body)
        assert out["qps"] == 100.0
        assert out["qpsTimeSeries"] == [
            {"ts": 10000, "value": 1.5},
            {"ts": 70000, "value": 2.5},
        ]
        assert out["units"]["ts"] == "epoch_ms"

    def test_domain_metrics_normalizes_points(self):
        from atticus.tools.topology.tools import _normalize_domain_metrics

        body = {
            "host": "h",
            "requestUri": "/",
            "statistics": "QPS",
            "unit": "qps",
            "points": [
                {"timestampMs": 1000, "value": 0},
                {"timestampMs": 2000, "value": 1.5},
            ],
        }
        out = _normalize_domain_metrics(body)
        assert out["tsUnit"] == "epoch_ms"
        assert out["points"] == [
            {"ts": 1000, "value": 0.0},
            {"ts": 2000, "value": 1.5},
        ]


# ---------------------------------------------------------------------------
# Tool factory
# ---------------------------------------------------------------------------


class TestGetToolDefs:
    def test_returns_nine_tools_with_expected_names(self):
        from atticus.tools.topology import get_tool_defs

        defs = get_tool_defs()
        names = [d.name for d in defs]

        expected = [
            "topology_subgraph",
            "topology_trace",
            "topology_edge_drill_down",
            "topology_edge_iface_list",
            "topology_edge_iface_metrics",
            "topology_edge_comp_drill_down",
            "topology_edge_comp_ent_list",
            "topology_domain_metrics",
            "topology_ds_metric_summary",
        ]
        assert names == expected
        assert len(defs) == 9

    def test_get_topology_tools_returns_langchain_structured_tools(self):
        from langchain_core.tools import StructuredTool

        from atticus.tools.topology import get_topology_tools

        tools = get_topology_tools()
        assert len(tools) == 9
        assert all(isinstance(t, StructuredTool) for t in tools)


# ---------------------------------------------------------------------------
# Per-tool parameter assembly (minimum happy path)
# ---------------------------------------------------------------------------


def _make_mock_client(capture: dict):
    """Build a mocked TopologyAPIClient.get that records path + params."""

    async def _get(path, params=None):
        capture["path"] = path
        capture["params"] = params or {}
        return {"echo": True}

    client = TopologyAPIClient(base_url="https://example.com")
    client.get = AsyncMock(side_effect=_get)
    return client


class TestToolParamAssembly:
    @pytest.mark.asyncio
    async def test_subgraph(self):
        from atticus.tools.topology import TopologySubgraphTool

        cap: dict = {}
        tool = TopologySubgraphTool(client=_make_mock_client(cap))
        out = json.loads(await tool._run(serviceId="cash-loan-api"))

        assert out["ok"] is True
        assert cap["path"] == "/topology/subgraph"
        assert cap["params"] == {"serviceId": "cash-loan-api"}

    @pytest.mark.asyncio
    async def test_subgraph_missing_service_id(self):
        from atticus.tools.topology import TopologySubgraphTool

        tool = TopologySubgraphTool(client=_make_mock_client({}))
        out = json.loads(await tool._run(serviceId=""))
        assert out["ok"] is False

    @pytest.mark.asyncio
    async def test_subgraph_negative_max_nodes_rejected(self):
        from atticus.tools.topology import TopologySubgraphTool

        tool = TopologySubgraphTool(client=_make_mock_client({}))
        out = json.loads(await tool._run(serviceId="svc", maxNodes=-1))
        assert out["ok"] is False
        assert "maxNodes" in out["error"]

    @pytest.mark.asyncio
    async def test_subgraph_invalid_scope(self):
        from atticus.tools.topology import TopologySubgraphTool

        tool = TopologySubgraphTool(client=_make_mock_client({}))
        out = json.loads(await tool._run(serviceId="svc", scope="bogus"))
        assert out["ok"] is False
        assert "scope" in out["error"]

    @pytest.mark.asyncio
    async def test_trace(self):
        from atticus.tools.topology import TopologyTraceTool

        cap: dict = {}
        tool = TopologyTraceTool(client=_make_mock_client(cap))
        out = json.loads(
            await tool._run(
                traceId="abc",
                region="cn",
                env="prod",
                start_time_ms=1,
                end_time_ms=2,
                detail=True,
            )
        )

        assert out["ok"] is True
        assert cap["path"] == "/topology/trace"
        assert cap["params"] == {
            "traceId": "abc",
            "region": "cn",
            "env": "prod",
            "startTime": 1,
            "endTime": 2,
            "detail": True,
        }

    @pytest.mark.asyncio
    async def test_trace_invalid_time_range(self):
        from atticus.tools.topology import TopologyTraceTool

        tool = TopologyTraceTool(client=_make_mock_client({}))
        out = json.loads(
            await tool._run(traceId="x", region="cn", env="prod", start_time_ms=10, end_time_ms=1)
        )
        assert out["ok"] is False

    @pytest.mark.asyncio
    async def test_edge_drill_down(self):
        from atticus.tools.topology import TopologyEdgeDrillDownTool

        cap: dict = {}
        tool = TopologyEdgeDrillDownTool(client=_make_mock_client(cap))
        out = json.loads(
            await tool._run(
                serviceId="svc",
                start_time_ms=1,
                end_time_ms=2,
                direction="upstream",
            )
        )

        assert out["ok"] is True
        assert cap["path"] == "/topology/edge/drill-down"
        assert cap["params"] == {
            "serviceId": "svc",
            "startTime": 1,
            "endTime": 2,
            "direction": "upstream",
            "url": None,
            "topPercentile": None,
            "page": None,
            "pageSize": None,
        }

    @pytest.mark.asyncio
    async def test_edge_iface_list(self):
        from atticus.tools.topology import TopologyEdgeIfaceListTool

        cap: dict = {}
        tool = TopologyEdgeIfaceListTool(client=_make_mock_client(cap))
        out = json.loads(
            await tool._run(
                serviceId="loan-user-api",
                callerApp="cash-loan-service",
                start_time_ms=1,
                end_time_ms=2,
            )
        )

        assert out["ok"] is True
        assert cap["path"] == "/topology/edge/iface-list"
        assert cap["params"]["serviceId"] == "loan-user-api"
        assert cap["params"]["callerApp"] == "cash-loan-service"

    @pytest.mark.asyncio
    async def test_edge_iface_metrics(self):
        from atticus.tools.topology import TopologyEdgeIfaceMetricsTool

        cap: dict = {}
        tool = TopologyEdgeIfaceMetricsTool(client=_make_mock_client(cap))
        out = json.loads(
            await tool._run(
                serviceId="a",
                callerApp="b",
                start_time_ms=1,
                end_time_ms=2,
                url="/api/foo",
            )
        )

        assert out["ok"] is True
        assert cap["path"] == "/topology/edge/iface-metrics"
        assert cap["params"]["url"] == "/api/foo"

    @pytest.mark.asyncio
    async def test_edge_comp_drill_down_mysql(self):
        from atticus.tools.topology import TopologyEdgeCompDrillDownTool

        cap: dict = {}
        tool = TopologyEdgeCompDrillDownTool(client=_make_mock_client(cap))
        out = json.loads(
            await tool._run(
                serviceId="svc",
                componentId="mysql-a",
                componentKind="mysql",
                start_time_ms=1,
                end_time_ms=2,
            )
        )

        assert out["ok"] is True
        assert cap["path"] == "/topology/edge/comp-drill-down"
        assert cap["params"]["componentKind"] == "mysql"
        assert cap["params"]["role"] is None

    @pytest.mark.asyncio
    async def test_edge_comp_drill_down_kafka_requires_role(self):
        from atticus.tools.topology import TopologyEdgeCompDrillDownTool

        tool = TopologyEdgeCompDrillDownTool(client=_make_mock_client({}))
        out = json.loads(
            await tool._run(
                serviceId="svc",
                componentId="kafka-a",
                componentKind="kafka",
                start_time_ms=1,
                end_time_ms=2,
            )
        )
        assert out["ok"] is False
        assert "role" in out["error"]

    @pytest.mark.asyncio
    async def test_edge_comp_ent_list_kafka(self):
        from atticus.tools.topology import TopologyEdgeCompEntListTool

        cap: dict = {}
        tool = TopologyEdgeCompEntListTool(client=_make_mock_client(cap))
        out = json.loads(
            await tool._run(
                serviceId="svc",
                componentId="kafka-a",
                componentKind="kafka",
                role="producer",
                start_time_ms=1,
                end_time_ms=2,
            )
        )
        assert out["ok"] is True
        assert cap["path"] == "/topology/edge/comp-ent-list"
        assert cap["params"]["role"] == "producer"

    @pytest.mark.asyncio
    async def test_domain_metrics_waf(self):
        from atticus.tools.topology import TopologyDomainMetricsTool

        cap: dict = {}
        tool = TopologyDomainMetricsTool(client=_make_mock_client(cap))
        out = json.loads(
            await tool._run(
                kind="waf",
                domain="example.com",
                url="/",
                region="cn",
                statistics="P99",
                start_time_ms=1,
                end_time_ms=2,
                limit=50,
            )
        )
        assert out["ok"] is True
        assert cap["path"] == "/topology/domain/waf-metrics"
        assert cap["params"] == {
            "domain": "example.com",
            "url": "/",
            "region": "cn",
            "statistics": "P99",
            "startTime": 1,
            "endTime": 2,
            "limit": 50,
        }

    @pytest.mark.asyncio
    async def test_domain_metrics_ddos_defaults_url_to_root(self):
        from atticus.tools.topology import TopologyDomainMetricsTool

        cap: dict = {}
        tool = TopologyDomainMetricsTool(client=_make_mock_client(cap))
        out = json.loads(
            await tool._run(
                kind="ddos",
                domain="example.com",
                url="",
                region="cn",
                statistics="QPS",
                start_time_ms=1,
                end_time_ms=2,
            )
        )
        assert out["ok"] is True
        assert cap["path"] == "/topology/domain/ddos-metrics"
        assert cap["params"]["url"] == "/"

    @pytest.mark.asyncio
    async def test_domain_metrics_invalid_kind(self):
        from atticus.tools.topology import TopologyDomainMetricsTool

        tool = TopologyDomainMetricsTool(client=_make_mock_client({}))
        out = json.loads(
            await tool._run(
                kind="bogus",
                domain="example.com",
                url="/",
                region="cn",
                statistics="QPS",
                start_time_ms=1,
                end_time_ms=2,
            )
        )
        assert out["ok"] is False
        assert "kind" in out["error"]

    @pytest.mark.asyncio
    async def test_ds_metric_summary(self):
        from atticus.tools.topology import TopologyDsMetricSummaryTool

        cap: dict = {}
        tool = TopologyDsMetricSummaryTool(client=_make_mock_client(cap))
        out = json.loads(await tool._run(serviceId="cash-loan-api"))
        assert out["ok"] is True
        assert cap["path"] == "/topology/ds/metric-summary"
        assert cap["params"] == {"serviceId": "cash-loan-api"}

    @pytest.mark.asyncio
    async def test_tool_propagates_client_error(self):
        """When the underlying client raises, tool should surface {ok: false, error}."""
        from atticus.tools.topology import TopologySubgraphTool

        client = TopologyAPIClient(base_url="https://example.com")
        client.get = AsyncMock(side_effect=httpx.HTTPError("boom"))
        tool = TopologySubgraphTool(client=client)

        out = json.loads(await tool._run(serviceId="svc"))
        assert out["ok"] is False
        assert "boom" in out["error"]
