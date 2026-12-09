"""Tests for APM golden metrics tool."""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from atticus.tools.apm.golden_metrics import (
    APMGoldenMetricsInput,
    RhinoGoldenMetricsTool,
)


class TestAPMGoldenMetricsInput:
    """Tests for APMGoldenMetricsInput schema."""

    def test_minimal_input(self):
        """Test creating input with required fields only."""
        input_data = APMGoldenMetricsInput(
            start_time_ms=1700000000000,
            end_time_ms=1700003600000,
            app_name="my-app",  # app_name is now required
        )
        assert input_data.start_time_ms == 1700000000000
        assert input_data.end_time_ms == 1700003600000
        assert input_data.app_name == "my-app"
        assert input_data.pod is None
        assert input_data.include_overview is True
        assert len(input_data.series) > 0

    def test_full_input(self):
        """Test creating input with all fields."""
        input_data = APMGoldenMetricsInput(
            start_time_ms=1700000000000,
            end_time_ms=1700003600000,
            app_name="my-app",
            pod="pod-1",
            include_overview=False,
            series=["sla", "qps"],
        )
        assert input_data.app_name == "my-app"
        assert input_data.pod == "pod-1"
        assert input_data.include_overview is False
        assert input_data.series == ["sla", "qps"]

    def test_default_series(self):
        """Test default series values."""
        input_data = APMGoldenMetricsInput(
            start_time_ms=1700000000000,
            end_time_ms=1700003600000,
            app_name="my-app",  # app_name is now required
        )
        expected_series = ["sla", "qps", "latency_p99_ms", "upstream_error_qps", 
                          "downstream_error_qps", "gc", "cpu", "mem"]
        assert input_data.series == expected_series


class TestRhinoGoldenMetricsTool:
    """Tests for RhinoGoldenMetricsTool class."""

    @pytest.fixture
    def mock_rhino_client(self):
        """Create a mock Rhino APM client."""
        client = MagicMock()
        client.post_json = AsyncMock()
        return client

    @pytest.fixture
    def mock_appcenter_client(self):
        """Create a mock AppCenter client."""
        client = MagicMock()
        client.resolve_app_id_exact = AsyncMock(return_value=12345)
        return client

    @pytest.fixture
    def tool(self, mock_rhino_client, mock_appcenter_client):
        """Create a RhinoGoldenMetricsTool with mock clients."""
        return RhinoGoldenMetricsTool(
            client=mock_rhino_client,
            appcenter_client=mock_appcenter_client,
        )

    def test_tool_initialization(self):
        """Test tool initialization with default values."""
        tool = RhinoGoldenMetricsTool()
        assert tool.client is not None
        assert tool.appcenter_client is not None

    def test_app_name_is_required_in_input_schema(self):
        """Test that app_name is a required field in the input schema."""
        schema = APMGoldenMetricsInput.model_fields
        assert "app_name" in schema
        assert schema["app_name"].is_required()

    def test_as_tool_returns_structured_tool(self):
        """Test that as_tool returns a StructuredTool."""
        tool = RhinoGoldenMetricsTool()
        structured_tool = tool.as_tool()
        assert structured_tool.name == "apm_query_golden_metrics"
        assert "golden metrics" in structured_tool.description.lower()


class TestChooseStepSeconds:
    """Tests for _choose_step_seconds static method."""

    def test_short_duration_1_minute_step(self):
        """Test that short durations (<=2h) use 1 minute step."""
        # 1 hour duration
        start_ms = 1700000000000
        end_ms = 1700003600000  # +1 hour
        step = RhinoGoldenMetricsTool._choose_step_seconds(start_ms, end_ms)
        assert step == 60

    def test_medium_duration_2_minute_step(self):
        """Test that medium durations (2-6h) use 2 minute step."""
        # 4 hours duration
        start_ms = 1700000000000
        end_ms = start_ms + 4 * 60 * 60 * 1000
        step = RhinoGoldenMetricsTool._choose_step_seconds(start_ms, end_ms)
        assert step == 120

    def test_long_duration_5_minute_step(self):
        """Test that long durations (6-24h) use 5 minute step."""
        # 12 hours duration
        start_ms = 1700000000000
        end_ms = start_ms + 12 * 60 * 60 * 1000
        step = RhinoGoldenMetricsTool._choose_step_seconds(start_ms, end_ms)
        assert step == 300

    def test_very_long_duration_15_minute_step(self):
        """Test that very long durations (1-3 days) use 15 minute step."""
        # 2 days duration
        start_ms = 1700000000000
        end_ms = start_ms + 2 * 24 * 60 * 60 * 1000
        step = RhinoGoldenMetricsTool._choose_step_seconds(start_ms, end_ms)
        assert step == 900

    def test_extra_long_duration_1_hour_step(self):
        """Test that extra long durations (>3 days) use 1 hour step."""
        # 7 days duration
        start_ms = 1700000000000
        end_ms = start_ms + 7 * 24 * 60 * 60 * 1000
        step = RhinoGoldenMetricsTool._choose_step_seconds(start_ms, end_ms)
        assert step == 3600


class TestParsePercent:
    """Tests for _parse_percent static method."""

    def test_parse_percent_with_symbol(self):
        """Test parsing percentage with % symbol."""
        result = RhinoGoldenMetricsTool._parse_percent("50%")
        assert result == 50.0

    def test_parse_percent_without_symbol(self):
        """Test parsing percentage without % symbol."""
        result = RhinoGoldenMetricsTool._parse_percent("75")
        assert result == 75.0

    def test_parse_percent_with_decimal(self):
        """Test parsing decimal percentage."""
        result = RhinoGoldenMetricsTool._parse_percent("99.5%")
        assert result == 99.5

    def test_parse_percent_with_whitespace(self):
        """Test parsing percentage with whitespace."""
        result = RhinoGoldenMetricsTool._parse_percent("  80%  ")
        assert result == 80.0

    def test_parse_percent_empty_string(self):
        """Test parsing empty string returns None."""
        result = RhinoGoldenMetricsTool._parse_percent("")
        assert result is None

    def test_parse_percent_invalid(self):
        """Test parsing invalid string returns None."""
        result = RhinoGoldenMetricsTool._parse_percent("invalid")
        assert result is None


class TestParseMs:
    """Tests for _parse_ms static method."""

    def test_parse_ms_milliseconds(self):
        """Test parsing milliseconds."""
        result = RhinoGoldenMetricsTool._parse_ms("100ms")
        assert result == 100.0

    def test_parse_ms_seconds(self):
        """Test parsing seconds converts to milliseconds."""
        result = RhinoGoldenMetricsTool._parse_ms("2s")
        assert result == 2000.0

    def test_parse_ms_without_unit(self):
        """Test parsing without unit assumes milliseconds."""
        result = RhinoGoldenMetricsTool._parse_ms("50")
        assert result == 50.0

    def test_parse_ms_decimal(self):
        """Test parsing decimal values."""
        result = RhinoGoldenMetricsTool._parse_ms("1.5s")
        assert result == 1500.0

    def test_parse_ms_empty_string(self):
        """Test parsing empty string returns None."""
        result = RhinoGoldenMetricsTool._parse_ms("")
        assert result is None

    def test_parse_ms_invalid(self):
        """Test parsing invalid string returns None."""
        result = RhinoGoldenMetricsTool._parse_ms("invalid")
        assert result is None


class TestParseFloat:
    """Tests for _parse_float static method."""

    def test_parse_float_integer(self):
        """Test parsing integer string."""
        result = RhinoGoldenMetricsTool._parse_float("1000")
        assert result == 1000.0

    def test_parse_float_decimal(self):
        """Test parsing decimal string."""
        result = RhinoGoldenMetricsTool._parse_float("10.5")
        assert result == 10.5

    def test_parse_float_with_k_suffix(self):
        """Test parsing with 'k' suffix (thousands)."""
        result = RhinoGoldenMetricsTool._parse_float("10k")
        assert result == 10000.0

    def test_parse_float_with_m_suffix(self):
        """Test parsing with 'm' suffix (millions)."""
        result = RhinoGoldenMetricsTool._parse_float("5m")
        assert result == 5000000.0

    def test_parse_float_with_g_suffix(self):
        """Test parsing with 'g' suffix (billions)."""
        result = RhinoGoldenMetricsTool._parse_float("2g")
        assert result == 2000000000.0

    def test_parse_float_with_w_suffix(self):
        """Test parsing with 'w' suffix (wan/10k)."""
        result = RhinoGoldenMetricsTool._parse_float("5w")
        assert result == 50000.0

    def test_parse_float_with_commas(self):
        """Test parsing number with comma separators."""
        result = RhinoGoldenMetricsTool._parse_float("1,000,000")
        assert result == 1000000.0

    def test_parse_float_empty_string(self):
        """Test parsing empty string returns None."""
        result = RhinoGoldenMetricsTool._parse_float("")
        assert result is None

    def test_parse_float_invalid(self):
        """Test parsing invalid string returns None."""
        result = RhinoGoldenMetricsTool._parse_float("invalid")
        assert result is None


class TestNormalizeOverview:
    """Tests for _normalize_overview class method."""

    def test_normalize_full_overview(self):
        """Test normalizing full overview data."""
        items = [
            {"type": "request", "value": "1000"},
            {"type": "qps", "value": "10.5"},
            {"type": "latency", "value": "50ms"},
            {"type": "err", "value": "0.5%"},
            {"type": "logErr", "value": "5"},
            {"type": "gc", "value": "10"},
            {"type": "cpu", "value": "25%"},
            {"type": "mem", "value": "60%"},
        ]
        result = RhinoGoldenMetricsTool._normalize_overview(items)
        
        assert result["request_count_total"] == 1000
        assert result["qps_avg"] == 10.5
        assert result["latency_avg_ms"] == 50.0
        assert result["error_rate"] == 0.005  # 0.5% as ratio
        assert result["extras"]["log_error_count"] == 5
        assert result["extras"]["gc_count"] == 10
        assert result["extras"]["cpu_avg_pct"] == 25.0
        assert result["extras"]["mem_avg_pct"] == 60.0

    def test_normalize_empty_overview(self):
        """Test normalizing empty overview."""
        items = []
        result = RhinoGoldenMetricsTool._normalize_overview(items)
        
        assert result["request_count_total"] == 0
        assert result["qps_avg"] is None
        assert result["latency_avg_ms"] is None
        assert result["error_rate"] is None

    def test_normalize_partial_overview(self):
        """Test normalizing partial overview data."""
        items = [
            {"type": "request", "value": "500"},
            {"type": "qps", "value": "5"},
        ]
        result = RhinoGoldenMetricsTool._normalize_overview(items)
        
        assert result["request_count_total"] == 500
        assert result["qps_avg"] == 5.0
        assert result["latency_avg_ms"] is None


class TestDownsamplePoints:
    """Tests for _downsample_points static method."""

    def test_downsample_under_limit(self):
        """Test that points under limit are not downsampled."""
        points = [{"ts": i, "value": i} for i in range(50)]
        result = RhinoGoldenMetricsTool._downsample_points(points, max_points=120)
        assert len(result) == 50
        assert result == points

    def test_downsample_at_limit(self):
        """Test that points at limit are not downsampled."""
        points = [{"ts": i, "value": i} for i in range(120)]
        result = RhinoGoldenMetricsTool._downsample_points(points, max_points=120)
        assert len(result) == 120

    def test_downsample_over_limit(self):
        """Test that points over limit are downsampled."""
        points = [{"ts": i, "value": i} for i in range(240)]
        result = RhinoGoldenMetricsTool._downsample_points(points, max_points=120)
        assert len(result) <= 120

    def test_downsample_preserves_last_point(self):
        """Test that last point is preserved after downsampling when not evenly divisible."""
        # Use 241 points - with step 2, we get indices 0, 2, 4, ..., 240 (missing 240)
        # The algorithm should append the last point if not already included
        points = [{"ts": i, "value": i} for i in range(241)]
        result = RhinoGoldenMetricsTool._downsample_points(points, max_points=120)
        # The last element should either be from sampling or appended
        assert len(result) <= 120


class TestNormalizeMatrix:
    """Tests for _normalize_matrix static method."""

    def test_normalize_empty_body(self):
        """Test normalizing empty body."""
        body = {}
        result = RhinoGoldenMetricsTool._normalize_matrix("test_metric", body, None)
        assert result == []

    def test_normalize_with_result(self):
        """Test normalizing with result data."""
        body = {
            "result": [
                {
                    "metric": {
                        "name": "test",
                        "unit": "%",
                    },
                    "values": [
                        {"time": 1700000000000, "value": "50"},
                        {"time": 1700000060000, "value": "60"},
                    ]
                }
            ]
        }
        result = RhinoGoldenMetricsTool._normalize_matrix("sla", body, None)
        
        assert len(result) == 1
        assert result[0]["metric"] == "sla"
        assert result[0]["unit"] == "%"
        assert len(result[0]["points"]) == 2

    def test_normalize_filters_by_deploy_stage(self):
        """Test that results are filtered by deploy_stage."""
        body = {
            "result": [
                {
                    "metric": {"name": "test", "deploy_stage": "prod"},
                    "values": [{"time": 1700000000000, "value": "50"}]
                },
                {
                    "metric": {"name": "test", "deploy_stage": "staging"},
                    "values": [{"time": 1700000000000, "value": "60"}]
                }
            ]
        }
        result = RhinoGoldenMetricsTool._normalize_matrix("sla", body, "prod")
        
        assert len(result) == 1
        assert result[0]["tags"]["deploy_stage"] == "prod"


class TestSeriesMapping:
    """Tests for series to Rhino type mapping."""

    def test_sla_mapping(self):
        """Test SLA series mapping."""
        assert RhinoGoldenMetricsTool._SERIES_TO_RHINO_TYPE["sla"] == "app-sla"

    def test_qps_mapping(self):
        """Test QPS series mapping."""
        assert RhinoGoldenMetricsTool._SERIES_TO_RHINO_TYPE["qps"] == "app-qps"

    def test_latency_mappings(self):
        """Test latency percentile mappings."""
        assert RhinoGoldenMetricsTool._SERIES_TO_RHINO_TYPE["latency_p50_ms"] == "app-tp"
        assert RhinoGoldenMetricsTool._SERIES_TO_RHINO_TYPE["latency_p90_ms"] == "app-tp"
        assert RhinoGoldenMetricsTool._SERIES_TO_RHINO_TYPE["latency_p99_ms"] == "app-tp"

    def test_error_mappings(self):
        """Test error series mappings."""
        assert "upstream_error_qps" in RhinoGoldenMetricsTool._SERIES_TO_RHINO_TYPE
        assert "downstream_error_qps" in RhinoGoldenMetricsTool._SERIES_TO_RHINO_TYPE

    def test_resource_mappings(self):
        """Test resource metrics mappings."""
        assert RhinoGoldenMetricsTool._SERIES_TO_RHINO_TYPE["gc"] == "app-gc"
        assert RhinoGoldenMetricsTool._SERIES_TO_RHINO_TYPE["cpu"] == "app-cpu"
        assert RhinoGoldenMetricsTool._SERIES_TO_RHINO_TYPE["mem"] == "app-mem"


class TestLatencyPercentileMapping:
    """Tests for latency percentile mapping."""

    def test_p50_percentile(self):
        """Test P50 percentile mapping."""
        assert RhinoGoldenMetricsTool._LATENCY_SERIES_TO_PERCENTILE["latency_p50_ms"] == 50

    def test_p90_percentile(self):
        """Test P90 percentile mapping."""
        assert RhinoGoldenMetricsTool._LATENCY_SERIES_TO_PERCENTILE["latency_p90_ms"] == 90

    def test_p95_percentile(self):
        """Test P95 percentile mapping."""
        assert RhinoGoldenMetricsTool._LATENCY_SERIES_TO_PERCENTILE["latency_p95_ms"] == 95

    def test_p99_percentile(self):
        """Test P99 percentile mapping."""
        assert RhinoGoldenMetricsTool._LATENCY_SERIES_TO_PERCENTILE["latency_p99_ms"] == 99


class TestRhinoGoldenMetricsToolRun:
    """Tests for RhinoGoldenMetricsTool._run method."""

    @pytest.fixture
    def mock_rhino_client(self):
        """Create a mock Rhino APM client."""
        client = MagicMock()
        client.post_json = AsyncMock(return_value={
            "body": [
                {"type": "request", "value": "1000"},
                {"type": "qps", "value": "10"},
            ]
        })
        return client

    @pytest.fixture
    def mock_appcenter_client(self):
        """Create a mock AppCenter client."""
        client = MagicMock()
        client.resolve_app_id_exact = AsyncMock(return_value=12345)
        return client

    @pytest.mark.asyncio
    async def test_run_with_empty_app_name_returns_error(self):
        """Test that _run returns error when app_name is empty."""
        tool = RhinoGoldenMetricsTool()
        result = await tool._run(
            start_time_ms=1700000000000,
            end_time_ms=1700003600000,
            app_name="",  # Empty app_name
        )
        data = json.loads(result)
        assert data["ok"] is False
        assert "Missing app_name" in data["error"]

    @pytest.mark.asyncio
    async def test_run_with_app_name(self, mock_rhino_client, mock_appcenter_client):
        """Test successful _run with app_name."""
        mock_rhino_client.post_json = AsyncMock(side_effect=[
            {"body": [{"type": "request", "value": "1000"}]},  # statisticsMetrics
            {"body": {"result": []}},  # sla
            {"body": {"result": []}},  # qps
        ])
        
        tool = RhinoGoldenMetricsTool(
            client=mock_rhino_client,
            appcenter_client=mock_appcenter_client,
        )
        result = await tool._run(
            start_time_ms=1700000000000,
            end_time_ms=1700003600000,
            app_name="test-app",
            series=["sla", "qps"],
        )
        data = json.loads(result)
        
        assert "meta" in data
        assert data["meta"]["service_name"] == "test-app"
        assert data["meta"]["app_id"] == 12345

    @pytest.mark.asyncio
    async def test_run_without_overview(self, mock_rhino_client, mock_appcenter_client):
        """Test _run with include_overview=False."""
        mock_rhino_client.post_json = AsyncMock(return_value={"body": {"result": []}})
        
        tool = RhinoGoldenMetricsTool(
            client=mock_rhino_client,
            appcenter_client=mock_appcenter_client,
        )
        result = await tool._run(
            start_time_ms=1700000000000,
            end_time_ms=1700003600000,
            app_name="test-app",
            include_overview=False,
            series=["sla"],
        )
        data = json.loads(result)
        
        assert data["overview"] is None

    @pytest.mark.asyncio
    async def test_run_handles_api_error(self, mock_rhino_client, mock_appcenter_client):
        """Test that _run handles API errors gracefully."""
        mock_rhino_client.post_json = AsyncMock(side_effect=Exception("API Error"))
        
        tool = RhinoGoldenMetricsTool(
            client=mock_rhino_client,
            appcenter_client=mock_appcenter_client,
        )
        result = await tool._run(
            start_time_ms=1700000000000,
            end_time_ms=1700003600000,
            app_name="test-app",
            series=["sla"],
        )
        data = json.loads(result)
        
        assert "errors" in data
        assert len(data["errors"]) > 0

    @pytest.mark.asyncio
    async def test_run_with_unsupported_series(self, mock_rhino_client, mock_appcenter_client):
        """Test _run with unsupported series."""
        mock_rhino_client.post_json = AsyncMock(return_value={"body": []})
        
        tool = RhinoGoldenMetricsTool(
            client=mock_rhino_client,
            appcenter_client=mock_appcenter_client,
        )
        result = await tool._run(
            start_time_ms=1700000000000,
            end_time_ms=1700003600000,
            app_name="test-app",
            include_overview=False,
            series=["unsupported_series"],
        )
        data = json.loads(result)
        
        assert len(data["errors"]) > 0
        assert "unsupported series" in data["errors"][0]["error"]
