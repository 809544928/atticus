"""Tests for APM change events tool."""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from atticus.tools.apm.change_events import (
    APMChangeEventsInput,
    RhinoChangeEventsTool,
)


class TestAPMChangeEventsInput:
    """Tests for APMChangeEventsInput schema."""

    def test_minimal_input(self):
        """Test creating input with required fields only."""
        input_data = APMChangeEventsInput(
            start_time_ms=1700000000000,
            end_time_ms=1700003600000,
            app_name="my-app",  # app_name is now required
        )
        assert input_data.start_time_ms == 1700000000000
        assert input_data.end_time_ms == 1700003600000
        assert input_data.app_name == "my-app"
        assert input_data.app_list is None
        assert input_data.page == 1
        assert input_data.page_size == 50

    def test_full_input(self):
        """Test creating input with all fields."""
        input_data = APMChangeEventsInput(
            start_time_ms=1700000000000,
            end_time_ms=1700003600000,
            app_name="my-app",
            app_list=["app1", "app2"],
            page=2,
            page_size=50,
        )
        assert input_data.app_name == "my-app"
        assert input_data.app_list == ["app1", "app2"]
        assert input_data.page == 2
        assert input_data.page_size == 50


class TestRhinoChangeEventsTool:
    """Tests for RhinoChangeEventsTool class."""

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
        client.resolve_app_region_exact = AsyncMock(return_value="cn-shanghai")
        return client

    @pytest.fixture
    def tool(self, mock_rhino_client, mock_appcenter_client):
        """Create a RhinoChangeEventsTool with mock clients."""
        return RhinoChangeEventsTool(
            client=mock_rhino_client,
            appcenter_client=mock_appcenter_client,
        )

    def test_tool_initialization(self):
        """Test tool initialization with default values."""
        tool = RhinoChangeEventsTool()
        assert tool.client is not None
        assert tool.appcenter_client is not None

    def test_app_name_is_required_in_input_schema(self):
        """Test that app_name is a required field in the input schema."""
        schema = APMChangeEventsInput.model_fields
        assert "app_name" in schema
        assert schema["app_name"].is_required()

    def test_as_tool_returns_structured_tool(self):
        """Test that as_tool returns a StructuredTool."""
        tool = RhinoChangeEventsTool()
        structured_tool = tool.as_tool()
        assert structured_tool.name == "apm_query_change_events"
        assert "change events" in structured_tool.description.lower()


class TestCoerceJsonDict:
    """Tests for _coerce_json_dict static method."""

    def test_coerce_dict_returns_dict(self):
        """Test that dict input returns dict."""
        input_data = {"key": "value"}
        result = RhinoChangeEventsTool._coerce_json_dict(input_data)
        assert result == {"key": "value"}

    def test_coerce_json_string_returns_dict(self):
        """Test that JSON string input returns dict."""
        input_data = '{"key": "value"}'
        result = RhinoChangeEventsTool._coerce_json_dict(input_data)
        assert result == {"key": "value"}

    def test_coerce_invalid_json_returns_empty(self):
        """Test that invalid JSON returns empty dict."""
        input_data = "not valid json"
        result = RhinoChangeEventsTool._coerce_json_dict(input_data)
        assert result == {}

    def test_coerce_invalid_json_with_fallback_key(self):
        """Test that invalid JSON with fallback_key wraps value."""
        input_data = "error message"
        result = RhinoChangeEventsTool._coerce_json_dict(input_data, fallback_key="message")
        assert result == {"message": "error message"}

    def test_coerce_json_array_returns_empty(self):
        """Test that JSON array returns empty dict."""
        input_data = '[1, 2, 3]'
        result = RhinoChangeEventsTool._coerce_json_dict(input_data)
        assert result == {}

    def test_coerce_json_array_with_fallback_key(self):
        """Test that JSON array with fallback_key returns original string."""
        input_data = '[1, 2, 3]'
        result = RhinoChangeEventsTool._coerce_json_dict(input_data, fallback_key="data")
        assert result == {"data": '[1, 2, 3]'}

    def test_coerce_none_returns_empty(self):
        """Test that None returns empty dict."""
        result = RhinoChangeEventsTool._coerce_json_dict(None)
        assert result == {}

    def test_coerce_number_returns_empty(self):
        """Test that number returns empty dict."""
        result = RhinoChangeEventsTool._coerce_json_dict(123)
        assert result == {}


class TestExtractEventGroup:
    """Tests for _extract_event_group static method."""

    def test_extract_basic_event(self):
        """Test extracting basic event fields."""
        event_group = {
            "eventId": "evt-123",
            "type": "deploy",
            "desc": "Deployment event",
            "beginTime": 1700000000000,
            "endTime": 1700003600000,
        }
        result = RhinoChangeEventsTool._extract_event_group(event_group)
        
        assert result["event_id"] == "evt-123"
        assert result["type"] == "deploy"
        assert result["desc"] == "Deployment event"
        assert result["begin_time"] == 1700000000000
        assert result["end_time"] == 1700003600000

    def test_extract_truncates_long_desc(self):
        """Test that long descriptions are truncated."""
        long_desc = "A" * 400
        event_group = {"desc": long_desc}
        result = RhinoChangeEventsTool._extract_event_group(event_group)
        
        assert len(result["desc"]) == 303  # 300 + "..."
        assert result["desc"].endswith("...")

    def test_extract_app_list_short(self):
        """Test extracting short app list."""
        event_group = {"appList": ["app1", "app2"]}
        result = RhinoChangeEventsTool._extract_event_group(event_group)
        
        assert result["apps"] == ["app1", "app2"]

    def test_extract_app_list_truncated(self):
        """Test extracting long app list with truncation."""
        event_group = {"appList": ["app1", "app2", "app3", "app4", "app5"]}
        result = RhinoChangeEventsTool._extract_event_group(event_group)
        
        assert result["apps"] == ["app1", "app2", "app3", "...+2"]

    def test_extract_operator(self):
        """Test extracting operator."""
        event_group = {"operator": "user@example.com"}
        result = RhinoChangeEventsTool._extract_event_group(event_group)
        
        assert result["operator"] == "user@example.com"

    def test_extract_env_level(self):
        """Test extracting env level."""
        event_group = {"envLevel": "prod"}
        result = RhinoChangeEventsTool._extract_event_group(event_group)
        
        assert result["env"] == "prod"

    def test_extract_trigger_platform(self):
        """Test extracting trigger platform."""
        event_group = {"triggerPlatform": "jenkins"}
        result = RhinoChangeEventsTool._extract_event_group(event_group)
        
        assert result["platform"] == "jenkins"

    def test_extract_with_sub_events(self):
        """Test extracting with sub-events."""
        event_group = {
            "events": [
                {"data": {"after": {"message": "Error 1", "name": "pod-1"}}},
                {"data": {"after": {"message": "Error 2", "name": "pod-2"}}},
            ]
        }
        result = RhinoChangeEventsTool._extract_event_group(event_group)
        
        assert result["trigger_count"] == 2
        assert "affected_pods" in result

    def test_extract_empty_event(self):
        """Test extracting empty event."""
        event_group = {}
        result = RhinoChangeEventsTool._extract_event_group(event_group)
        
        assert result == {}

    def test_extract_link(self):
        """Test extracting link field."""
        event_group = {"link": "https://iris.fintopia.tech/workorder/DML-123"}
        result = RhinoChangeEventsTool._extract_event_group(event_group)
        assert result["link"] == "https://iris.fintopia.tech/workorder/DML-123"

    def test_extract_status_from_last_sub_event(self):
        """Test extracting status from last sub-event (reflects overall state)."""
        event_group = {
            "events": [
                {"status": "doing", "data": {}},
                {"status": "done", "data": {}},
            ]
        }
        result = RhinoChangeEventsTool._extract_event_group(event_group)
        assert result["status"] == "done"

    def test_extract_status_fallback_to_first_when_last_has_none(self):
        """Test status falls back to first sub-event when last has no status."""
        event_group = {
            "events": [
                {"status": "doing", "data": {}},
                {"data": {}},
            ]
        }
        result = RhinoChangeEventsTool._extract_event_group(event_group)
        assert result["status"] == "doing"

    def test_deploy_result_success(self):
        """Test deploy_result is SUCCESS when all stages succeed and status is done."""
        event_group = {
            "events": [
                {"status": "doing", "data": {"after": {"display_name": "参数检查", "result": "SUCCESS"}}},
                {"status": "doing", "data": {"after": {"display_name": "服务部署", "result": "SUCCESS"}}},
                {"status": "done", "data": {"after": {"display_name": "PostDeploy", "result": "SUCCESS"}}},
            ]
        }
        result = RhinoChangeEventsTool._extract_event_group(event_group)
        assert result["status"] == "done"
        assert result["deploy_result"] == "SUCCESS"
        assert "failed_stages" not in result

    def test_deploy_result_failure(self):
        """Test deploy_result is FAILURE when a stage fails."""
        event_group = {
            "events": [
                {"status": "doing", "data": {"after": {"display_name": "参数检查", "result": "SUCCESS"}}},
                {"status": "done", "data": {"after": {"display_name": "服务部署", "result": "FAILURE"}}},
            ]
        }
        result = RhinoChangeEventsTool._extract_event_group(event_group)
        assert result["status"] == "done"
        assert result["deploy_result"] == "FAILURE"
        assert result["failed_stages"] == [{"stage": "服务部署", "result": "FAILURE"}]

    def test_deploy_result_in_progress(self):
        """Test deploy_result is IN_PROGRESS when status is not done."""
        event_group = {
            "events": [
                {"status": "doing", "data": {"after": {"display_name": "参数检查", "result": "SUCCESS"}}},
                {"status": "doing", "data": {"after": {"display_name": "服务部署", "result": "SUCCESS"}}},
            ]
        }
        result = RhinoChangeEventsTool._extract_event_group(event_group)
        assert result["status"] == "doing"
        assert result["deploy_result"] == "IN_PROGRESS"

    def test_extract_change_detail_database_workorder(self):
        """Test change_detail extraction for database workorder events."""
        event_group = {
            "events": [{
                "status": "done",
                "data": {
                    "after": {
                        "sql": "ALTER TABLE orders ADD COLUMN status VARCHAR(32);",
                        "targetDatabase": "loan_prod",
                        "workorderNumber": "DDL-20260318-N9K8",
                        "workorderTaskStatus": "success",
                        "workorderTitle": "Add status column",
                    }
                },
            }]
        }
        result = RhinoChangeEventsTool._extract_event_group(event_group)

        assert result["status"] == "done"
        assert "change_detail" in result
        after = result["change_detail"]["after"]
        assert after["targetDatabase"] == "loan_prod"
        assert after["workorderNumber"] == "DDL-20260318-N9K8"
        assert after["workorderTaskStatus"] == "success"
        assert after["workorderTitle"] == "Add status column"
        assert "sql" in after

    def test_extract_change_detail_appcenter_pod(self):
        """Test change_detail and pod/cluster extraction for app-center pod events."""
        event_group = {
            "events": [{
                "status": "已结束",
                "data": {
                    "before": {
                        "pod": {"appLabel": "java-cash-loan-api"}
                    },
                    "after": {
                        "pod": {
                            "podName": "java-cash-loan-api-abc123",
                            "cluster": "cn-beijing-h-ali-k8s-prod",
                            "deployment": "java-cash-loan-api-20260210",
                            "namespace": "cashloan",
                        }
                    },
                },
            }]
        }
        result = RhinoChangeEventsTool._extract_event_group(event_group)

        assert result["status"] == "已结束"
        # change_detail should have both before and after
        assert "before" in result["change_detail"]
        assert "after" in result["change_detail"]
        assert result["change_detail"]["after"]["pod"]["podName"] == "java-cash-loan-api-abc123"
        # pod/cluster extracted from nested structure
        assert "java-cash-loan-api-abc123" in result["affected_pods"]
        assert "cn-beijing-h-ali-k8s-prod" in result["clusters"]

    def test_extract_pods_from_before_only(self):
        """Test pod extraction when only data.before has pod info (e.g. delete pod)."""
        event_group = {
            "events": [{
                "data": {
                    "after": {},
                    "before": {
                        "pod": {
                            "podName": "deleted-pod-xyz",
                            "cluster": "cn-prod-cluster",
                        }
                    },
                },
            }]
        }
        result = RhinoChangeEventsTool._extract_event_group(event_group)

        assert "deleted-pod-xyz" in result["affected_pods"]
        assert "cn-prod-cluster" in result["clusters"]

    def test_change_detail_not_present_when_data_empty(self):
        """Test that change_detail is absent when sub-event data is empty."""
        event_group = {"events": [{"status": "doing", "data": {}}]}
        result = RhinoChangeEventsTool._extract_event_group(event_group)
        assert "change_detail" not in result


class TestTruncateDeep:
    """Tests for _truncate_deep static method."""

    def test_truncate_long_string(self):
        result = RhinoChangeEventsTool._truncate_deep("A" * 500, max_str_len=100)
        assert len(result) == 103  # 100 + "..."
        assert result.endswith("...")

    def test_truncate_short_string_unchanged(self):
        result = RhinoChangeEventsTool._truncate_deep("hello", max_str_len=100)
        assert result == "hello"

    def test_truncate_long_list(self):
        result = RhinoChangeEventsTool._truncate_deep(list(range(20)), max_list_items=3)
        assert len(result) == 4  # 3 items + "...+17 more"
        assert result[-1] == "...+17 more"

    def test_truncate_depth_limit(self):
        deeply_nested = {"a": {"b": {"c": {"d": {"e": "deep"}}}}}
        result = RhinoChangeEventsTool._truncate_deep(deeply_nested, _depth=3)
        assert result["a"]["b"]["c"] == "{...}"

    def test_truncate_preserves_numbers(self):
        result = RhinoChangeEventsTool._truncate_deep({"count": 42, "rate": 3.14})
        assert result == {"count": 42, "rate": 3.14}

    def test_truncate_mixed_structure(self):
        data = {
            "sql": "SELECT " + "x" * 500,
            "items": list(range(10)),
            "nested": {"key": "value"},
        }
        result = RhinoChangeEventsTool._truncate_deep(data, max_str_len=50, max_list_items=3)
        assert len(result["sql"]) == 53  # 50 + "..."
        assert len(result["items"]) == 4  # 3 + marker
        assert result["nested"]["key"] == "value"


class TestBuildSummary:
    """Tests for _build_summary static method."""

    def test_build_summary_empty(self):
        """Test building summary with no events."""
        summary = RhinoChangeEventsTool._build_summary([], 0, 0, False)
        
        assert summary["event_groups"] == 0
        assert summary["total_triggers"] == 0
        assert summary["returned_groups"] == 0
        assert summary["truncated"] is False

    def test_build_summary_with_events(self):
        """Test building summary with events."""
        events = [
            {"type": "deploy", "trigger_count": 5},
            {"type": "deploy", "trigger_count": 3},
            {"type": "config", "trigger_count": 2},
        ]
        summary = RhinoChangeEventsTool._build_summary(events, 3, 10, False)
        
        assert summary["event_groups"] == 3
        assert summary["total_triggers"] == 10
        assert summary["returned_groups"] == 3
        assert summary["truncated"] is False
        assert summary["triggers_by_type"]["deploy"] == 8
        assert summary["triggers_by_type"]["config"] == 2

    def test_build_summary_truncated(self):
        """Test building summary when truncated."""
        events = [{"type": "deploy", "trigger_count": 1}]
        summary = RhinoChangeEventsTool._build_summary(events, 100, 500, True)
        
        assert summary["truncated"] is True
        assert summary["event_groups"] == 100

    def test_build_summary_with_platforms(self):
        """Test building summary with platform counts."""
        events = [
            {"type": "deploy", "platform": "jenkins"},
            {"type": "deploy", "platform": "argocd"},
            {"type": "config", "platform": "jenkins"},
        ]
        summary = RhinoChangeEventsTool._build_summary(events, 3, 3, False)
        
        assert "by_platform" in summary
        assert summary["by_platform"]["jenkins"] == 2
        assert summary["by_platform"]["argocd"] == 1


class TestProcessEvents:
    """Tests for _process_events method."""

    @pytest.fixture
    def tool(self):
        """Create a RhinoChangeEventsTool."""
        return RhinoChangeEventsTool()

    def test_process_events_empty_body(self, tool):
        """Test processing empty body."""
        result = tool._process_events({})
        
        assert result["events"] == []
        assert result["summary"]["event_groups"] == 0

    def test_process_events_with_data_array(self, tool):
        """Test processing body with data array."""
        body = {
            "data": [
                {"eventId": "1", "type": "deploy"},
                {"eventId": "2", "type": "config"},
            ]
        }
        result = tool._process_events(body)
        
        assert len(result["events"]) == 2
        assert result["summary"]["event_groups"] == 2

    def test_process_events_with_nested_data(self, tool):
        """Test processing body with nested data structure."""
        body = {
            "data": {
                "total": 2,
                "data": [
                    {"eventId": "1", "type": "deploy"},
                    {"eventId": "2", "type": "config"},
                ]
            }
        }
        result = tool._process_events(body)
        
        assert len(result["events"]) == 2

    def test_process_events_limits_count(self, tool):
        """Test that events are limited to MAX_EVENTS."""
        body = {
            "data": [{"eventId": str(i), "type": "deploy"} for i in range(100)]
        }
        result = tool._process_events(body)
        
        # Default MAX_EVENTS is 50
        assert len(result["events"]) <= 50
        assert result["summary"]["truncated"] is True


class TestRhinoChangeEventsToolRun:
    """Tests for RhinoChangeEventsTool._run method."""

    @pytest.fixture
    def mock_rhino_client(self):
        """Create a mock Rhino APM client."""
        client = MagicMock()
        client.post_json = AsyncMock(return_value={
            "status": {"code": 0},
            "body": {"data": []}
        })
        return client

    @pytest.fixture
    def mock_appcenter_client(self):
        """Create a mock AppCenter client."""
        client = MagicMock()
        client.resolve_app_region_exact = AsyncMock(return_value="cn-shanghai")
        return client

    @pytest.mark.asyncio
    async def test_run_with_empty_app_name_returns_error(self):
        """Test that _run returns error when app_name is empty."""
        tool = RhinoChangeEventsTool()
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
        tool = RhinoChangeEventsTool(
            client=mock_rhino_client,
            appcenter_client=mock_appcenter_client,
        )
        result = await tool._run(
            start_time_ms=1700000000000,
            end_time_ms=1700003600000,
            app_name="test-app",
        )
        data = json.loads(result)
        
        assert "meta" in data
        assert data["meta"]["app_list"] == ["test-app"]
        assert data["meta"]["region"] == "cn-shanghai"

    @pytest.mark.asyncio
    async def test_run_with_app_list(self, mock_rhino_client, mock_appcenter_client):
        """Test _run with explicit app_list."""
        tool = RhinoChangeEventsTool(
            client=mock_rhino_client,
            appcenter_client=mock_appcenter_client,
        )
        result = await tool._run(
            start_time_ms=1700000000000,
            end_time_ms=1700003600000,
            app_name="app1",
            app_list=["app2"],
        )
        data = json.loads(result)
        
        assert data["meta"]["app_list"] == ["app1", "app2"]

    @pytest.mark.asyncio
    async def test_run_region_resolution_failure(self, mock_rhino_client, mock_appcenter_client):
        """Test _run when region resolution fails."""
        mock_appcenter_client.resolve_app_region_exact = AsyncMock(return_value=None)
        
        tool = RhinoChangeEventsTool(
            client=mock_rhino_client,
            appcenter_client=mock_appcenter_client,
        )
        result = await tool._run(
            start_time_ms=1700000000000,
            end_time_ms=1700003600000,
            app_name="test-app",
        )
        data = json.loads(result)
        
        assert data["ok"] is False
        assert "Failed to resolve region" in data["error"]

    @pytest.mark.asyncio
    async def test_run_api_error(self, mock_rhino_client, mock_appcenter_client):
        """Test _run handles API errors gracefully."""
        mock_rhino_client.post_json = AsyncMock(side_effect=Exception("API Error"))
        
        tool = RhinoChangeEventsTool(
            client=mock_rhino_client,
            appcenter_client=mock_appcenter_client,
        )
        result = await tool._run(
            start_time_ms=1700000000000,
            end_time_ms=1700003600000,
            app_name="test-app",
        )
        data = json.loads(result)
        
        assert "errors" in data
        assert len(data["errors"]) > 0


class TestEnrichReleaseOrders:
    """Tests for _enrich_release_orders method."""

    @pytest.fixture
    def tool(self):
        return RhinoChangeEventsTool()

    def _make_event(self, release_order_ids):
        return {
            "type": "代码发布",
            "platform": "CICD",
            "change_detail": {
                "after": {"display_name": "服务部署"},
                "releaseOrders": release_order_ids,
            },
        }

    def _mock_response(self, order_id):
        return httpx.Response(
            200,
            json={
                "status": {"code": 0},
                "body": {
                    "releaseOrder": {
                        "id": order_id,
                        "project": "test-project",
                        "module": "test-module",
                        "env": "prod",
                        "repo": "git@gitlab.example.com:backend/test.git",
                        "branch": "release/20260320-1",
                        "branch_last": "release/20260319-4",
                        "image": "release-20260320-1-abc123-20260320111413",
                        "diff_count": 5,
                        "status": 3,
                        "creator": "someone",
                    }
                },
            },
            request=httpx.Request("GET", f"https://aone-extra.fintopia.tech/api/v1/releaseOrder/getDetail?id={order_id}"),
        )

    @pytest.mark.asyncio
    @patch("atticus.tools.apm.change_events.dynamic_settings")
    async def test_enrich_replaces_ids_with_details(self, mock_settings, tool):
        """Test that bare IDs are replaced with detail objects."""
        mock_settings.apm_aone_extra_base_url = "https://aone-extra.fintopia.tech"
        events = [self._make_event([588280])]

        with patch("atticus.tools.apm.change_events.httpx.AsyncClient") as MockClient:
            mock_client = AsyncMock()
            mock_client.get = AsyncMock(return_value=self._mock_response(588280))
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock(return_value=False)
            MockClient.return_value = mock_client

            await tool._enrich_release_orders(events)

        orders = events[0]["change_detail"]["releaseOrders"]
        assert len(orders) == 1
        assert isinstance(orders[0], dict)
        assert orders[0]["id"] == 588280
        assert orders[0]["project"] == "test-project"
        assert orders[0]["branch"] == "release/20260320-1"
        assert orders[0]["image"] == "release-20260320-1-abc123-20260320111413"
        assert "diff_count" not in orders[0]
        assert "creator" not in orders[0]

    @pytest.mark.asyncio
    @patch("atticus.tools.apm.change_events.dynamic_settings")
    async def test_enrich_deduplicates_ids(self, mock_settings, tool):
        """Test that duplicate IDs across events are fetched only once."""
        mock_settings.apm_aone_extra_base_url = "https://aone-extra.fintopia.tech"
        events = [self._make_event([588280]), self._make_event([588280])]

        with patch("atticus.tools.apm.change_events.httpx.AsyncClient") as MockClient:
            mock_client = AsyncMock()
            mock_client.get = AsyncMock(return_value=self._mock_response(588280))
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock(return_value=False)
            MockClient.return_value = mock_client

            await tool._enrich_release_orders(events)

        assert mock_client.get.call_count == 1
        assert events[0]["change_detail"]["releaseOrders"][0]["id"] == 588280
        assert events[1]["change_detail"]["releaseOrders"][0]["id"] == 588280

    @pytest.mark.asyncio
    @patch("atticus.tools.apm.change_events.dynamic_settings")
    async def test_enrich_handles_api_error_gracefully(self, mock_settings, tool):
        """Test that API errors fall back to error objects."""
        mock_settings.apm_aone_extra_base_url = "https://aone-extra.fintopia.tech"
        events = [self._make_event([999999])]

        with patch("atticus.tools.apm.change_events.httpx.AsyncClient") as MockClient:
            mock_client = AsyncMock()
            mock_client.get = AsyncMock(side_effect=Exception("Connection refused"))
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock(return_value=False)
            MockClient.return_value = mock_client

            await tool._enrich_release_orders(events)

        orders = events[0]["change_detail"]["releaseOrders"]
        assert orders[0]["id"] == 999999
        assert "error" in orders[0]

    @pytest.mark.asyncio
    @patch("atticus.tools.apm.change_events.dynamic_settings")
    async def test_enrich_skips_when_no_base_url(self, mock_settings, tool):
        """Test that enrichment is skipped when base URL is not configured."""
        mock_settings.apm_aone_extra_base_url = ""
        events = [self._make_event([588280])]

        await tool._enrich_release_orders(events)

        assert events[0]["change_detail"]["releaseOrders"] == [588280]

    @pytest.mark.asyncio
    @patch("atticus.tools.apm.change_events.dynamic_settings")
    async def test_enrich_skips_events_without_release_orders(self, mock_settings, tool):
        """Test that events without releaseOrders are ignored."""
        mock_settings.apm_aone_extra_base_url = "https://aone-extra.fintopia.tech"
        events = [
            {"type": "配置变更", "platform": "配置中心", "change_detail": {"before": {}, "after": {}}},
            {"type": "配置变更", "platform": "CICD"},
        ]

        await tool._enrich_release_orders(events)

        assert "releaseOrders" not in events[0].get("change_detail", {})
        assert "change_detail" not in events[1]
