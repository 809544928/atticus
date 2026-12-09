"""Tests for business configuration parsers."""

import pytest

from atticus.business.parsers import (
    MCPServerConfig,
    normalize_mcp_server_configs,
    parse_mcp_server_config,
    parse_mcp_servers,
)


class TestMCPServerConfig:
    """Tests for MCPServerConfig dataclass."""

    def test_sse_server_config(self):
        """Test creating SSE type server config."""
        config = MCPServerConfig(
            name="my-server",
            type="sse",
            url="http://localhost:8080",
        )
        assert config.name == "my-server"
        assert config.type == "sse"
        assert config.url == "http://localhost:8080"
        assert config.command is None
        assert config.args == []
        assert config.env == {}

    def test_stdio_server_config(self):
        """Test creating stdio type server config."""
        config = MCPServerConfig(
            name="stdio-server",
            type="stdio",
            command="python",
            args=["-m", "my_module"],
            env={"API_KEY": "secret"},
        )
        assert config.name == "stdio-server"
        assert config.type == "stdio"
        assert config.command == "python"
        assert config.args == ["-m", "my_module"]
        assert config.env == {"API_KEY": "secret"}

    def test_default_values(self):
        """Test default values for optional fields."""
        config = MCPServerConfig(name="test", type="sse")
        assert config.url is None
        assert config.command is None
        assert config.args == []
        assert config.env == {}


class TestParseMCPServerConfig:
    """Tests for parse_mcp_server_config function."""

    def test_parse_sse_config(self):
        """Test parsing SSE server config from dict."""
        data = {
            "name": "my-server",
            "type": "sse",
            "url": "http://localhost:8080",
        }
        config = parse_mcp_server_config(data)
        assert config.name == "my-server"
        assert config.type == "sse"
        assert config.url == "http://localhost:8080"

    def test_parse_stdio_config(self):
        """Test parsing stdio server config from dict."""
        data = {
            "name": "stdio-server",
            "type": "stdio",
            "command": "node",
            "args": ["server.js"],
            "env": {"PORT": "3000"},
        }
        config = parse_mcp_server_config(data)
        assert config.name == "stdio-server"
        assert config.type == "stdio"
        assert config.command == "node"
        assert config.args == ["server.js"]
        assert config.env == {"PORT": "3000"}

    def test_parse_http_config_with_headers(self):
        """带 headers 的 http MCP 应被解析保留（鉴权所需）."""
        data = {
            "name": "lumina",
            "type": "streamableHttp",
            "url": "https://example/mcp/sql",
            "headers": {"X-API-Key": "secret"},
        }
        config = parse_mcp_server_config(data)
        assert config.url == "https://example/mcp/sql"
        assert config.headers == {"X-API-Key": "secret"}

    def test_parse_config_without_headers_defaults_empty(self):
        """无 headers 字段时默认空 dict."""
        data = {"name": "tapd", "type": "streamableHttp", "url": "https://example/tapd"}
        config = parse_mcp_server_config(data)
        assert config.headers == {}

    def test_parse_with_missing_name(self):
        """Test parsing config with missing name defaults to empty string."""
        data = {
            "type": "sse",
            "url": "http://localhost:8080",
        }
        config = parse_mcp_server_config(data)
        assert config.name == ""

    def test_parse_with_missing_type_defaults_to_sse(self):
        """Test parsing config with missing type defaults to 'sse'."""
        data = {
            "name": "my-server",
            "url": "http://localhost:8080",
        }
        config = parse_mcp_server_config(data)
        assert config.type == "sse"

    def test_parse_with_empty_dict(self):
        """Test parsing empty dict."""
        data = {}
        config = parse_mcp_server_config(data)
        assert config.name == ""
        assert config.type == "sse"
        assert config.url is None

    def test_parse_with_extra_fields(self):
        """Test parsing config with extra fields (should be ignored)."""
        data = {
            "name": "my-server",
            "type": "sse",
            "url": "http://localhost:8080",
            "extra_field": "ignored",
        }
        config = parse_mcp_server_config(data)
        assert config.name == "my-server"
        # Extra field should not cause an error


class TestParseMCPServers:
    """Tests for parse_mcp_servers function."""

    def test_parse_list_of_dicts(self):
        """Test parsing list of dict configs."""
        raw = [
            {"name": "server1", "type": "sse", "url": "http://localhost:8080"},
            {"name": "server2", "type": "stdio", "command": "python"},
        ]
        configs = parse_mcp_servers(raw)
        assert len(configs) == 2
        assert configs[0].name == "server1"
        assert configs[1].name == "server2"

    def test_parse_list_with_mcp_server_configs(self):
        """Test parsing list that already contains MCPServerConfig objects."""
        raw = [
            MCPServerConfig(name="existing", type="sse"),
            {"name": "new", "type": "stdio", "command": "node"},
        ]
        configs = parse_mcp_servers(raw)
        assert len(configs) == 2
        assert configs[0].name == "existing"
        assert configs[1].name == "new"

    def test_parse_filters_empty_names(self):
        """Test that configs with empty names are filtered out."""
        raw = [
            {"name": "valid", "type": "sse"},
            {"name": "", "type": "sse"},  # Should be filtered
            {"type": "stdio"},  # Name missing, defaults to "", should be filtered
        ]
        configs = parse_mcp_servers(raw)
        assert len(configs) == 1
        assert configs[0].name == "valid"

    def test_parse_empty_list(self):
        """Test parsing empty list."""
        raw = []
        configs = parse_mcp_servers(raw)
        assert configs == []

    def test_parse_with_non_dict_items(self):
        """Test parsing list with non-dict items (should be skipped)."""
        raw = [
            {"name": "valid", "type": "sse"},
            "not a dict",  # Should be skipped
            123,  # Should be skipped
            None,  # Should be skipped
        ]
        configs = parse_mcp_servers(raw)
        assert len(configs) == 1
        assert configs[0].name == "valid"


class TestNormalizeMCPServerConfigs:
    """Tests for normalize_mcp_server_configs function."""

    def test_normalize_simple_list(self):
        """Test normalizing simple list of configs."""
        raw = [
            {"name": "server1", "type": "sse", "url": "http://localhost:8080"},
        ]
        configs = normalize_mcp_server_configs(raw)
        assert len(configs) == 1
        assert configs[0].name == "server1"

    def test_normalize_nested_mcp_servers(self):
        """Test normalizing configs with nested mcpServers structure."""
        raw = [
            {
                "mcpServers": {
                    "server1": {"type": "sse", "url": "http://localhost:8080"},
                    "server2": {"type": "stdio", "command": "python"},
                }
            }
        ]
        configs = normalize_mcp_server_configs(raw)
        assert len(configs) == 2
        names = {c.name for c in configs}
        assert "server1" in names
        assert "server2" in names

    def test_normalize_mixed_formats(self):
        """Test normalizing mixed formats."""
        raw = [
            {"name": "simple", "type": "sse"},
            {
                "mcpServers": {
                    "nested": {"type": "stdio", "command": "node"},
                }
            },
        ]
        configs = normalize_mcp_server_configs(raw)
        assert len(configs) == 2
        names = {c.name for c in configs}
        assert "simple" in names
        assert "nested" in names

    def test_normalize_nested_with_existing_name(self):
        """Test normalizing nested config where config already has name."""
        raw = [
            {
                "mcpServers": {
                    "key_name": {"name": "actual_name", "type": "sse"},
                }
            }
        ]
        configs = normalize_mcp_server_configs(raw)
        assert len(configs) == 1
        # If config already has a name, it should be preserved
        assert configs[0].name == "actual_name"

    def test_normalize_nested_without_name(self):
        """Test normalizing nested config where name comes from key."""
        raw = [
            {
                "mcpServers": {
                    "key_name": {"type": "sse", "url": "http://localhost"},
                }
            }
        ]
        configs = normalize_mcp_server_configs(raw)
        assert len(configs) == 1
        # Name should come from the key
        assert configs[0].name == "key_name"

    def test_normalize_empty_list(self):
        """Test normalizing empty list."""
        raw = []
        configs = normalize_mcp_server_configs(raw)
        assert configs == []

    def test_normalize_filters_empty_names(self):
        """Test that configs with empty names are filtered."""
        raw = [
            {"name": "valid", "type": "sse"},
            {"type": "sse"},  # No name, should be filtered
        ]
        configs = normalize_mcp_server_configs(raw)
        assert len(configs) == 1
        assert configs[0].name == "valid"

    def test_normalize_mcp_servers_not_dict(self):
        """Test normalizing when mcpServers value is not a dict."""
        raw = [
            {"mcpServers": "not a dict"},
            {"name": "valid", "type": "sse"},
        ]
        configs = normalize_mcp_server_configs(raw)
        assert len(configs) == 1
        assert configs[0].name == "valid"

    def test_normalize_nested_cfg_not_dict(self):
        """Test normalizing when nested config is not a dict."""
        raw = [
            {
                "mcpServers": {
                    "server1": "not a dict",
                    "server2": {"type": "sse", "url": "http://localhost"},
                }
            }
        ]
        configs = normalize_mcp_server_configs(raw)
        assert len(configs) == 1
        assert configs[0].name == "server2"
