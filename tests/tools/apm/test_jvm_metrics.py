"""Tests for JVM metrics tool."""

import pytest

from atticus.tools.apm.jvm_metrics import (
    APMJvmMetricsInput,
    RhinoJvmMetricsTool,
)


class TestAPMJvmMetricsInput:
    """Tests for APMJvmMetricsInput schema."""

    def test_minimal_input(self):
        """Test creating input with required fields only."""
        input_data = APMJvmMetricsInput(
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            pod="order-service-abc123",
            app_name="test-app",
        )
        assert input_data.start_time_ms == 1704067200000
        assert input_data.pod == "order-service-abc123"
        assert input_data.app_name == "test-app"
        assert input_data.metrics == ["threads"]  # default

    def test_full_input(self):
        """Test creating input with all fields."""
        input_data = APMJvmMetricsInput(
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            app_name="order-service",
            pod="order-service-abc123",
            container="main",
            metrics=["heap"],
            max_concurrency=5,
        )
        assert input_data.app_name == "order-service"
        assert input_data.container == "main"
        assert input_data.metrics == ["heap"]

    def test_multiple_metrics(self):
        """Test input with multiple metrics."""
        input_data = APMJvmMetricsInput(
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            pod="order-service-abc123",
            app_name="test-app",
            metrics=["threads", "heap", "gcCount"],
        )
        assert input_data.metrics == ["threads", "heap", "gcCount"]

    def test_all_metric_types(self):
        """Test all valid metric types."""
        for metric in ["threads", "classes", "heap", "memPool", "gcCount", "gcCost"]:
            input_data = APMJvmMetricsInput(
                start_time_ms=1704067200000,
                end_time_ms=1704153600000,
                pod="test-pod",
                app_name="test-app",
                metrics=[metric],
            )
            assert input_data.metrics == [metric]


class TestRhinoJvmMetricsTool:
    """Tests for RhinoJvmMetricsTool class."""

    def test_tool_initialization(self):
        """Test tool initialization."""
        tool = RhinoJvmMetricsTool()
        assert tool.client is not None
        assert tool.appcenter_client is not None

    def test_as_tool_returns_structured_tool(self):
        """Test as_tool returns StructuredTool."""
        tool = RhinoJvmMetricsTool()
        structured_tool = tool.as_tool()
        assert structured_tool.name == "apm_query_jvm_metrics"
        assert "JVM" in structured_tool.description

    def test_metric_to_type_mapping(self):
        """Test _METRIC_TO_TYPE mapping."""
        assert RhinoJvmMetricsTool._METRIC_TO_TYPE["threads"] == "threads"
        assert RhinoJvmMetricsTool._METRIC_TO_TYPE["heap"] == "heap"
        assert RhinoJvmMetricsTool._METRIC_TO_TYPE["gcCount"] == "gcCount"


class TestDownsamplePoints:
    """Tests for _downsample_points static method."""

    def test_no_downsampling_needed(self):
        """Test no downsampling when points < max_points."""
        points = [{"ts": i, "value": i} for i in range(50)]
        result = RhinoJvmMetricsTool._downsample_points(points, max_points=120)
        assert len(result) == 50

    def test_downsampling_applied(self):
        """Test downsampling when points > max_points."""
        points = [{"ts": i, "value": i} for i in range(241)]
        result = RhinoJvmMetricsTool._downsample_points(points, max_points=120)
        assert len(result) <= 120

    def test_empty_points(self):
        """Test downsampling empty list."""
        result = RhinoJvmMetricsTool._downsample_points([], max_points=120)
        assert result == []


class TestNormalizeMatrix:
    """Tests for _normalize_matrix static method."""

    def test_normalize_empty_body(self):
        """Test normalizing empty body."""
        result = RhinoJvmMetricsTool._normalize_matrix("threads", {})
        assert result == []

    def test_normalize_empty_result(self):
        """Test normalizing body with empty result."""
        result = RhinoJvmMetricsTool._normalize_matrix("threads", {"result": []})
        assert result == []

    def test_normalize_with_data(self):
        """Test normalizing body with data."""
        body = {
            "result": [
                {
                    "metric": {
                        "name": "Thread Count",
                        "unit": "count",
                        "container": "main",
                    },
                    "values": [
                        {"time": 1704067200000, "value": "100"},
                        {"time": 1704067260000, "value": "105"},
                    ],
                }
            ]
        }
        result = RhinoJvmMetricsTool._normalize_matrix("threads", body)
        
        assert len(result) == 1
        assert result[0]["metric"] == "threads"
        assert result[0]["unit"] == "count"
        assert len(result[0]["points"]) == 2

    def test_normalize_handles_invalid_values(self):
        """Test normalizing handles invalid values gracefully."""
        body = {
            "result": [
                {
                    "metric": {"name": "Test"},
                    "values": [
                        {"time": "invalid", "value": "100"},
                        {"time": 1704067200000, "value": "valid_number"},
                    ],
                }
            ]
        }
        result = RhinoJvmMetricsTool._normalize_matrix("threads", body)
        
        # Should skip invalid entries
        assert len(result) == 1
        # Only valid entries should be included
        assert len(result[0]["points"]) == 0  # Both are invalid


class TestRhinoJvmMetricsToolRun:
    """Tests for RhinoJvmMetricsTool._run method."""

    @pytest.fixture
    def tool(self):
        """Create tool for testing."""
        from unittest.mock import MagicMock, AsyncMock
        tool = RhinoJvmMetricsTool()
        tool.appcenter_client = MagicMock()
        tool.appcenter_client.resolve_app_id_exact = AsyncMock(return_value=123)
        return tool

    @pytest.mark.asyncio
    async def test_run_with_valid_params(self, tool):
        """Test _run with valid parameters."""
        import json
        from unittest.mock import AsyncMock, MagicMock

        tool.client = MagicMock()
        tool.client.query_jvm_metric = AsyncMock(return_value={
            "code": 0,
            "result": []
        })

        result = await tool._run(
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            pod="test-pod",
            app_name="test-app",
            metrics=["threads"],
        )

        parsed = json.loads(result)
        assert "meta" in parsed

    @pytest.mark.asyncio
    async def test_run_with_multiple_metrics(self, tool):
        """Test _run with multiple metrics."""
        import json
        from unittest.mock import AsyncMock, MagicMock

        tool.client = MagicMock()
        tool.client.query_jvm_metric = AsyncMock(return_value={
            "code": 0,
            "result": []
        })

        result = await tool._run(
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            pod="test-pod",
            app_name="test-app",
            metrics=["threads", "heap", "gcCount"],
        )

        parsed = json.loads(result)
        assert "meta" in parsed
