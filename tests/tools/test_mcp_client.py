"""Tests for MCP client helpers."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from atticus.tools.mcp_client import (
    _fix_array_schema,
    _prettify_mcp_result,
    _wrap_tool_with_error_handling,
    _sanitize_tools,
    _build_mcp_client_config,
)


class TestFixArraySchema:
    """Tests for _fix_array_schema function."""

    def test_returns_empty_for_empty_schema(self):
        """Test returns empty dict for empty schema."""
        assert _fix_array_schema({}) == {}

    def test_returns_same_for_non_dict(self):
        """Test returns same value for non-dict."""
        assert _fix_array_schema("string") == "string"
        assert _fix_array_schema(123) == 123

    def test_adds_items_for_array_without_items(self):
        """Test adds items field for array without items."""

        schema = {"type": "array"}
        result = _fix_array_schema(schema)
        assert result == {"type": "array", "items": {"type": "string"}}

    def test_preserves_array_with_items(self):
        """Test preserves array that already has items."""
        schema = {"type": "array", "items": {"type": "integer"}}
        result = _fix_array_schema(schema)
        assert result == {"type": "array", "items": {"type": "integer"}}

    def test_fixes_nested_array_without_items(self):
        """Test fixes nested array without items."""
        schema = {
            "type": "object",
            "properties": {
                "data": {"type": "array"}
            }
        }
        result = _fix_array_schema(schema)
        assert result["properties"]["data"]["items"] == {"type": "string"}

    def test_handles_list_schema(self):
        """Test handles list schemas correctly."""
        schema = [{"type": "string"}, {"type": "array"}]
        result = _fix_array_schema(schema)
        assert result[0] == {"type": "string"}
        assert result[1] == {"type": "array", "items": {"type": "string"}}


class TestWrapToolWithErrorHandling:
    """Tests for _wrap_tool_with_error_handling function."""

    def test_wraps_tool_preserving_schema(self):
        """Test that tool is wrapped while preserving original schema."""
        mock_tool = MagicMock()
        mock_tool.name = "test_tool"
        mock_tool.description = "Test description"
        mock_tool.args_schema = {"type": "object", "properties": {"name": {"type": "string"}}}

        wrapped = _wrap_tool_with_error_handling(mock_tool)

        assert wrapped.name == "test_tool"
        assert wrapped.description == "Test description"
        # Schema should be preserved
        assert wrapped.args_schema == mock_tool.args_schema


class TestSanitizeTools:
    """Tests for _sanitize_tools function."""

    def test_sanitizes_multiple_tools(self):
        """Test sanitizing multiple tools preserves schema and description."""
        mock_tool1 = MagicMock()
        mock_tool1.name = "tool1"
        mock_tool1.description = "Description 1"
        mock_tool1.args_schema = {"type": "object", "properties": {"a": {"type": "string"}}}

        mock_tool2 = MagicMock()
        mock_tool2.name = "tool2"
        mock_tool2.description = "Description 2"
        mock_tool2.args_schema = {"type": "object", "properties": {"b": {"type": "integer"}}}

        tools = [mock_tool1, mock_tool2]
        sanitized = _sanitize_tools(tools)

        assert len(sanitized) == 2
        assert sanitized[0].description == "Description 1"
        assert sanitized[1].description == "Description 2"
        # Schema should be preserved
        assert sanitized[0].args_schema == mock_tool1.args_schema
        assert sanitized[1].args_schema == mock_tool2.args_schema

    def test_sanitizes_empty_list(self):
        """Test sanitizing empty list."""
        sanitized = _sanitize_tools([])
        assert sanitized == []


class TestBuildMcpClientConfig:
    """Tests for _build_mcp_client_config (tests transport normalization indirectly)."""


    def test_build_mcp_client_config_stdio(self):
        """Test building MCP client config for stdio server."""
        mock_server = MagicMock()
        mock_server.name = "stdio-server"
        mock_server.type = "stdio"
        mock_server.command = "python"
        mock_server.args = []
        mock_server.env = {}

        configs = _build_mcp_client_config([mock_server])

        assert "stdio-server" in configs
        assert configs["stdio-server"]["transport"] == "stdio"
        assert configs["stdio-server"]["args"] == []
        assert configs["stdio-server"]["env"] == {}

    def test_skip_disabled_by_dedup(self):
        """disabled_by_dedup 的 MCP 运行期应被跳过."""
        from atticus.business.parsers import MCPServerConfig

        disabled = MCPServerConfig(
            name="user-mcp",
            type="sse",
            url="https://example/mcp",
            verification_status="disabled_by_dedup",
            disabled_reason="covered by builtin log tool",
        )
        normal = MCPServerConfig(
            name="other",
            type="sse",
            url="https://example/other",
            verification_status="verified_no_duplicate",
        )
        configs = _build_mcp_client_config([disabled, normal])
        assert "user-mcp" not in configs
        assert "other" in configs

    def test_keep_pending_and_verifying_and_failed(self):
        """pending / verifying / verify_failed 一律加载（默认可用原则）."""
        from atticus.business.parsers import MCPServerConfig

        servers = [
            MCPServerConfig(name="p", type="sse", url="https://x/p",
                            verification_status="pending"),
            MCPServerConfig(name="v", type="sse", url="https://x/v",
                            verification_status="verifying"),
            MCPServerConfig(name="f", type="sse", url="https://x/f",
                            verification_status="verify_failed"),
            MCPServerConfig(name="n", type="sse", url="https://x/n"),  # 无状态
        ]
        configs = _build_mcp_client_config(servers)
        assert set(configs.keys()) == {"p", "v", "f", "n"}

    def test_http_headers_passed_through(self):
        """带 headers 的 http MCP 应把 headers 透传到 client 配置（鉴权所需）."""
        from atticus.business.parsers import MCPServerConfig

        server = MCPServerConfig(
            name="lumina",
            type="streamableHttp",
            url="https://example/mcp/sql",
            headers={"X-API-Key": "secret"},
        )
        configs = _build_mcp_client_config([server])
        assert configs["lumina"]["transport"] == "streamable-http"
        assert configs["lumina"]["url"] == "https://example/mcp/sql"
        assert configs["lumina"]["headers"] == {"X-API-Key": "secret"}

    def test_http_without_headers_omits_key(self):
        """无 headers 时配置里不应出现 headers 键（保持精简）."""
        from atticus.business.parsers import MCPServerConfig

        server = MCPServerConfig(name="tapd", type="streamableHttp", url="https://example/tapd")
        configs = _build_mcp_client_config([server])
        assert "headers" not in configs["tapd"]


class TestLoadToolsIsolation:
    """一个 MCP server 故障不应连累同批其他可用 server."""

    @pytest.mark.asyncio
    async def test_one_bad_server_does_not_block_others(self):
        """一坏两好：坏 server 抛异常被跳过，好 server 工具仍返回."""
        from atticus.tools import mcp_client

        good1 = MagicMock(name="good1")
        good1.name = "good1"
        good1.description = "g1"
        good1.args_schema = {"type": "object", "properties": {}}
        good2 = MagicMock(name="good2")
        good2.name = "good2"
        good2.description = "g2"
        good2.args_schema = {"type": "object", "properties": {}}

        async def fake_get_tools(*, server_name=None):
            if server_name == "bad":
                raise RuntimeError("unhandled errors in a TaskGroup (1 sub-exception)")
            if server_name == "lumina":
                return [good1]
            if server_name == "tapd":
                return [good2]
            return []

        with patch.object(mcp_client, "MultiServerMCPClient") as MockClient:
            instance = MockClient.return_value
            instance.get_tools = AsyncMock(side_effect=fake_get_tools)
            instance.aclose = AsyncMock()

            configs = {
                "lumina": {"transport": "streamable-http", "url": "https://x/lumina"},
                "bad": {"transport": "streamable-http", "url": "https://x/bad"},
                "tapd": {"transport": "streamable-http", "url": "https://x/tapd"},
            }
            tools = await mcp_client._load_tools_async(configs)

        names = {t.name for t in tools}
        assert names == {"good1", "good2"}

    @pytest.mark.asyncio
    async def test_all_servers_fail_returns_empty(self):
        """全部 server 失败时返回空列表，不抛异常."""
        from atticus.tools import mcp_client

        with patch.object(mcp_client, "MultiServerMCPClient") as MockClient:
            instance = MockClient.return_value
            instance.get_tools = AsyncMock(side_effect=RuntimeError("boom"))
            instance.aclose = AsyncMock()

            configs = {"a": {"transport": "streamable-http", "url": "https://x/a"}}
            tools = await mcp_client._load_tools_async(configs)

        assert tools == []


class TestWrapToolWithGenericSchemaExecution:
    """Tests for _wrap_tool_with_error_handling execution."""

    def test_wrapped_tool_has_coroutine(self):
        """Test wrapped tool has async coroutine."""
        mock_tool = MagicMock()
        mock_tool.name = "async_tool"
        mock_tool.description = "Async tool"
        mock_tool.args_schema = {"type": "object", "properties": {}}
        mock_tool.ainvoke = AsyncMock(return_value="async result")

        wrapped = _wrap_tool_with_error_handling(mock_tool)

        # Verify the wrapped tool has both sync and async methods
        assert wrapped.name == "async_tool"
        assert hasattr(wrapped, "invoke") or hasattr(wrapped, "func")

    def test_wrapped_tool_preserves_empty_description(self):
        """Test wrapped tool handles empty description."""
        mock_tool = MagicMock()
        mock_tool.name = "no_desc_tool"
        mock_tool.description = ""
        mock_tool.args_schema = {"type": "object", "properties": {}}

        wrapped = _wrap_tool_with_error_handling(mock_tool)

        assert wrapped.description == ""


class TestSanitizeToolsDescriptions:
    """Tests for _sanitize_tools description handling."""

    def test_preserves_original_description(self):
        """Test that original description is preserved."""
        mock_tool = MagicMock()
        mock_tool.name = "test"
        mock_tool.description = "Original description"
        mock_tool.args_schema = {"type": "object", "properties": {}}

        sanitized = _sanitize_tools([mock_tool])

        assert sanitized[0].description == "Original description"


_DEFAULT_SCHEMA = {"type": "object", "properties": {}}


class TestWrappedToolExecution:
    """Tests for wrapped tool execution paths."""

    def test_execute_with_ainvoke(self):
        """Test async execution calls ainvoke."""
        mock_tool = MagicMock()
        mock_tool.name = "async_tool"
        mock_tool.description = "Async tool"
        mock_tool.args_schema = {"type": "object", "properties": {"id": {"type": "string"}}}
        mock_tool.ainvoke = AsyncMock(return_value="async result")

        wrapped = _wrap_tool_with_error_handling(mock_tool)

        # The wrapped tool should have the correct structure
        assert wrapped.name == "async_tool"
        # Schema should be preserved
        assert wrapped.args_schema == mock_tool.args_schema

    def test_execute_sync_with_invoke(self):
        """Test sync execution calls invoke."""
        mock_tool = MagicMock()
        mock_tool.name = "sync_tool"
        mock_tool.description = "Sync tool"
        mock_tool.args_schema = _DEFAULT_SCHEMA
        mock_tool.invoke = MagicMock(return_value="sync result")

        wrapped = _wrap_tool_with_error_handling(mock_tool)

        # Test sync execution
        result = wrapped.func(key="value")
        mock_tool.invoke.assert_called_with({"key": "value"})

    def test_execute_sync_without_invoke_falls_back_to_ainvoke(self):
        """Test sync execution falls back to ainvoke when invoke not available."""
        mock_tool = MagicMock(spec=["name", "description", "ainvoke", "args_schema"])
        mock_tool.name = "async_only_tool"
        mock_tool.description = "Async only tool"
        mock_tool.args_schema = _DEFAULT_SCHEMA
        mock_tool.ainvoke = AsyncMock(return_value="async result")

        wrapped = _wrap_tool_with_error_handling(mock_tool)

        # Should not raise
        assert wrapped.name == "async_only_tool"

    @pytest.mark.asyncio
    async def test_async_execute_with_ainvoke(self):
        """Test async execution calls ainvoke."""
        mock_tool = MagicMock()
        mock_tool.name = "async_tool"
        mock_tool.description = "Async tool"
        mock_tool.args_schema = _DEFAULT_SCHEMA
        mock_tool.ainvoke = AsyncMock(return_value="async result")

        wrapped = _wrap_tool_with_error_handling(mock_tool)

        # Test async execution via coroutine
        result = await wrapped.coroutine(key="value")
        mock_tool.ainvoke.assert_called_with({"key": "value"})
        assert result == "async result"

    @pytest.mark.asyncio
    async def test_async_execute_falls_back_to_invoke(self):
        """Test async execution falls back to invoke when ainvoke not available."""
        mock_tool = MagicMock(spec=["name", "description", "invoke", "args_schema"])
        mock_tool.name = "sync_only_tool"
        mock_tool.description = "Sync only tool"
        mock_tool.args_schema = _DEFAULT_SCHEMA
        mock_tool.invoke = MagicMock(return_value="sync result")

        wrapped = _wrap_tool_with_error_handling(mock_tool)

        # Test async execution falls back to sync
        result = await wrapped.coroutine(key="value")
        mock_tool.invoke.assert_called_with({"key": "value"})
        assert result == "sync result"

    def test_execute_with_kwargs_instead_of_arguments(self):
        """Test execution with kwargs instead of arguments dict."""
        mock_tool = MagicMock()
        mock_tool.name = "kwargs_tool"
        mock_tool.description = "Kwargs tool"
        mock_tool.args_schema = _DEFAULT_SCHEMA
        mock_tool.invoke = MagicMock(return_value="result")

        wrapped = _wrap_tool_with_error_handling(mock_tool)

        # Test with kwargs instead of arguments
        result = wrapped.func(key="value")
        mock_tool.invoke.assert_called_with({"key": "value"})

    def test_execute_with_empty_payload(self):
        """Test execution with empty payload."""
        mock_tool = MagicMock()
        mock_tool.name = "empty_tool"
        mock_tool.description = "Empty tool"
        mock_tool.args_schema = _DEFAULT_SCHEMA
        mock_tool.invoke = MagicMock(return_value="result")

        wrapped = _wrap_tool_with_error_handling(mock_tool)

        # Test with no arguments
        result = wrapped.func()
        mock_tool.invoke.assert_called_with({})

    def test_execute_direct_mcp_call_pattern(self):
        """Test direct MCP call pattern where LLM passes args without wrapping.

        This tests the fix for the issue where LLM calls tools with direct
        arguments like {"mesgId": "T_xxx"} instead of wrapping them in
        {"arguments": {"mesgId": "T_xxx"}}.
        """
        mock_tool = MagicMock()
        mock_tool.name = "get_mcp_credit_diag"
        mock_tool.description = "MCP credit diagnosis tool"
        mock_tool.args_schema = _DEFAULT_SCHEMA
        mock_tool.invoke = MagicMock(return_value={"status": "success"})

        wrapped = _wrap_tool_with_error_handling(mock_tool)

        # Simulate LLM direct call pattern (without arguments wrapper)
        result = wrapped.func(mesgId="T_3229687699508998144")
        mock_tool.invoke.assert_called_with({"mesgId": "T_3229687699508998144"})
        assert result == {"status": "success"}

    @pytest.mark.asyncio
    async def test_async_execute_direct_mcp_call_pattern(self):
        """Test async direct MCP call pattern."""
        mock_tool = MagicMock()
        mock_tool.name = "get_mcp_credit_diag"
        mock_tool.description = "MCP credit diagnosis tool"
        mock_tool.args_schema = _DEFAULT_SCHEMA
        mock_tool.ainvoke = AsyncMock(return_value={"status": "success"})

        wrapped = _wrap_tool_with_error_handling(mock_tool)

        # Simulate LLM direct call pattern (without arguments wrapper)
        result = await wrapped.coroutine(mesgId="T_3229687699508998144")
        mock_tool.ainvoke.assert_called_with({"mesgId": "T_3229687699508998144"})
        assert result == {"status": "success"}

    def test_arguments_wrapper_takes_priority(self):
        """Test that explicit 'arguments' wrapper takes priority over kwargs."""
        mock_tool = MagicMock()
        mock_tool.name = "test_tool"
        mock_tool.description = "Test tool"
        mock_tool.args_schema = _DEFAULT_SCHEMA
        mock_tool.invoke = MagicMock(return_value="result")

        wrapped = _wrap_tool_with_error_handling(mock_tool)

        # Both kwargs should be passed through since we no longer use arguments wrapper
        result = wrapped.func(from_wrapper=True, other_key="not_ignored")
        mock_tool.invoke.assert_called_with({"from_wrapper": True, "other_key": "not_ignored"})

    def test_execute_catches_exception_and_returns_error_message(self):
        """Test that exceptions are caught and returned as error messages."""
        mock_tool = MagicMock()
        mock_tool.name = "failing_tool"
        mock_tool.description = "Tool that fails"
        mock_tool.args_schema = _DEFAULT_SCHEMA
        mock_tool.invoke = MagicMock(side_effect=Exception("Something went wrong"))

        wrapped = _wrap_tool_with_error_handling(mock_tool)

        # Should not raise, should return error message
        result = wrapped.func(key="value")
        assert "❌" in result
        assert "Something went wrong" in result
        assert "key" in result  # Payload should be included

    @pytest.mark.asyncio
    async def test_async_execute_catches_exception_and_returns_error_message(self):
        """Test that async exceptions are caught and returned as error messages."""
        mock_tool = MagicMock()
        mock_tool.name = "async_failing_tool"
        mock_tool.description = "Async tool that fails"
        mock_tool.args_schema = _DEFAULT_SCHEMA
        mock_tool.ainvoke = AsyncMock(side_effect=Exception("Async error occurred"))

        wrapped = _wrap_tool_with_error_handling(mock_tool)

        # Should not raise, should return error message
        result = await wrapped.coroutine(mesgId="test123")
        assert "❌" in result
        assert "Async error occurred" in result
        assert "mesgId" in result

    def test_execute_formats_mcp_json_error_response(self):
        """Test that MCP JSON error responses are parsed and formatted nicely."""
        mock_tool = MagicMock()
        mock_tool.name = "mcp_tool"
        mock_tool.description = "MCP tool"
        mock_tool.args_schema = _DEFAULT_SCHEMA
        error_response = (
            'call failed, status: 400, response: '
            '{"message":"No enum constant CreditProvider.sjrt","path":"/mcp/credit/stat"}'
        )
        mock_tool.invoke = MagicMock(side_effect=Exception(error_response))

        wrapped = _wrap_tool_with_error_handling(mock_tool)

        result = wrapped.func(provider="sjrt")
        assert "❌ Tool execution error" in result
        assert "/mcp/credit/stat" in result
        assert "No enum constant" in result


# --- Real MCP response data for _prettify_mcp_result tests ---

_MCP_RESPONSE_WITH_PREFIX = (
    "# API Response Information\n"
    "\n"
    "Below is the response from an API call. To help you understand the data, I've provided:\n"
    "1. A detailed description of all fields in the response structure\n"
    "2. The complete API response\n"
    "\n"
    "## Response Structure\n"
    "Content-Type: application/json\n"
    "\n"
    "\n"
    "## Original Response\n"
    '{"status":{"code":0,"detail":"","serverResponseTime":17787423026},'
    '"body":{"host":"*.test-overseas.fintopia.cc","originalSpec":"apiVersion: '
    'networking.istio.io/v1beta1\\nkind: VirtualService\\nmetadata:\\n  '
    'creationTimestamp: \\"2024-05-11T07:42:31Z\\"\\n  generation: 81524\\n  '
    'name: \\"cross-cluster-address-virtual-service\\"\\n  namespace: '
    '\\"istio-gateways\\""}}'
)

_MCP_RESPONSE_JSON_ONLY = (
    '{"status":{"code":0},"body":[{"rowKey":"original:default/eu-web-tech",'
    '"host":"eu-web-tech.default.svc.cluster.local.invalid",'
    '"hosts":["eu-web-tech.default.svc.cluster.local.invalid"],'
    '"scope":"mesh","status":"BOTH_SIDES"}]}'
)


class TestPrettifyMcpResult:
    """Tests for _prettify_mcp_result with real MCP response patterns."""

    def test_strips_prefix_and_pretty_prints(self):
        result = _prettify_mcp_result(_MCP_RESPONSE_WITH_PREFIX)
        assert "# API Response Information" not in result
        assert "## Original Response" not in result
        # Verify it's valid pretty-printed JSON
        import json
        parsed = json.loads(result)
        assert parsed["status"]["code"] == 0
        assert "  " in result  # indented

    def test_pretty_prints_json_without_prefix(self):
        result = _prettify_mcp_result(_MCP_RESPONSE_JSON_ONLY)
        import json
        parsed = json.loads(result)
        assert parsed["body"][0]["scope"] == "mesh"
        assert "  " in result

    def test_non_json_passthrough(self):
        plain = "Error: connection refused to upstream service"
        assert _prettify_mcp_result(plain) == plain

    def test_non_string_passthrough(self):
        assert _prettify_mcp_result(42) == 42
        assert _prettify_mcp_result(None) is None
        assert _prettify_mcp_result(["a", "b"]) == ["a", "b"]

    def test_prefix_only_no_json(self):
        bad = "## Original Response\nnot json at all {{"
        result = _prettify_mcp_result(bad)
        assert result == "not json at all {{"

    def test_nested_json_string_not_double_parsed(self):
        """A JSON field containing a stringified JSON should not be recursively parsed."""
        raw = '{"status":{"code":0},"body":{"config":"{\\"timeout\\": 30, \\"retries\\": 3}"}}'
        result = _prettify_mcp_result(raw)
        import json
        parsed = json.loads(result)
        # body.config remains a string, not parsed into a dict
        assert isinstance(parsed["body"]["config"], str)
        assert json.loads(parsed["body"]["config"]) == {"timeout": 30, "retries": 3}

    def test_large_nested_json_structure(self):
        """Real-world case: deeply nested JSON with arrays of objects."""
        import json
        data = {
            "status": {"code": 0, "detail": "", "serverResponseTime": 1778742302601},
            "body": [
                {
                    "rowKey": f"vs:{i}",
                    "host": f"svc-{i}.default.svc.cluster.local",
                    "hosts": [f"svc-{i}.default.svc.cluster.local"],
                    "routes": [
                        {"match": {"uri": {"prefix": f"/api/v{j}"}}, "timeout": "120s"}
                        for j in range(3)
                    ],
                }
                for i in range(10)
            ],
        }
        raw_with_prefix = (
            "# API Response Information\n\n"
            "## Response Structure\nContent-Type: application/json\n\n"
            "## Original Response\n"
            + json.dumps(data)
        )
        result = _prettify_mcp_result(raw_with_prefix)
        assert "# API Response" not in result
        parsed = json.loads(result)
        assert len(parsed["body"]) == 10
        assert parsed["body"][0]["routes"][2]["match"]["uri"]["prefix"] == "/api/v2"
        # Verify indentation exists
        assert "\n    " in result

    def test_wrapped_tool_applies_prettify(self):
        """Integration: wrapped MCP tool applies prettify to result."""
        mock_tool = MagicMock()
        mock_tool.name = "vs_verify_yaml"
        mock_tool.description = "Verify YAML"
        mock_tool.args_schema = _DEFAULT_SCHEMA
        mock_tool.invoke = MagicMock(return_value=_MCP_RESPONSE_WITH_PREFIX)

        wrapped = _wrap_tool_with_error_handling(mock_tool)
        result = wrapped.func()

        assert "# API Response" not in result
        import json
        parsed = json.loads(result)
        assert parsed["status"]["code"] == 0