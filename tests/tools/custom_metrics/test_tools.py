"""Tests for custom metrics tools."""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from atticus.tools.custom_metrics.tools import (
    DatasourceQueryInput,
    _create_list_metrics_sources_function,
    _get_custom_metrics_query_url,
    execute_datasource_query,
    generate_metrics_tools,
)


class TestDatasourceQueryInput:
    """Tests for DatasourceQueryInput schema."""

    def test_minimal_input(self):
        """Test creating input with required fields only."""
        input_data = DatasourceQueryInput(
            datasource_name="prometheus",
            statement="up",
        )
        assert input_data.datasource_name == "prometheus"
        assert input_data.statement == "up"

    def test_full_input(self):
        """Test creating input with all fields."""
        input_data = DatasourceQueryInput(
            datasource_name="prometheus",
            statement="rate(http_requests_total[5m])",
            time_from="2024-01-15T10:00:00Z",
            time_to="2024-01-15T11:00:00Z",
            step_seconds=60,
            trace_id="trace-123",
            max_rows=1000,
        )
        assert input_data.datasource_name == "prometheus"
        assert input_data.time_from == "2024-01-15T10:00:00Z"
        assert input_data.step_seconds == 60

    def test_optional_fields_default_to_none(self):
        """Test that optional fields default to None."""
        input_data = DatasourceQueryInput(
            datasource_name="prometheus",
            statement="up",
        )
        assert input_data.time_from is None
        assert input_data.time_to is None
        assert input_data.step_seconds is None
        assert input_data.trace_id is None
        assert input_data.max_rows is None


class TestCreateListMetricsSourcesFunction:
    """Tests for _create_list_metrics_sources_function."""

    @pytest.mark.asyncio
    async def test_returns_json_string(self):
        """Test that function returns JSON string."""
        data_sources = [{"name": "prometheus", "type": "prometheus"}]
        func = _create_list_metrics_sources_function(data_sources)
        result = await func()

        assert isinstance(result, str)
        parsed = json.loads(result)
        assert len(parsed) == 1
        assert parsed[0]["name"] == "prometheus"

    @pytest.mark.asyncio
    async def test_handles_empty_data_sources(self):
        """Test handling empty data sources."""
        func = _create_list_metrics_sources_function([])
        result = await func()

        parsed = json.loads(result)
        assert parsed == []

    @pytest.mark.asyncio
    async def test_handles_none_data_sources(self):
        """Test handling None data sources."""
        func = _create_list_metrics_sources_function(None)
        result = await func()

        parsed = json.loads(result)
        assert parsed == []


class TestGetCustomMetricsQueryUrl:
    """Tests for _get_custom_metrics_query_url function."""

    def test_returns_url_when_configured(self):
        """Test returns URL when configured."""
        mock_settings = MagicMock()
        mock_settings.custom_metrics_query_url = "http://localhost:8080/query"

        with patch("atticus.tools.custom_metrics.tools.dynamic_settings", mock_settings):
            result = _get_custom_metrics_query_url()
            assert result == "http://localhost:8080/query"

    def test_returns_empty_when_not_configured(self):
        """Test returns empty string when not configured."""
        mock_settings = MagicMock()
        mock_settings.custom_metrics_query_url = None

        with patch("atticus.tools.custom_metrics.tools.dynamic_settings", mock_settings):
            result = _get_custom_metrics_query_url()
            assert result == ""


class TestExecuteDatasourceQuery:
    """Tests for execute_datasource_query function."""

    @pytest.mark.asyncio
    async def test_returns_error_when_url_not_configured(self):
        """Test returns error when URL not configured."""
        with patch(
            "atticus.tools.custom_metrics.tools._get_custom_metrics_query_url", return_value=""
        ):
            result = await execute_datasource_query(
                datasource_name="prometheus",
                statement="up",
            )
            assert "not configured" in result

    @pytest.mark.asyncio
    async def test_successful_query(self):
        """Test successful query execution."""
        mock_response = MagicMock()
        mock_response.json.return_value = {"status": "success", "data": []}
        mock_response.raise_for_status = MagicMock()

        with patch(
            "atticus.tools.custom_metrics.tools._get_custom_metrics_query_url",
            return_value="http://localhost:8080/query",
        ):
            with patch("httpx.AsyncClient") as mock_client:
                mock_instance = AsyncMock()
                mock_instance.post = AsyncMock(return_value=mock_response)
                mock_client.return_value.__aenter__ = AsyncMock(return_value=mock_instance)
                mock_client.return_value.__aexit__ = AsyncMock()

                result = await execute_datasource_query(
                    datasource_name="prometheus",
                    statement="up",
                )

                assert "success" in result

    @pytest.mark.asyncio
    async def test_builds_correct_payload(self):
        """Test that correct payload is built for query."""
        mock_response = MagicMock()
        mock_response.json.return_value = {"status": "success"}
        mock_response.raise_for_status = MagicMock()

        with patch(
            "atticus.tools.custom_metrics.tools._get_custom_metrics_query_url",
            return_value="http://localhost:8080/query",
        ):
            with patch("httpx.AsyncClient") as mock_client:
                mock_instance = AsyncMock()
                mock_instance.post = AsyncMock(return_value=mock_response)
                mock_client.return_value.__aenter__ = AsyncMock(return_value=mock_instance)
                mock_client.return_value.__aexit__ = AsyncMock()

                result = await execute_datasource_query(
                    datasource_name="prometheus",
                    statement="up",
                    time_from="2024-01-15T10:00:00Z",
                    time_to="2024-01-15T11:00:00Z",
                    step_seconds=60,
                    trace_id="trace-123",
                    max_rows=1000,
                )

                # Verify post was called with correct URL and payload
                mock_instance.post.assert_called_once()
                call_args = mock_instance.post.call_args
                assert call_args[0][0] == "http://localhost:8080/query"


class TestGenerateMetricsTools:
    """Tests for generate_metrics_tools function."""

    def test_generates_list_tool(self):
        """Test generates list_metrics_sources tool."""
        tools = generate_metrics_tools()

        assert len(tools) >= 1
        tool_names = [t.name for t in tools]
        assert "list_metrics_sources" in tool_names

    def test_generates_tools_with_data_sources(self):
        """Test generates tools with provided data sources."""
        data_sources = [{"name": "prometheus", "type": "prometheus"}]
        tools = generate_metrics_tools(data_sources=data_sources)

        assert len(tools) >= 1
        list_tool = next(t for t in tools if t.name == "list_metrics_sources")
        assert list_tool is not None

    def test_generates_query_tool_when_url_configured(self):
        """Test generates query tool when URL is configured."""
        mock_settings = MagicMock()
        mock_settings.custom_metrics_query_url = "http://localhost:8080/query"

        with patch("atticus.tools.custom_metrics.tools.dynamic_settings", mock_settings):
            tools = generate_metrics_tools()

            tool_names = [t.name for t in tools]
            assert "execute_datasource_query" in tool_names

    def test_no_query_tool_when_url_not_configured(self):
        """Test no query tool when URL not configured."""
        mock_settings = MagicMock()
        mock_settings.custom_metrics_query_url = ""

        with patch("atticus.tools.custom_metrics.tools.dynamic_settings", mock_settings):
            tools = generate_metrics_tools()

            tool_names = [t.name for t in tools]
            assert "execute_datasource_query" not in tool_names


# ---------------------------------------------------------------------------
# S4: closure-based query tool with validator + datasource_name enum
# ---------------------------------------------------------------------------


from atticus.tools.custom_metrics.tools import (  # noqa: E402
    _collect_datasource_names,
    _create_execute_query_function,
    _make_datasource_query_input_model,
    get_tool_defs,
)


def _with_url(url: str):
    """Helper context: patches the tool's custom_metrics_query_url."""
    mock_settings = MagicMock()
    mock_settings.custom_metrics_query_url = url
    return patch("atticus.tools.custom_metrics.tools.dynamic_settings", mock_settings)


class TestCollectDatasourceNames:
    def test_basic(self):
        ds = [{"name": "ops_ch"}, {"name": "ops_mysql"}]
        assert _collect_datasource_names(ds) == ["ops_ch", "ops_mysql"]

    def test_dedup_preserves_order(self):
        ds = [{"name": "a"}, {"name": "b"}, {"name": "a"}]
        assert _collect_datasource_names(ds) == ["a", "b"]

    def test_empty_and_invalid_entries_skipped(self):
        ds = [{"name": "a"}, {"name": ""}, {"foo": "bar"}, None, {"name": "  "}]
        assert _collect_datasource_names(ds) == ["a"]

    def test_none_input(self):
        assert _collect_datasource_names(None) == []


class TestDatasourceQueryInputModel:
    def test_empty_names_falls_back_to_str(self):
        model = _make_datasource_query_input_model([])
        # Accepts any string when no enum is applied.
        inst = model(datasource_name="anything", statement="SELECT 1")
        assert inst.datasource_name == "anything"

    def test_enum_accepts_configured_name(self):
        model = _make_datasource_query_input_model(["ops_ch", "ops_mysql"])
        inst = model(datasource_name="ops_ch", statement="SELECT 1")
        assert inst.datasource_name == "ops_ch"

    def test_enum_rejects_unknown_name(self):
        model = _make_datasource_query_input_model(["ops_ch"])
        with pytest.raises(Exception):
            model(datasource_name="not_configured", statement="SELECT 1")


class TestGenerateMetricsToolsEnum:
    def test_datasource_name_enum_in_tool_schema(self):
        data_sources = [{"name": "ops_ch", "type": "clickhouse"}]
        with _with_url("http://x"):
            tools = generate_metrics_tools(data_sources=data_sources)

        query_tool = next(t for t in tools if t.name == "execute_datasource_query")
        schema = query_tool.args_schema.model_json_schema()
        # The datasource_name property should have an enum constraint.
        ds_prop = schema["properties"]["datasource_name"]
        assert ds_prop.get("enum") == ["ops_ch"] or "ops_ch" in json.dumps(ds_prop)

    def test_no_datasources_means_no_enum(self):
        with _with_url("http://x"):
            tools = generate_metrics_tools(data_sources=[])

        query_tool = next(t for t in tools if t.name == "execute_datasource_query")
        schema = query_tool.args_schema.model_json_schema()
        ds_prop = schema["properties"]["datasource_name"]
        # No enum — plain str type.
        assert "enum" not in ds_prop


class TestExecuteQueryClosureValidationFlow:
    """End-to-end: closure validates → rejects (no HTTP) or validates → POSTs."""

    @pytest.mark.asyncio
    async def test_rejected_query_does_not_hit_network(self):
        data_sources = [{"name": "ops_ch", "type": "clickhouse"}]

        fake_client_cm = MagicMock()
        # If any code path reaches httpx, the test fails.
        fake_client_cm.__aenter__ = AsyncMock(
            side_effect=AssertionError("network must not be touched")
        )
        fake_client_cm.__aexit__ = AsyncMock()

        with (
            _with_url("http://x"),
            patch(
                "atticus.tools.custom_metrics.tools.httpx.AsyncClient",
                return_value=fake_client_cm,
            ),
        ):
            execute = _create_execute_query_function(data_sources)
            # Multiple grammar violations: COUNT(*), NOW(), no LIMIT
            result_json = await execute(
                datasource_name="ops_ch",
                statement="SELECT COUNT(*) FROM events WHERE ts > NOW()",
            )

        body = json.loads(result_json)
        assert body["status"] == "rejected"
        assert body["db_type"] == "clickhouse"
        assert body["datasource"] == "ops_ch"
        assert any("now()" in e for e in body["errors"])
        # corrected_query should be present for ClickHouse mechanical fixes.
        assert "corrected_query" in body
        assert "count()" in body["corrected_query"]
        assert "LIMIT" in body["corrected_query"]

    @pytest.mark.asyncio
    async def test_valid_query_forwards_to_downstream(self):
        data_sources = [{"name": "ops_ch", "type": "clickhouse"}]

        mock_response = MagicMock()
        mock_response.json.return_value = {"status": "success", "data": [{"n": 1}]}
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)
        fake_cm = MagicMock()
        fake_cm.__aenter__ = AsyncMock(return_value=mock_client)
        fake_cm.__aexit__ = AsyncMock()

        with (
            _with_url("http://downstream/query"),
            patch(
                "atticus.tools.custom_metrics.tools.httpx.AsyncClient",
                return_value=fake_cm,
            ),
        ):
            execute = _create_execute_query_function(data_sources)
            result = await execute(
                datasource_name="ops_ch",
                statement="SELECT count() FROM events WHERE ts > now() - INTERVAL 1 HOUR LIMIT 10",
            )

        # Downstream got the payload (mock_client.post was called).
        assert mock_client.post.call_count == 1
        call_payload = mock_client.post.call_args.kwargs["json"]
        assert call_payload["datasource"] == {"name": "ops_ch"}
        assert "count()" in call_payload["statement"]
        # The downstream response is propagated.
        assert "success" in result

    @pytest.mark.asyncio
    async def test_unknown_datasource_falls_back_to_safety_only(self):
        """When datasource_name isn't in config, we skip enum (fallback model)
        and let generic validation decide. Unknown db_type → only Layer 0
        safety applies; the query should be forwarded downstream."""
        data_sources: list = []  # no datasources configured

        mock_response = MagicMock()
        mock_response.json.return_value = {"status": "success"}
        mock_response.raise_for_status = MagicMock()
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)
        fake_cm = MagicMock()
        fake_cm.__aenter__ = AsyncMock(return_value=mock_client)
        fake_cm.__aexit__ = AsyncMock()

        with (
            _with_url("http://downstream/query"),
            patch(
                "atticus.tools.custom_metrics.tools.httpx.AsyncClient",
                return_value=fake_cm,
            ),
        ):
            execute = _create_execute_query_function(data_sources)
            result = await execute(
                datasource_name="user_typed_name",
                statement="SELECT 1",
            )

        assert mock_client.post.call_count == 1
        assert "success" in result

    @pytest.mark.asyncio
    async def test_safety_violation_rejected_even_for_unknown_db(self):
        data_sources: list = []

        fake_cm = MagicMock()
        fake_cm.__aenter__ = AsyncMock(side_effect=AssertionError("no network!"))
        fake_cm.__aexit__ = AsyncMock()

        with (
            _with_url("http://x"),
            patch(
                "atticus.tools.custom_metrics.tools.httpx.AsyncClient",
                return_value=fake_cm,
            ),
        ):
            execute = _create_execute_query_function(data_sources)
            result_json = await execute(
                datasource_name="x",
                statement="DROP TABLE users",
            )

        body = json.loads(result_json)
        assert body["status"] == "rejected"
        assert any("DROP" in e.upper() for e in body["errors"])


class TestGetToolDefsClosure:
    def test_get_tool_defs_uses_closure(self):
        data_sources = [{"name": "ops_ch", "type": "clickhouse"}]
        with _with_url("http://x"):
            defs = get_tool_defs(data_sources=data_sources)
        names = [d.name for d in defs]
        assert "list_metrics_sources" in names
        assert "execute_datasource_query" in names
        q = next(d for d in defs if d.name == "execute_datasource_query")
        # Same enum-constrained model as generate_metrics_tools.
        schema = q.parameters.model_json_schema()
        ds_prop = schema["properties"]["datasource_name"]
        assert ds_prop.get("enum") == ["ops_ch"] or "ops_ch" in json.dumps(ds_prop)


class TestMetricsEmission:
    """Every validate_query call from the tool closure emits one event."""

    @pytest.mark.asyncio
    async def test_passed_emits_one_event(self):
        data_sources = [{"name": "ops_ch", "type": "clickhouse"}]

        mock_response = MagicMock()
        mock_response.json.return_value = {"status": "success"}
        mock_response.raise_for_status = MagicMock()
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)
        fake_cm = MagicMock()
        fake_cm.__aenter__ = AsyncMock(return_value=mock_client)
        fake_cm.__aexit__ = AsyncMock()

        with (
            _with_url("http://x"),
            patch(
                "atticus.tools.custom_metrics.tools.httpx.AsyncClient",
                return_value=fake_cm,
            ),
            patch("atticus.tools.custom_metrics.tools.emit_validation_event") as mock_emit,
        ):
            execute = _create_execute_query_function(data_sources)
            await execute(
                datasource_name="ops_ch",
                statement="SELECT count() FROM events WHERE ts > now() - INTERVAL 1 HOUR LIMIT 10",
            )

        assert mock_emit.call_count == 1
        kwargs = mock_emit.call_args.kwargs
        assert kwargs["db_type"] == "clickhouse"
        assert kwargs["passed"] is True
        assert kwargs["datasource_name"] == "ops_ch"

    @pytest.mark.asyncio
    async def test_rejected_emits_event_with_layer(self):
        data_sources = [{"name": "ops_ch", "type": "clickhouse"}]

        fake_cm = MagicMock()
        fake_cm.__aenter__ = AsyncMock(side_effect=AssertionError("network must not be touched"))
        fake_cm.__aexit__ = AsyncMock()

        with (
            _with_url("http://x"),
            patch(
                "atticus.tools.custom_metrics.tools.httpx.AsyncClient",
                return_value=fake_cm,
            ),
            patch("atticus.tools.custom_metrics.tools.emit_validation_event") as mock_emit,
        ):
            execute = _create_execute_query_function(data_sources)
            await execute(
                datasource_name="ops_ch",
                statement="SELECT COUNT(*) FROM events WHERE ts > NOW()",
            )

        assert mock_emit.call_count == 1
        kwargs = mock_emit.call_args.kwargs
        assert kwargs["passed"] is False
        assert kwargs["layer"] == "heuristic"
        assert kwargs["errors"]
        assert kwargs["corrected_query"]

    @pytest.mark.asyncio
    async def test_master_switch_off_skips_validation_and_emission(self):
        """When ``query_validator_config.enabled=false`` the closure sends
        the query straight downstream and emits no validator event."""
        data_sources = [{"name": "ops_ch", "type": "clickhouse"}]

        mock_response = MagicMock()
        mock_response.json.return_value = {"status": "success"}
        mock_response.raise_for_status = MagicMock()
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)
        fake_cm = MagicMock()
        fake_cm.__aenter__ = AsyncMock(return_value=mock_client)
        fake_cm.__aexit__ = AsyncMock()

        fake_cfg = MagicMock()
        fake_cfg.enabled = False

        with (
            _with_url("http://x"),
            patch(
                "atticus.tools.custom_metrics.tools.httpx.AsyncClient",
                return_value=fake_cm,
            ),
            patch(
                "atticus.tools.custom_metrics.tools.get_query_validator_config",
                return_value=fake_cfg,
            ),
            patch("atticus.tools.custom_metrics.tools.emit_validation_event") as mock_emit,
            patch("atticus.tools.custom_metrics.tools.validate_query") as mock_validate,
        ):
            execute = _create_execute_query_function(data_sources)
            result = await execute(
                datasource_name="ops_ch",
                # This would normally be rejected by Layer 1 (COUNT(*) +
                # NOW()), but with the master switch off we skip validation.
                statement="SELECT COUNT(*) FROM events WHERE ts > NOW()",
            )

        mock_validate.assert_not_called()
        mock_emit.assert_not_called()
        # Downstream was called with the raw query.
        assert mock_client.post.call_count == 1
        assert "success" in result


class TestBackwardsCompatModuleLevelExecute:
    """The module-level ``execute_datasource_query`` shim must keep working
    (some existing tests and callers import it directly)."""

    @pytest.mark.asyncio
    async def test_shim_still_returns_url_not_configured_message(self):
        with patch(
            "atticus.tools.custom_metrics.tools._get_custom_metrics_query_url",
            return_value="",
        ):
            result = await execute_datasource_query(datasource_name="x", statement="SELECT 1")
            assert "not configured" in result
