"""Tests for the unified pod ranking tool (apm_rank_pods)."""

import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from atticus.tools.apm.pod_rank import (
    APMRankPodsInput,
    APMRankPodsTool,
    _DEFAULT_ORDER_BY,
    _JVM_ORDER_BY,
    _RUNTIME_ORDER_BY,
)


# ---------------------------------------------------------------------------
# Input schema tests
# ---------------------------------------------------------------------------

class TestAPMRankPodsInput:

    def test_runtime_scope(self):
        inp = APMRankPodsInput(
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            app_name="order-service",
            scope="runtime",
        )
        assert inp.scope == "runtime"
        assert inp.order_by is None
        assert inp.order == "desc"
        assert inp.top_n == 10

    def test_jvm_scope(self):
        inp = APMRankPodsInput(
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            app_name="order-service",
            scope="jvm",
            order_by="heapUsage",
            order="asc",
            top_n=20,
        )
        assert inp.scope == "jvm"
        assert inp.order_by == "heapUsage"
        assert inp.order == "asc"
        assert inp.top_n == 20

    def test_all_runtime_order_by_options(self):
        for ob in _RUNTIME_ORDER_BY:
            inp = APMRankPodsInput(
                start_time_ms=0, end_time_ms=1, app_name="a", scope="runtime", order_by=ob,
            )
            assert inp.order_by == ob

    def test_all_jvm_order_by_options(self):
        for ob in _JVM_ORDER_BY:
            inp = APMRankPodsInput(
                start_time_ms=0, end_time_ms=1, app_name="a", scope="jvm", order_by=ob,
            )
            assert inp.order_by == ob


# ---------------------------------------------------------------------------
# Tool instantiation
# ---------------------------------------------------------------------------

class TestAPMRankPodsToolInit:

    def test_default_init(self):
        tool = APMRankPodsTool()
        assert tool.client is not None
        assert tool.appcenter_client is not None

    def test_as_tool_returns_structured_tool(self):
        tool = APMRankPodsTool()
        st = tool.as_tool()
        assert st.name == "apm_rank_pods"
        assert "runtime" in st.description
        assert "jvm" in st.description


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------

class TestParsePercent:

    @pytest.mark.parametrize("val,expected", [
        (None, None),
        (50, 50.0),
        (75.5, 75.5),
        ("85%", 85.0),
        ("42.5", 42.5),
        ("", None),
        ("invalid", None),
        ("  95 % ", 95.0),
    ])
    def test_parse_percent(self, val, expected):
        assert APMRankPodsTool._parse_percent(val) == expected


class TestSafeInt:

    @pytest.mark.parametrize("val,expected", [
        (100, 100),
        (None, None),
        ("invalid", None),
    ])
    def test_safe_int(self, val, expected):
        assert APMRankPodsTool._safe_int(val) == expected


class TestParseDurationSeconds:

    @pytest.mark.parametrize("val,expected", [
        (None, None),
        (100, 100.0),
        (100.5, 100.5),
        ("100ms", 0.1),
        ("100s", 100.0),
        ("-", None),
        ("invalid", None),
        ("  50 ms  ", 0.05),
    ])
    def test_parse_duration(self, val, expected):
        assert APMRankPodsTool._parse_duration_seconds(val) == expected


class TestParseBytes:

    @pytest.mark.parametrize("val,expected", [
        (None, None),
        (1024, 1024),
        (1024.5, 1024),
        ("1024b", 1024),
        ("1kb", 1024),
        ("1mb", 1024**2),
        ("1gb", 1024**3),
        ("-", None),
        ("invalid", None),
    ])
    def test_parse_bytes(self, val, expected):
        assert APMRankPodsTool._parse_bytes(val) == expected


class TestPickCompare:

    def test_runtime_compare(self):
        item = {"comCpuUsage": "50%", "comMemUsage": "60%", "comRestart": 2, "comUnhealthy": 1}
        result = APMRankPodsTool._pick_runtime_compare(item)
        assert result == {"cpu": "50%", "mem": "60%", "restart": 2, "unhealthy": 1}

    def test_runtime_compare_missing(self):
        result = APMRankPodsTool._pick_runtime_compare({})
        assert result == {"cpu": None, "mem": None, "restart": None, "unhealthy": None}

    def test_jvm_compare(self):
        item = {"comGcCount": 100, "comGcCost": "50ms", "comHeapUsage": "80%", "comNonHeapUsed": "256MB"}
        result = APMRankPodsTool._pick_jvm_compare(item)
        assert result == {"gc_count": 100, "gc_cost": "50ms", "heap_usage": "80%", "nonheap_used": "256MB"}

    def test_jvm_compare_missing(self):
        result = APMRankPodsTool._pick_jvm_compare({})
        assert result == {"gc_count": None, "gc_cost": None, "heap_usage": None, "nonheap_used": None}


# ---------------------------------------------------------------------------
# _run tests
# ---------------------------------------------------------------------------

def _make_tool(*, app_id=123, post_json_return=None):
    """Helper to create a tool with mocked clients."""
    tool = APMRankPodsTool()
    tool.appcenter_client = MagicMock()
    tool.appcenter_client.resolve_app_id_exact = AsyncMock(return_value=app_id)
    tool.client = MagicMock()
    tool.client.post_json = AsyncMock(return_value=post_json_return or {})
    return tool


class TestRunInvalidInputs:

    @pytest.mark.asyncio
    async def test_invalid_scope(self):
        tool = _make_tool()
        result = json.loads(await tool._run(
            start_time_ms=0, end_time_ms=1, app_name="svc", scope="all",
        ))
        assert result["ok"] is False
        assert "Invalid scope" in result["error"]

    @pytest.mark.asyncio
    async def test_missing_app_name(self):
        tool = _make_tool()
        result = json.loads(await tool._run(
            start_time_ms=0, end_time_ms=1, app_name="", scope="runtime",
        ))
        assert result["overall"] is None
        assert any("Missing app_name" in e["error"] for e in result["errors"])

    @pytest.mark.asyncio
    async def test_invalid_order_by_falls_back(self):
        tool = _make_tool(post_json_return={
            "status": {"code": 0},
            "body": {"data": [], "total": 0},
        })
        result = json.loads(await tool._run(
            start_time_ms=0, end_time_ms=1, app_name="svc",
            scope="runtime", order_by="gcCount",
        ))
        assert result["meta"]["order_by"] == "cpuUsage"
        assert any("unsupported order_by" in e["error"] for e in result["errors"])

    @pytest.mark.asyncio
    async def test_invalid_order_falls_back(self):
        tool = _make_tool(post_json_return={
            "status": {"code": 0},
            "body": {"data": [], "total": 0},
        })
        result = json.loads(await tool._run(
            start_time_ms=0, end_time_ms=1, app_name="svc",
            scope="runtime", order="up",
        ))
        assert any("unsupported order" in e["error"] for e in result["errors"])


class TestRunAppResolution:

    @pytest.mark.asyncio
    async def test_resolve_app_id_exception(self):
        tool = APMRankPodsTool()
        tool.appcenter_client = MagicMock()
        tool.appcenter_client.resolve_app_id_exact = AsyncMock(side_effect=Exception("boom"))
        result = json.loads(await tool._run(
            start_time_ms=0, end_time_ms=1, app_name="svc", scope="runtime",
        ))
        assert any("resolve_app_id" in e["where"] for e in result["errors"])

    @pytest.mark.asyncio
    async def test_resolve_app_id_not_found(self):
        tool = _make_tool(app_id=None)
        result = json.loads(await tool._run(
            start_time_ms=0, end_time_ms=1, app_name="svc", scope="runtime",
        ))
        assert any("no exact match" in e["error"].lower() for e in result["errors"])


class TestRunRuntimeScope:

    @pytest.mark.asyncio
    async def test_runtime_basic(self):
        tool = _make_tool(post_json_return={
            "status": {"code": 0, "serverResponseTime": 42},
            "body": {
                "total": 3,
                "data": [
                    {
                        "podName": "overall",
                        "cpuUsage": "45%",
                        "memUsage": "60%",
                        "restartCount": 0,
                        "unhealthyCount": 0,
                        "comCpuUsage": "+5%",
                        "comMemUsage": "-2%",
                        "comRestart": 0,
                        "comUnhealthy": 0,
                    },
                    {
                        "podName": "svc-abc-12345",
                        "ip": "10.0.0.1",
                        "phase": "Running",
                        "age": 86400,
                        "ageStr": "1d",
                        "nodeName": "node-1",
                        "cpuUsage": "80%",
                        "memUsage": "70%",
                        "restartCount": 1,
                        "unhealthyCount": 0,
                        "comCpuUsage": "+10%",
                        "comMemUsage": "+5%",
                        "comRestart": 1,
                        "comUnhealthy": 0,
                    },
                ],
            },
        })

        result = json.loads(await tool._run(
            start_time_ms=1000, end_time_ms=2000, app_name="svc", scope="runtime",
        ))

        assert result["meta"]["scope"] == "runtime"
        assert result["meta"]["order_by"] == "cpuUsage"
        assert result["meta"]["total"] == 3
        assert result["overall"]["cpu_usage_pct"] == 45.0
        assert len(result["pods"]) == 1
        pod = result["pods"][0]
        assert pod["pod_name"] == "svc-abc-12345"
        assert pod["cpu_usage_pct"] == 80.0
        assert pod["restart_count"] == 1
        assert "gc_count" not in pod

    @pytest.mark.asyncio
    async def test_runtime_calls_correct_endpoint(self):
        tool = _make_tool(post_json_return={
            "status": {"code": 0},
            "body": {"data": [], "total": 0},
        })
        await tool._run(start_time_ms=0, end_time_ms=1, app_name="svc", scope="runtime")
        tool.client.post_json.assert_called_once()
        call_args = tool.client.post_json.call_args
        assert call_args[0][0] == "/api/apm/query/runtime"


class TestRunJvmScope:

    @pytest.mark.asyncio
    async def test_jvm_basic(self):
        tool = _make_tool(post_json_return={
            "status": {"code": 0, "serverResponseTime": 55},
            "body": {
                "total": 2,
                "data": [
                    {
                        "podName": "overall",
                        "gcCount": 500,
                        "gcCost": "2s",
                        "heapUsage": "512mb",
                        "nonHeapUsed": "128mb",
                        "comGcCount": 100,
                        "comGcCost": "0.5s",
                        "comHeapUsage": "+10%",
                        "comNonHeapUsed": "+5%",
                    },
                    {
                        "podName": "svc-xyz-67890",
                        "ip": "10.0.0.2",
                        "phase": "Running",
                        "age": 172800,
                        "ageStr": "2d",
                        "nodeName": "node-2",
                        "gcCount": 300,
                        "gcCost": "1.5s",
                        "heapUsage": "256mb",
                        "nonHeapUsed": "64mb",
                        "comGcCount": 50,
                        "comGcCost": "0.3s",
                        "comHeapUsage": "+5%",
                        "comNonHeapUsed": "+2%",
                    },
                ],
            },
        })

        result = json.loads(await tool._run(
            start_time_ms=1000, end_time_ms=2000, app_name="svc", scope="jvm",
        ))

        assert result["meta"]["scope"] == "jvm"
        assert result["meta"]["order_by"] == "gcCount"
        assert result["overall"]["gc_count"] == 500
        assert result["overall"]["gc_cost_seconds"] == 2.0
        assert len(result["pods"]) == 1
        pod = result["pods"][0]
        assert pod["pod_name"] == "svc-xyz-67890"
        assert pod["gc_count"] == 300
        assert pod["heap_usage_bytes"] == 256 * 1024**2
        assert "cpu_usage_pct" not in pod

    @pytest.mark.asyncio
    async def test_jvm_calls_correct_endpoint(self):
        tool = _make_tool(post_json_return={
            "status": {"code": 0},
            "body": {"data": [], "total": 0},
        })
        await tool._run(start_time_ms=0, end_time_ms=1, app_name="svc", scope="jvm")
        tool.client.post_json.assert_called_once()
        call_args = tool.client.post_json.call_args
        assert call_args[0][0] == "/api/apm/query/jvm"


class TestRunApiErrors:

    @pytest.mark.asyncio
    async def test_api_exception(self):
        tool = _make_tool()
        tool.client.post_json = AsyncMock(side_effect=Exception("timeout"))
        result = json.loads(await tool._run(
            start_time_ms=0, end_time_ms=1, app_name="svc", scope="runtime",
        ))
        assert any("timeout" in e["error"] for e in result["errors"])

    @pytest.mark.asyncio
    async def test_non_zero_status_code(self):
        tool = _make_tool(post_json_return={
            "status": {"code": 500},
            "body": {"data": [], "total": 0},
        })
        result = json.loads(await tool._run(
            start_time_ms=0, end_time_ms=1, app_name="svc", scope="runtime",
        ))
        assert any("status.code=500" in e["error"] for e in result["errors"])

    @pytest.mark.asyncio
    async def test_unexpected_body_shape(self):
        tool = _make_tool(post_json_return={"status": {"code": 0}, "body": "not a dict"})
        result = json.loads(await tool._run(
            start_time_ms=0, end_time_ms=1, app_name="svc", scope="runtime",
        ))
        assert any("unexpected" in e["error"] for e in result["errors"])

    @pytest.mark.asyncio
    async def test_body_data_not_list(self):
        tool = _make_tool(post_json_return={"status": {"code": 0}, "body": {"data": "nope"}})
        result = json.loads(await tool._run(
            start_time_ms=0, end_time_ms=1, app_name="svc", scope="runtime",
        ))
        assert any("not a list" in e["error"] for e in result["errors"])
