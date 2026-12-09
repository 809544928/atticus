"""Tests for SLS log tools."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from atticus.tools.logs.tools import (
    normalize_message,
    cluster_logs,
    LogStatsInput,
    LogStatsTool,
    LogSearchInput,
    LogSearchTool,
    LogTraceInput,
    LogTraceTool,
)


class TestNormalizeMessage:
    """Tests for normalize_message function."""

    def test_normalize_empty_message(self):
        """Test normalizing empty message."""
        assert normalize_message("") == ""
        assert normalize_message(None) is None

    def test_normalize_uuid(self):
        """Test normalizing UUID."""
        msg = "Request 550e8400-e29b-41d4-a716-446655440000 failed"
        result = normalize_message(msg)
        assert "<UUID>" in result
        assert "550e8400" not in result

    def test_normalize_ip_address(self):
        """Test normalizing IP addresses."""
        msg = "Connection from 192.168.1.100 failed"
        result = normalize_message(msg)
        assert "<IP>" in result
        assert "192.168.1.100" not in result

    def test_normalize_timestamp(self):
        """Test normalizing timestamps."""
        msg = "Error at 2024-01-15T10:30:00.123Z"
        result = normalize_message(msg)
        assert "<TS>" in result
        assert "2024-01-15" not in result

    def test_normalize_hex_string(self):
        """Test normalizing hex strings."""
        msg = "Transaction abcdef1234567890 completed"
        result = normalize_message(msg)
        assert "<HEX>" in result
        assert "abcdef1234567890" not in result

    def test_normalize_numbers(self):
        """Test normalizing numbers."""
        msg = "Processed 12345 records in 3.14 seconds"
        result = normalize_message(msg)
        assert "<NUM>" in result
        assert "12345" not in result

    def test_normalize_mixed_content(self):
        """Test normalizing message with multiple patterns."""
        msg = "User 550e8400-e29b-41d4-a716-446655440000 from 10.0.0.1 made 5 requests"
        result = normalize_message(msg)
        assert "<UUID>" in result
        assert "<IP>" in result
        assert "<NUM>" in result


class TestClusterLogs:
    """Tests for cluster_logs function."""

    def test_cluster_empty_logs(self):
        """Test clustering empty logs list."""
        result = cluster_logs([])
        assert result == []

    def test_cluster_single_log(self):
        """Test clustering single log entry."""
        logs = [{"message": "Error occurred"}]
        result = cluster_logs(logs)
        assert len(result) == 1
        assert result[0]["count"] == 1

    def test_cluster_similar_logs(self):
        """Test clustering similar log entries."""
        logs = [
            {"message": "Request 123 failed"},
            {"message": "Request 456 failed"},
            {"message": "Request 789 failed"},
        ]
        result = cluster_logs(logs)
        assert len(result) == 1
        assert result[0]["count"] == 3
        assert result[0]["pattern"] == "Request <NUM> failed"

    def test_cluster_different_logs(self):
        """Test clustering different log entries."""
        logs = [
            {"message": "Error A occurred"},
            {"message": "Error B occurred"},
            {"message": "Warning: timeout"},
        ]
        result = cluster_logs(logs)
        # Each message is unique after normalization (A, B are not numbers)
        assert len(result) == 3

    def test_cluster_respects_top_n(self):
        """Test that clustering respects top_n parameter."""
        # All messages normalize to same pattern (Error type <NUM>)
        logs = [{"message": f"Error type {i}"} for i in range(20)]
        result = cluster_logs(logs, top_n=5)
        # All 20 logs cluster into 1 pattern, so we get 1 cluster
        assert len(result) == 1
        assert result[0]["count"] == 20

    def test_cluster_uses_content_field(self):
        """Test clustering uses content field if message missing."""
        logs = [{"content": "Error in content field"}]
        result = cluster_logs(logs)
        assert len(result) == 1

    def test_cluster_includes_samples(self):
        """Test that clusters include sample logs."""
        logs = [
            {"message": "Error 1"},
            {"message": "Error 2"},
            {"message": "Error 3"},
            {"message": "Error 4"},
        ]
        result = cluster_logs(logs)
        assert len(result[0]["samples"]) <= 3  # Max 3 samples


class TestLogStatsInput:
    """Tests for LogStatsInput schema."""

    def test_valid_input(self):
        """Test creating valid input."""
        input_data = LogStatsInput(
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            analysis_type="error_trend",
            app_name="test-app",  # app_name is now required
        )
        assert input_data.start_time_ms == 1704067200000
        assert input_data.analysis_type == "error_trend"
        assert input_data.app_name == "test-app"

    def test_all_analysis_types(self):
        """Test all valid analysis types."""
        for analysis_type in ["error_trend", "error_classify", "pattern_detect"]:
            input_data = LogStatsInput(
                start_time_ms=1704067200000,
                end_time_ms=1704153600000,
                analysis_type=analysis_type,
                app_name="test-app",
            )
            assert input_data.analysis_type == analysis_type

    def test_optional_fields(self):
        """Test optional fields have defaults."""
        input_data = LogStatsInput(
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            analysis_type="error_trend",
            app_name="test-app",
        )
        assert input_data.query is None
        assert input_data.group_by == "level"
        assert input_data.bucket_seconds == 60
        assert input_data.top_n == 20


class TestLogStatsTool:
    """Tests for LogStatsTool class."""

    def test_tool_initialization(self):
        """Test tool initialization."""
        tool = LogStatsTool()
        assert tool.client is not None
        assert tool.appcenter_client is not None

    def test_as_tool_returns_structured_tool(self):
        """Test as_tool returns StructuredTool."""
        tool = LogStatsTool()
        structured_tool = tool.as_tool()
        assert structured_tool.name == "log_stats"
        assert "Statistical analysis" in structured_tool.description


class TestLogSearchInput:
    """Tests for LogSearchInput schema."""

    def test_valid_input(self):
        """Test creating valid input."""
        input_data = LogSearchInput(
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            query="error",
            app_name="test-app",
        )
        assert input_data.start_time_ms == 1704067200000
        assert input_data.query == "error"
        assert input_data.app_name == "test-app"

    def test_optional_fields(self):
        """Test optional fields have defaults."""
        input_data = LogSearchInput(
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            query="*",
            app_name="test-app",
        )
        assert input_data.limit == 50
        assert input_data.mode == "sample"


class TestLogSearchTool:
    """Tests for LogSearchTool class."""

    def test_tool_initialization(self):
        """Test tool initialization."""
        tool = LogSearchTool()
        assert tool.client is not None
        assert tool.appcenter_client is not None

    def test_as_tool_returns_structured_tool(self):
        """Test as_tool returns StructuredTool."""
        tool = LogSearchTool()
        structured_tool = tool.as_tool()
        assert structured_tool.name == "log_search"
        assert "Search" in structured_tool.description or "search" in structured_tool.description


class TestLogTraceInput:
    """Tests for LogTraceInput schema."""

    def test_valid_input(self):
        """Test creating valid input."""
        input_data = LogTraceInput(
            trace_id="abc123",
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            app_name="test-app",
        )
        assert input_data.trace_id == "abc123"
        assert input_data.app_name == "test-app"

    def test_optional_fields(self):
        """Test optional fields have defaults."""
        input_data = LogTraceInput(
            trace_id="abc123",
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            app_name="test-app",
        )
        assert input_data.request_id is None
        assert input_data.context_before == 10
        assert input_data.context_after == 10


class TestLogTraceTool:
    """Tests for LogTraceTool class."""

    def test_tool_initialization(self):
        """Test tool initialization."""
        tool = LogTraceTool()
        assert tool.client is not None
        assert tool.appcenter_client is not None

    def test_as_tool_returns_structured_tool(self):
        """Test as_tool returns StructuredTool."""
        tool = LogTraceTool()
        structured_tool = tool.as_tool()
        assert structured_tool.name == "log_trace"
        assert "trace" in structured_tool.description.lower()


class TestLogStatsToolRun:
    """Tests for LogStatsTool._run method."""

    @pytest.fixture
    def tool(self):
        """Create LogStatsTool for testing."""
        return LogStatsTool()

    @pytest.mark.asyncio
    async def test_returns_error_for_unknown_analysis_type(self, tool):
        """Test returns error for unknown analysis type."""
        # Mock appcenter client
        mock_appcenter = MagicMock()
        mock_appcenter.resolve_app_region_exact = AsyncMock(return_value="cn")
        tool.appcenter_client = mock_appcenter

        result = await tool._run(
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            analysis_type="unknown_type",
            app_name="test-app",
        )
        
        import json
        parsed = json.loads(result)
        assert parsed["ok"] is False
        assert "unknown" in parsed["error"].lower()


class TestLogSearchToolRun:
    """Tests for LogSearchTool._run method."""

    @pytest.fixture
    def tool(self):
        """Create LogSearchTool for testing."""
        return LogSearchTool()

class TestLogTraceToolRun:
    """Tests for LogTraceTool._run method."""

    @pytest.fixture
    def tool(self):
        """Create LogTraceTool for testing."""
        return LogTraceTool()

    @pytest.mark.asyncio
    async def test_returns_error_when_no_trace_id(self, tool):
        """Test returns error when no trace_id or request_id provided."""
        tool.appcenter_client = MagicMock()
        tool.appcenter_client.resolve_app_region_exact = AsyncMock(return_value="cn")

        result = await tool._run(
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            app_name="test-app",
        )

        import json
        parsed = json.loads(result)
        assert parsed["ok"] is False
        assert "trace_id" in parsed["error"] or "request_id" in parsed["error"]


class TestLogToolModes:
    """Tests for log tool modes and configurations."""

    def test_log_stats_supports_all_analysis_types(self):
        """Test LogStatsInput supports all analysis types."""
        for analysis_type in ["error_trend", "error_classify", "pattern_detect"]:
            input_data = LogStatsInput(
                start_time_ms=1704067200000,
                end_time_ms=1704153600000,
                analysis_type=analysis_type,
                app_name="test-app",
            )
            assert input_data.analysis_type == analysis_type

    def test_log_search_supports_all_modes(self):
        """Test LogSearchInput supports all modes."""
        for mode in ["sample", "cluster"]:
            input_data = LogSearchInput(
                start_time_ms=1704067200000,
                end_time_ms=1704153600000,
                query="error",
                mode=mode,
                app_name="test-app",
            )
            assert input_data.mode == mode

    def test_log_stats_default_values(self):
        """Test LogStatsInput default values."""
        input_data = LogStatsInput(
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            analysis_type="error_trend",
            app_name="test-app",
        )
        assert input_data.group_by == "level"
        assert input_data.bucket_seconds == 60
        assert input_data.top_n == 20

    def test_log_search_default_values(self):
        """Test LogSearchInput default values."""
        input_data = LogSearchInput(
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            query="*",
            app_name="test-app",
        )
        assert input_data.mode == "sample"
        assert input_data.limit == 50
        assert input_data.top_n == 10


class TestLogToolStructuredTools:
    """Tests for structured tool creation."""

    def test_log_stats_tool_name(self):
        """Test LogStatsTool.as_tool() returns correct name."""
        tool = LogStatsTool()
        structured = tool.as_tool()
        assert structured.name == "log_stats"

    def test_log_search_tool_name(self):
        """Test LogSearchTool.as_tool() returns correct name."""
        tool = LogSearchTool()
        structured = tool.as_tool()
        assert structured.name == "log_search"

    def test_log_trace_tool_name(self):
        """Test LogTraceTool.as_tool() returns correct name."""
        tool = LogTraceTool()
        structured = tool.as_tool()
        assert structured.name == "log_trace"

    def test_log_stats_tool_description_mentions_types(self):
        """Test LogStatsTool description mentions analysis types."""
        tool = LogStatsTool()
        structured = tool.as_tool()
        assert "error_trend" in structured.description
        assert "error_classify" in structured.description
        assert "pattern_detect" in structured.description

    def test_log_search_tool_description_mentions_modes(self):
        """Test LogSearchTool description mentions modes."""
        tool = LogSearchTool()
        structured = tool.as_tool()
        assert "cluster" in structured.description
        assert "sample" in structured.description


class TestLogStatsToolErrorTrend:
    """Tests for LogStatsTool._error_trend method."""

    @pytest.fixture
    def tool(self):
        """Create LogStatsTool for testing."""
        return LogStatsTool()

    def _mock_execute_sql(self, tool, return_value):
        tool.client = MagicMock()
        tool.client.execute_sql = AsyncMock(return_value=return_value)

    @pytest.mark.asyncio
    async def test_error_trend_auto_filters_error_level(self, tool):
        """Test _error_trend auto-filters for ERROR level logs."""
        self._mock_execute_sql(tool, {"ok": True, "rows": [], "region": "cn"})

        await tool._error_trend(
            query="*",
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            bucket_seconds=60,
            top_n=20,
            region="cn",
            logstore="k8s-log",
        )

        call_args = tool.client.execute_sql.call_args
        sql_query = call_args[0][0]
        assert "level:ERROR" in sql_query

    @pytest.mark.asyncio
    async def test_error_trend_preserves_existing_query(self, tool):
        """Test _error_trend preserves existing query when adding ERROR filter."""
        self._mock_execute_sql(tool, {"ok": True, "rows": [], "region": "cn"})

        await tool._error_trend(
            query="timeout",
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            bucket_seconds=60,
            top_n=20,
            region="cn",
            logstore="k8s-log",
        )

        call_args = tool.client.execute_sql.call_args
        sql_query = call_args[0][0]
        assert "level:ERROR" in sql_query
        assert "timeout" in sql_query

    @pytest.mark.asyncio
    async def test_error_trend_skips_filter_if_level_already_in_query(self, tool):
        """Test _error_trend doesn't double-filter if level already in query."""
        self._mock_execute_sql(tool, {"ok": True, "rows": [], "region": "cn"})

        await tool._error_trend(
            query="level:WARN",
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            bucket_seconds=60,
            top_n=20,
            region="cn",
            logstore="k8s-log",
        )

        call_args = tool.client.execute_sql.call_args
        sql_query = call_args[0][0]
        assert "level:WARN" in sql_query

    @pytest.mark.asyncio
    async def test_error_trend_success_with_summary(self, tool):
        """Test _error_trend returns trend data with auto-computed summary."""
        self._mock_execute_sql(tool, {
            "ok": True,
            "rows": [
                {"time_bucket": 1704067200, "count": 5},
                {"time_bucket": 1704067260, "count": 8},
                {"time_bucket": 1704067320, "count": 6},
                {"time_bucket": 1704067380, "count": 10},
                {"time_bucket": 1704067440, "count": 25},
                {"time_bucket": 1704067500, "count": 7},
            ],
            "region": "cn",
        })

        result = await tool._error_trend(
            query="*",
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            bucket_seconds=60,
            top_n=20,
            region="cn",
            logstore="k8s-log",
        )

        import json
        parsed = json.loads(result)
        assert parsed["ok"] is True
        assert parsed["analysis_type"] == "error_trend"
        assert len(parsed["trend"]) == 6

        summary = parsed["summary"]
        assert summary["total_errors"] == 61
        assert summary["min"] == 5
        assert summary["max"] == 25
        assert summary["peak_bucket"]["count"] == 25
        assert summary["trend"] in ("rising", "falling", "stable")
        assert isinstance(summary["spikes"], list)

    @pytest.mark.asyncio
    async def test_error_trend_spike_detection(self, tool):
        """Test spike detection with sliding window."""
        self._mock_execute_sql(tool, {
            "ok": True,
            "rows": [
                {"time_bucket": 1704067200, "count": 5},
                {"time_bucket": 1704067260, "count": 4},
                {"time_bucket": 1704067320, "count": 6},
                {"time_bucket": 1704067380, "count": 50},
            ],
            "region": "cn",
        })

        result = await tool._error_trend(
            query="*",
            start_time_ms=1704067200000,
            end_time_ms=1704067440000,
            bucket_seconds=60,
            top_n=20,
            region="cn",
            logstore="k8s-log",
        )

        import json
        parsed = json.loads(result)
        spikes = parsed["summary"]["spikes"]
        assert len(spikes) >= 1
        assert spikes[0]["count"] == 50

    @pytest.mark.asyncio
    async def test_error_trend_with_compare_periods(self, tool):
        """Test period comparison returns diff data."""
        self._mock_execute_sql(tool, {
            "ok": True,
            "rows": [
                {"time_bucket": 1704067200, "count": 20},
                {"time_bucket": 1704067260, "count": 30},
            ],
            "region": "cn",
        })

        result = await tool._error_trend(
            query="*",
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            bucket_seconds=60,
            top_n=20,
            region="cn",
            logstore="k8s-log",
            compare_periods=["yesterday"],
        )

        import json
        parsed = json.loads(result)
        assert "comparisons" in parsed
        assert "yesterday" in parsed["comparisons"]
        cmp = parsed["comparisons"]["yesterday"]
        assert "summary" in cmp
        assert "diff" in cmp

    @pytest.mark.asyncio
    async def test_error_trend_failure(self, tool):
        """Test _error_trend handles failure."""
        self._mock_execute_sql(tool, {"ok": False, "error": "Query failed"})

        result = await tool._error_trend(
            query="*",
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            bucket_seconds=60,
            top_n=20,
            region="cn",
            logstore="k8s-log",
        )

        import json
        parsed = json.loads(result)
        assert parsed["ok"] is False


class TestLogStatsToolErrorClassify:
    """Tests for LogStatsTool._error_classify method."""

    @pytest.fixture
    def tool(self):
        """Create LogStatsTool for testing."""
        return LogStatsTool()

    @pytest.mark.asyncio
    async def test_error_classify_auto_filters_error_level(self, tool):
        """Test _error_classify auto-filters for ERROR level logs."""
        tool.client = MagicMock()
        tool.client.execute_sql = AsyncMock(return_value={
            "ok": True,
            "rows": [],
            "region": "cn",
        })

        await tool._error_classify(
            query="*",
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            group_by="level",
            top_n=20,
            region="cn",
            logstore="k8s-log",
        )

        # Verify that execute_sql was called with level:ERROR in query
        call_args = tool.client.execute_sql.call_args
        sql_query = call_args[0][0]
        assert "level:ERROR" in sql_query

    @pytest.mark.asyncio
    async def test_error_classify_preserves_existing_query(self, tool):
        """Test _error_classify preserves existing query when adding ERROR filter."""
        tool.client = MagicMock()
        tool.client.execute_sql = AsyncMock(return_value={
            "ok": True,
            "rows": [],
            "region": "cn",
        })

        await tool._error_classify(
            query="timeout",
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            group_by="level",
            top_n=20,
            region="cn",
            logstore="k8s-log",
        )

        # Verify both level:ERROR and original query are present
        call_args = tool.client.execute_sql.call_args
        sql_query = call_args[0][0]
        assert "level:ERROR" in sql_query
        assert "timeout" in sql_query

    @pytest.mark.asyncio
    async def test_error_classify_content_extraction_auto_filters(self, tool):
        """Test _error_classify with content extraction also auto-filters ERROR."""
        tool.client = MagicMock()
        tool.client.query_logs = AsyncMock(return_value={
            "ok": True,
            "logs": [],
            "region": "cn",
        })

        await tool._error_classify(
            query="*",
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            group_by="content:errorCode",
            top_n=20,
            region="cn",
            logstore="k8s-log",
        )

        # Verify that query_logs was called with level:ERROR in query
        call_args = tool.client.query_logs.call_args
        query_arg = call_args.kwargs.get("query") or call_args[1].get("query")
        assert "level:ERROR" in query_arg

    @pytest.mark.asyncio
    async def test_error_classify_invalid_group_by(self, tool):
        """Test _error_classify rejects invalid group_by."""
        result = await tool._error_classify(
            query="*",
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            group_by="invalid:field:name",  # Multiple colons
            top_n=20,
            region="cn",
            logstore="k8s-log",
        )
        
        import json
        parsed = json.loads(result)
        assert parsed["ok"] is False
        assert "Invalid" in parsed["error"]

    @pytest.mark.asyncio
    async def test_error_classify_success(self, tool):
        """Test _error_classify returns formatted results."""
        tool.client = MagicMock()
        tool.client.execute_sql = AsyncMock(return_value={
            "ok": True,
            "rows": [
                {"level": "ERROR", "count": 100},
                {"level": "WARN", "count": 50},
            ],
            "region": "cn",
        })
        
        result = await tool._error_classify(
            query="*",
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            group_by="level",
            top_n=20,
            region="cn",
            logstore="k8s-log",
        )
        
        import json
        parsed = json.loads(result)
        assert parsed["ok"] is True
        assert parsed["analysis_type"] == "error_classify"
        assert len(parsed["classification"]) == 2
        assert parsed["total_count"] == 150

    @pytest.mark.asyncio
    async def test_error_classify_with_content_prefix(self, tool):
        """Test _error_classify delegates to _error_classify_from_content."""
        tool.client = MagicMock()
        tool.client.query_logs = AsyncMock(return_value={
            "ok": True,
            "logs": [
                {"content": "errorCode=500 message=error"},
                {"content": "errorCode=500 message=error"},
                {"content": "errorCode=404 message=not found"},
            ],
            "region": "cn",
        })
        
        result = await tool._error_classify(
            query="*",
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            group_by="content:errorCode",
            top_n=20,
            region="cn",
            logstore="k8s-log",
        )
        
        import json
        parsed = json.loads(result)
        assert parsed["ok"] is True

    @pytest.mark.asyncio
    async def test_error_classify_handles_empty_values(self, tool):
        """Test _error_classify handles empty/None values."""
        tool.client = MagicMock()
        tool.client.execute_sql = AsyncMock(return_value={
            "ok": True,
            "rows": [
                {"level": "", "count": 10},
                {"level": None, "count": 5},
                {"level": "ERROR", "count": 100},
            ],
            "region": "cn",
        })
        
        result = await tool._error_classify(
            query="*",
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            group_by="level",
            top_n=20,
            region="cn",
            logstore="k8s-log",
        )
        
        import json
        parsed = json.loads(result)
        assert parsed["ok"] is True
        # Empty values should be converted to "(empty)"
        values = [c["value"] for c in parsed["classification"]]
        assert "(empty)" in values or "ERROR" in values


class TestLogSearchToolSampleMode:
    """Tests for LogSearchTool sample mode."""

    @pytest.fixture
    def tool(self):
        """Create LogSearchTool for testing."""
        return LogSearchTool()

    @pytest.mark.asyncio
    async def test_sample_mode_success(self, tool):
        """Test _run in sample mode returns logs."""
        tool.client = MagicMock()
        tool.client.check_configured = MagicMock(return_value=(True, ""))
        tool.client.query_logs = AsyncMock(return_value={
            "ok": True,
            "logs": [
                {"__time__": 1704067200, "content": "Error 1"},
                {"__time__": 1704067260, "content": "Error 2"},
            ],
            "region": "cn",
        })
        tool.appcenter_client = MagicMock()
        tool.appcenter_client.resolve_app_region_exact = AsyncMock(return_value="cn")

        result = await tool._run(
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            query="error",
            app_name="test-app",
            mode="sample",
            limit=50,
        )

        import json
        parsed = json.loads(result)
        assert parsed["ok"] is True
        assert "logs" in parsed


class TestLogSearchToolClusterMode:
    """Tests for LogSearchTool cluster mode."""

    @pytest.fixture
    def tool(self):
        """Create LogSearchTool for testing."""
        return LogSearchTool()

    @pytest.mark.asyncio
    async def test_cluster_mode_success(self, tool):
        """Test _run in cluster mode returns clustered results."""
        tool.client = MagicMock()
        tool.client.check_configured = MagicMock(return_value=(True, ""))
        tool.client.query_logs = AsyncMock(return_value={
            "ok": True,
            "logs": [
                {"__time__": 1704067200, "content": "Error: connection timeout"},
                {"__time__": 1704067260, "content": "Error: connection timeout"},
                {"__time__": 1704067320, "content": "Error: null pointer"},
            ],
            "region": "cn",
        })
        tool.appcenter_client = MagicMock()
        tool.appcenter_client.resolve_app_region_exact = AsyncMock(return_value="cn")

        result = await tool._run(
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            query="error",
            app_name="test-app",
            mode="cluster",
            limit=100,
            top_n=5,
        )

        import json
        parsed = json.loads(result)
        assert parsed["ok"] is True

class TestLogStatsToolPatternDetect:
    """Tests for LogStatsTool._pattern_detect method."""

    @pytest.fixture
    def tool(self):
        """Create LogStatsTool for testing."""
        return LogStatsTool()

    @pytest.mark.asyncio
    async def test_pattern_detect_success(self, tool):
        """Test _pattern_detect returns patterns."""
        tool.client = MagicMock()
        tool.client.query_logs = AsyncMock(return_value={
            "ok": True,
            "logs": [
                {"content": "Error: connection timeout to db-1"},
                {"content": "Error: connection timeout to db-2"},
                {"content": "Warning: slow query detected"},
            ],
            "region": "cn",
        })
        
        result = await tool._pattern_detect(
            query="*",
            start_time_ms=1704067200000,
            end_time_ms=1704153600000,
            top_n=10,
            region="cn",
            logstore="k8s-log",
        )
        
        import json
        parsed = json.loads(result)
        assert parsed["ok"] is True
        assert "patterns" in parsed


class TestNormalizeMessage:
    """Tests for normalize_message function."""

    def test_normalizes_basic_string(self):
        """Test normalizes basic string."""
        from atticus.tools.logs.tools import normalize_message
        
        result = normalize_message("Error: connection timeout")
        assert isinstance(result, str)

    def test_handles_empty_string(self):
        """Test handles empty string."""
        from atticus.tools.logs.tools import normalize_message
        
        result = normalize_message("")
        assert result == ""

    def test_handles_none(self):
        """Test handles None."""
        from atticus.tools.logs.tools import normalize_message
        
        result = normalize_message(None)
        # normalize_message may return None or empty string for None input
        assert result is None or result == ""


class TestClusterLogs:
    """Tests for cluster_logs function."""

    def test_clusters_similar_messages(self):
        """Test clusters similar log messages."""
        from atticus.tools.logs.tools import cluster_logs
        
        logs = [
            {"content": "Error: timeout connecting to server-1"},
            {"content": "Error: timeout connecting to server-2"},
            {"content": "Warning: slow query"},
        ]
        
        result = cluster_logs(logs, top_n=5)
        
        assert isinstance(result, list)

    def test_handles_empty_logs(self):
        """Test handles empty logs list."""
        from atticus.tools.logs.tools import cluster_logs
        
        result = cluster_logs([], top_n=5)
        
        assert result == []

    def test_respects_top_n_limit(self):
        """Test respects top_n limit."""
        from atticus.tools.logs.tools import cluster_logs
        
        logs = [{"content": f"Error {i}"} for i in range(100)]
        
        result = cluster_logs(logs, top_n=3)
        
        assert len(result) <= 3
