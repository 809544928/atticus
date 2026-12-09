"""Tests for business config module."""

from unittest.mock import AsyncMock, patch

import pytest

from atticus.business.config import (
    BusinessConfig,
    get_business_config,
)


class TestBusinessConfig:
    """Tests for BusinessConfig dataclass."""

    def test_creation_with_defaults(self):
        config = BusinessConfig(agent_name="test-app")

        assert config.agent_name == "test-app"
        assert config.description == ""
        assert config.feishu_root_node is None
        assert config.metrics_sources == []
        assert config.mcp_servers == []
        assert config.analysis_guidelines is None
        assert config.domain_knowledge is None

    def test_creation_with_all_fields(self):
        config = BusinessConfig(
            agent_name="order-service",
            description="Order processing service",
            feishu_root_node="node-123",
            metrics_sources=[{"name": "prometheus", "type": "prometheus"}],
            mcp_servers=[{"name": "grafana", "type": "sse", "url": "http://localhost:3000"}],
            analysis_guidelines="Custom analysis guidelines",
            domain_knowledge="https://xxx.feishu.cn/wiki/abc",
        )

        assert config.agent_name == "order-service"
        assert config.description == "Order processing service"
        assert config.feishu_root_node == "node-123"
        assert len(config.metrics_sources) == 1
        assert len(config.mcp_servers) == 1
        assert config.analysis_guidelines == "Custom analysis guidelines"
        assert config.domain_knowledge == "https://xxx.feishu.cn/wiki/abc"


class TestBusinessConfigHash:
    """Tests for BusinessConfig.config_hash method."""

    def test_hash_returns_string(self):
        config = BusinessConfig(agent_name="test-app")
        result = config.config_hash()

        assert isinstance(result, str)
        assert len(result) == 32

    def test_same_config_same_hash(self):
        config1 = BusinessConfig(agent_name="test-app", description="Test")
        config2 = BusinessConfig(agent_name="test-app", description="Test")

        assert config1.config_hash() == config2.config_hash()

    def test_different_config_different_hash(self):
        config1 = BusinessConfig(agent_name="app1")
        config2 = BusinessConfig(agent_name="app2")

        assert config1.config_hash() != config2.config_hash()

    def test_hash_changes_with_any_field(self):
        base = BusinessConfig(agent_name="test-app")

        assert base.config_hash() != BusinessConfig(
            agent_name="test-app", description="changed"
        ).config_hash()

        assert base.config_hash() != BusinessConfig(
            agent_name="test-app", feishu_root_node="node-123"
        ).config_hash()


class TestBusinessConfigGetDeepagentSubagents:
    """Tests for BusinessConfig.get_deepagent_subagents method (async)."""

    @pytest.mark.asyncio
    async def test_returns_list(self):
        config = BusinessConfig(agent_name="test-app")

        with patch("atticus.agents.prompt_template.domain_knowledge_loader.resolve_domain_knowledge_content", new_callable=AsyncMock, return_value=None):
            with patch("atticus.business.config.build_custom_analysis_subagents", return_value=[]):
                result = await config.get_deepagent_subagents()

                assert isinstance(result, list)

    @pytest.mark.asyncio
    async def test_passes_combined_prompt_to_builder(self):
        config = BusinessConfig(
            agent_name="test-app",
            metrics_sources=[{"name": "prometheus"}],
            mcp_servers=[{"name": "grafana"}],
            analysis_guidelines="Guidelines text",
            domain_knowledge="Plain domain text",
        )

        with patch("atticus.agents.prompt_template.domain_knowledge_loader.resolve_domain_knowledge_content", new_callable=AsyncMock, return_value="Resolved domain"):
            with patch("atticus.business.config.build_custom_analysis_subagents") as mock_builder:
                mock_builder.return_value = []
                await config.get_deepagent_subagents()

                mock_builder.assert_called_once()
                call_kw = mock_builder.call_args[1]
                assert call_kw["metrics_sources"] == config.metrics_sources
                assert call_kw["mcp_servers"] == config.mcp_servers
                assert "Guidelines text" in call_kw["prompt"]
                assert "Resolved domain" in call_kw["prompt"]


class TestGetBusinessConfig:
    """Tests for get_business_config function."""

    @pytest.mark.asyncio
    async def test_returns_none_when_not_found(self):
        with patch("atticus.infra.agent_config_store.AgentConfigStore") as MockStore:
            MockStore.return_value.get_config = AsyncMock(return_value=None)
            result = await get_business_config("nonexistent-app")

        assert result is None

    @pytest.mark.asyncio
    async def test_returns_config_when_found(self):
        with patch("atticus.infra.agent_config_store.AgentConfigStore") as MockStore:
            MockStore.return_value.get_config = AsyncMock(return_value={
                "agent_name": "test-app",
                "description": "Test description",
                "feishu_root_link": "node-123",
                "metrics_sources": [],
                "mcp_servers": [],
                "prompt": None,
            })
            result = await get_business_config("test-app")

        assert result is not None
        assert isinstance(result, BusinessConfig)
        assert result.agent_name == "test-app"
        assert result.description == "Test description"
        assert result.feishu_root_node == "node-123"

    @pytest.mark.asyncio
    async def test_uses_default_when_agent_name_is_none(self):
        with patch("atticus.infra.agent_config_store.AgentConfigStore") as MockStore:
            mock_get = AsyncMock(return_value=None)
            MockStore.return_value.get_config = mock_get
            await get_business_config(None)

        mock_get.assert_called_once_with("default")

    @pytest.mark.asyncio
    async def test_parses_prompt_json(self):
        with patch("atticus.infra.agent_config_store.AgentConfigStore") as MockStore:
            MockStore.return_value.get_config = AsyncMock(return_value={
                "agent_name": "test-app",
                "description": "",
                "prompt": '{"analysis_guidelines": "guide", "domain_knowledge": "domain"}',
            })
            result = await get_business_config("test-app")

        assert result is not None
        assert result.analysis_guidelines == "guide"
        assert result.domain_knowledge == "domain"
