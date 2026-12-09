"""Tests for Feishu MCP tools."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import atticus.tools.feishu_mcp.tools as feishu_tools_module
from atticus.tools.feishu_mcp.tools import (
    get_client,
    _get_space_id,
    _node_token_from_wiki_link,
)


class TestNodeTokenFromWikiLink:
    """Tests for _node_token_from_wiki_link."""

    def test_extracts_from_full_url(self):
        """Full wiki URL returns token after /wiki/."""
        assert _node_token_from_wiki_link(
            "https://fintopia.feishu.cn/wiki/BRenwX2hYiwKASke3axcbqtInJd"
        ) == "BRenwX2hYiwKASke3axcbqtInJd"

    def test_strips_query_and_fragment(self):
        """Query and fragment are stripped."""
        assert _node_token_from_wiki_link(
            "https://xxx.feishu.cn/wiki/TOKEN123?x=1#anchor"
        ) == "TOKEN123"

    def test_returns_bare_token_unchanged(self):
        """Bare node_token string is returned as-is."""
        assert _node_token_from_wiki_link("node-456") == "node-456"
        assert _node_token_from_wiki_link("BRenwX2hYiwKASke3axcbqtInJd") == "BRenwX2hYiwKASke3axcbqtInJd"

    def test_empty_or_invalid_returns_empty(self):
        """Empty or invalid input returns empty string."""
        assert _node_token_from_wiki_link("") == ""
        assert _node_token_from_wiki_link("   ") == ""


class TestGetClient:
    """Tests for get_client function."""

    def setup_method(self):
        """Reset global client before each test."""
        feishu_tools_module._client = None

    def test_creates_client_on_first_call(self):
        """Test creates client on first call."""
        mock_settings = MagicMock()
        mock_settings.feishu_app_id = "app-123"
        mock_settings.feishu_app_secret = "secret"
        mock_settings.feishu_base_url = "https://open.feishu.cn/open-apis"
        
        with patch("atticus.tools.feishu_mcp.tools.FeishuMCPClient") as mock_client_class:
            with patch("atticus.tools.feishu_mcp.client.dynamic_settings", mock_settings):
                mock_client = MagicMock()
                mock_client_class.return_value = mock_client
                
                result = get_client()
                
                mock_client_class.assert_called_once()

    def test_returns_cached_client(self):
        """Test returns cached client on subsequent calls."""
        mock_client = MagicMock()
        feishu_tools_module._client = mock_client
        
        result = get_client()
        
        assert result is mock_client


class TestGetSpaceId:
    """Tests for _get_space_id function."""

    def setup_method(self):
        """Reset global client before each test."""
        feishu_tools_module._client = None

    @pytest.mark.asyncio
    async def test_returns_none_when_no_node_token(self):
        """Test returns None when no node token provided."""
        result = await _get_space_id(None)
        assert result is None

    @pytest.mark.asyncio
    async def test_returns_space_id_on_success(self):
        """Test returns space_id on successful lookup."""
        mock_client = MagicMock()
        mock_client.get_space_id_from_node_token = AsyncMock(return_value="space-123")
        feishu_tools_module._client = mock_client
        
        result = await _get_space_id("node-456")
        
        assert result == "space-123"
        mock_client.get_space_id_from_node_token.assert_called_with("node-456")

    @pytest.mark.asyncio
    async def test_returns_none_on_error(self):
        """Test returns None on error."""
        mock_client = MagicMock()
        mock_client.get_space_id_from_node_token = AsyncMock(side_effect=Exception("API Error"))
        feishu_tools_module._client = mock_client
        
        result = await _get_space_id("node-456")
        
        assert result is None


class TestFeishuToolsList:
    """Tests for feishu_tools list."""

    def test_tools_list_not_empty(self):
        """Test feishu_tools list contains tools."""
        from atticus.tools.feishu_mcp.tools import feishu_tools
        
        assert len(feishu_tools) > 0

    def test_tools_have_names(self):
        """Test all tools have names."""
        from atticus.tools.feishu_mcp.tools import feishu_tools
        
        for tool in feishu_tools:
            assert hasattr(tool, "name")


class TestFeishuListTree:
    """Tests for feishu_list_tree tool."""

    def setup_method(self):
        """Reset global client before each test."""
        feishu_tools_module._client = None

    @pytest.mark.asyncio
    async def test_returns_error_when_no_parent_token(self):
        """Test returns error when no parent link provided."""
        from atticus.tools.feishu_mcp.tools import feishu_list_tree
        
        result = await feishu_list_tree.ainvoke({})
        
        assert "parent_wiki_link" in result or "需要" in result

    @pytest.mark.asyncio
    async def test_returns_nodes_on_success(self):
        """Test returns nodes on success."""
        from atticus.tools.feishu_mcp.tools import feishu_list_tree
        
        mock_client = MagicMock()
        mock_client.get_wiki_nodes = AsyncMock(return_value=[
            {"title": "Doc 1", "node_token": "node-1", "node_type": "doc"},
            {"title": "Folder 1", "node_token": "folder-1", "has_child": True},
        ])
        feishu_tools_module._client = mock_client
        
        result = await feishu_list_tree.ainvoke({
            "space_id": "space-123",
            "parent_wiki_link": "node-456",
        })
        
        assert "Doc 1" in result
        assert "Folder 1" in result


class TestFeishuHead:
    """Tests for feishu_head tool."""

    def setup_method(self):
        """Reset global client before each test."""
        feishu_tools_module._client = None

    @pytest.mark.asyncio
    async def test_returns_preview_on_success(self):
        """Test returns content preview on success."""
        from atticus.tools.feishu_mcp.blocks import TextPart
        from atticus.tools.feishu_mcp.tools import feishu_head

        mock_client = MagicMock()
        mock_client.get_wiki_content = AsyncMock(
            return_value=[TextPart(text="This is the document content.")]
        )
        feishu_tools_module._client = mock_client

        result = await feishu_head.ainvoke({
            "wiki_link": "node-123",
            "max_chars": 100,
        })

        assert "document content" in result


class TestFeishuReadContent:
    """Tests for feishu_read_content tool."""

    def setup_method(self):
        """Reset global client before each test."""
        feishu_tools_module._client = None

    @pytest.mark.asyncio
    async def test_returns_multimodal_content_on_success(self):
        """Test returns multimodal content blocks on success."""
        from atticus.tools.feishu_mcp.blocks import TextPart
        from atticus.tools.feishu_mcp.tools import feishu_read_content

        mock_client = MagicMock()
        mock_client.get_wiki_content = AsyncMock(
            return_value=[TextPart(text="# Full Document\n\nContent here.")]
        )
        feishu_tools_module._client = mock_client

        result = await feishu_read_content.ainvoke({
            "wiki_link": "node-123",
        })

        assert isinstance(result, list)
        texts = " ".join(b["text"] for b in result if b.get("type") == "text")
        assert "Full Document" in texts


class TestFeishuListTreeEdgeCases:
    """Edge case tests for feishu_list_tree."""

    def setup_method(self):
        """Reset global client before each test."""
        feishu_tools_module._client = None

    @pytest.mark.asyncio
    async def test_auto_detect_space_id_from_parent(self):
        """Test auto-detects space_id from parent node."""
        from atticus.tools.feishu_mcp.tools import feishu_list_tree
        
        mock_client = MagicMock()
        mock_client.get_space_id_from_node_token = AsyncMock(return_value="detected-space")
        mock_client.get_wiki_nodes = AsyncMock(return_value=[
            {"title": "Doc", "node_token": "node-1"},
        ])
        feishu_tools_module._client = mock_client
        
        result = await feishu_list_tree.ainvoke({
            "parent_wiki_link": "node-456",
        })
        
        assert "Doc" in result

    @pytest.mark.asyncio
    async def test_handles_api_exception(self):
        """Test handles API exception gracefully."""
        from atticus.tools.feishu_mcp.tools import feishu_list_tree
        
        mock_client = MagicMock()
        mock_client.get_wiki_nodes = AsyncMock(side_effect=Exception("API Error"))
        feishu_tools_module._client = mock_client
        
        result = await feishu_list_tree.ainvoke({
            "space_id": "space-123",
            "parent_wiki_link": "node-456",
        })
        
        assert "失败" in result or "error" in result.lower()

    @pytest.mark.asyncio
    async def test_returns_empty_message_when_no_nodes(self):
        """Test returns empty message when no nodes found."""
        from atticus.tools.feishu_mcp.tools import feishu_list_tree
        
        mock_client = MagicMock()
        mock_client.get_wiki_nodes = AsyncMock(return_value=[])
        feishu_tools_module._client = mock_client
        
        result = await feishu_list_tree.ainvoke({
            "space_id": "space-123",
            "parent_wiki_link": "node-456",
        })
        
        assert "未找到" in result


class TestFeishuHeadEdgeCases:
    """Edge case tests for feishu_head."""

    def setup_method(self):
        """Reset global client before each test."""
        feishu_tools_module._client = None

    @pytest.mark.asyncio
    async def test_handles_api_exception(self):
        """Test handles API exception gracefully."""
        from atticus.tools.feishu_mcp.tools import feishu_head
        
        mock_client = MagicMock()
        mock_client.get_wiki_content = AsyncMock(side_effect=Exception("API Error"))
        feishu_tools_module._client = mock_client
        
        result = await feishu_head.ainvoke({"wiki_link": "node-123"})
        
        assert "失败" in result or "error" in result.lower()

    @pytest.mark.asyncio
    async def test_returns_empty_message_when_no_content(self):
        """Test returns empty message when no content."""
        from atticus.tools.feishu_mcp.tools import feishu_head
        
        mock_client = MagicMock()
        mock_client.get_wiki_content = AsyncMock(return_value=None)
        feishu_tools_module._client = mock_client
        
        result = await feishu_head.ainvoke({"wiki_link": "node-123"})
        
        assert "无法" in result or "empty" in result.lower() or result is None or "None" in result
