"""Tests for Feishu MCP client."""

import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from atticus.tools.feishu_mcp.client import (
    FeishuMCPClient,
    TOKEN_REFRESH_BUFFER_SECONDS,
)


class TestFeishuMCPClient:
    """Tests for FeishuMCPClient class."""

    def test_initialization_with_defaults(self):
        """Test initialization with default values from config."""
        mock_settings = MagicMock()
        mock_settings.feishu_app_id = "app-123"
        mock_settings.feishu_app_secret = "secret-456"
        mock_settings.feishu_base_url = "https://open.feishu.cn/open-apis"
        
        with patch("atticus.tools.feishu_mcp.client.dynamic_settings", mock_settings):
            client = FeishuMCPClient()
            assert client.app_id == "app-123"
            assert client.app_secret == "secret-456"
            assert client.base_url == "https://open.feishu.cn/open-apis"

    def test_initialization_with_custom_values(self):
        """Test initialization with custom values."""
        mock_settings = MagicMock()
        mock_settings.feishu_app_id = "default-app"
        mock_settings.feishu_app_secret = "default-secret"
        mock_settings.feishu_base_url = "https://default.com"
        
        with patch("atticus.tools.feishu_mcp.client.dynamic_settings", mock_settings):
            client = FeishuMCPClient(
                app_id="custom-app",
                app_secret="custom-secret",
                base_url="https://custom.feishu.cn",
            )
            assert client.app_id == "custom-app"
            assert client.app_secret == "custom-secret"
            assert client.base_url == "https://custom.feishu.cn"


class TestTokenValidation:
    """Tests for token validation."""

    @pytest.fixture
    def client(self):
        """Create client for testing."""
        mock_settings = MagicMock()
        mock_settings.feishu_app_id = "app-123"
        mock_settings.feishu_app_secret = "secret-456"
        mock_settings.feishu_base_url = "https://open.feishu.cn/open-apis"
        
        with patch("atticus.tools.feishu_mcp.client.dynamic_settings", mock_settings):
            return FeishuMCPClient()

    def test_token_invalid_when_no_token(self, client):
        """Test token is invalid when no token set."""
        client._access_token = None
        assert client._is_token_valid() is False

    def test_token_invalid_when_expired(self, client):
        """Test token is invalid when expired."""
        client._access_token = "test-token"
        client._token_expires_at = time.time() - 100  # Expired
        assert client._is_token_valid() is False

    def test_token_invalid_when_expiring_soon(self, client):
        """Test token is invalid when expiring within buffer."""
        client._access_token = "test-token"
        # Set to expire within buffer time
        client._token_expires_at = time.time() + TOKEN_REFRESH_BUFFER_SECONDS - 10
        assert client._is_token_valid() is False

    def test_token_valid_when_not_expiring_soon(self, client):
        """Test token is valid when not expiring soon."""
        client._access_token = "test-token"
        # Set to expire well after buffer time
        client._token_expires_at = time.time() + TOKEN_REFRESH_BUFFER_SECONDS + 1000
        assert client._is_token_valid() is True


class TestGetTenantAccessToken:
    """Tests for get_tenant_access_token method."""

    @pytest.fixture
    def client(self):
        """Create client for testing."""
        mock_settings = MagicMock()
        mock_settings.feishu_app_id = "app-123"
        mock_settings.feishu_app_secret = "secret-456"
        mock_settings.feishu_base_url = "https://open.feishu.cn/open-apis"
        
        with patch("atticus.tools.feishu_mcp.client.dynamic_settings", mock_settings):
            return FeishuMCPClient()

    @pytest.mark.asyncio
    async def test_returns_cached_token_when_valid(self, client):
        """Test returns cached token when still valid."""
        client._access_token = "cached-token"
        client._token_expires_at = time.time() + 7200  # Valid for 2 hours
        
        result = await client.get_tenant_access_token()
        assert result == "cached-token"

    @pytest.mark.asyncio
    async def test_fetches_new_token_when_expired(self, client):
        """Test fetches new token when expired."""
        client._access_token = None
        
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "code": 0,
            "tenant_access_token": "new-token",
            "expire": 7200,
        }
        mock_response.raise_for_status = MagicMock()
        
        client._client.post = AsyncMock(return_value=mock_response)
        
        result = await client.get_tenant_access_token()
        assert result == "new-token"
        assert client._access_token == "new-token"

    @pytest.mark.asyncio
    async def test_raises_on_api_error(self, client):
        """Test raises error on API failure."""
        client._access_token = None
        
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "code": 99999,
            "msg": "Invalid credentials",
        }
        mock_response.raise_for_status = MagicMock()
        
        client._client.post = AsyncMock(return_value=mock_response)
        
        with pytest.raises(ValueError, match="Failed to get access token"):
            await client.get_tenant_access_token()


class TestClose:
    """Tests for close method."""

    @pytest.mark.asyncio
    async def test_close_client(self):
        """Test closing the client."""
        mock_settings = MagicMock()
        mock_settings.feishu_app_id = "app-123"
        mock_settings.feishu_app_secret = "secret-456"
        mock_settings.feishu_base_url = "https://open.feishu.cn/open-apis"
        
        with patch("atticus.tools.feishu_mcp.client.dynamic_settings", mock_settings):
            client = FeishuMCPClient()
            client._client = MagicMock()
            client._client.aclose = AsyncMock()
            
            await client.close()
            client._client.aclose.assert_called_once()


class TestGetWikiNodes:
    """Tests for get_wiki_nodes method."""

    @pytest.fixture
    def client(self):
        """Create client for testing."""
        mock_settings = MagicMock()
        mock_settings.feishu_app_id = "app-123"
        mock_settings.feishu_app_secret = "secret-456"
        mock_settings.feishu_base_url = "https://open.feishu.cn/open-apis"
        
        with patch("atticus.tools.feishu_mcp.client.dynamic_settings", mock_settings):
            return FeishuMCPClient()

    @pytest.mark.asyncio
    async def test_returns_empty_list_on_error(self, client):
        """Test returns empty list on API error."""
        client._request = AsyncMock(return_value={"code": 99999, "msg": "Error"})
        
        result = await client.get_wiki_nodes("space-123")
        
        assert result == []

    @pytest.mark.asyncio
    async def test_returns_items_on_success(self, client):
        """Test returns items on successful response."""
        client._request = AsyncMock(return_value={
            "code": 0,
            "data": {"items": [{"node_token": "node-1"}, {"node_token": "node-2"}]}
        })
        
        result = await client.get_wiki_nodes("space-123")
        
        assert len(result) == 2
        assert result[0]["node_token"] == "node-1"

    @pytest.mark.asyncio
    async def test_passes_parent_node_token(self, client):
        """Test passes parent_node_token as param."""
        client._request = AsyncMock(return_value={"code": 0, "data": {"items": []}})
        
        await client.get_wiki_nodes("space-123", parent_node_token="parent-456")
        
        client._request.assert_called_once()
        call_args = client._request.call_args
        assert call_args[1]["params"]["parent_node_token"] == "parent-456"


class TestGetWikiNodeInfo:
    """Tests for get_wiki_node_info method."""

    @pytest.fixture
    def client(self):
        """Create client for testing."""
        mock_settings = MagicMock()
        mock_settings.feishu_app_id = "app-123"
        mock_settings.feishu_app_secret = "secret-456"
        mock_settings.feishu_base_url = "https://open.feishu.cn/open-apis"
        
        with patch("atticus.tools.feishu_mcp.client.dynamic_settings", mock_settings):
            return FeishuMCPClient()

    @pytest.mark.asyncio
    async def test_returns_none_on_error(self, client):
        """Test returns None on API error."""
        client._request = AsyncMock(return_value={"code": 99999, "msg": "Error"})
        
        result = await client.get_wiki_node_info("node-123")
        
        assert result is None

    @pytest.mark.asyncio
    async def test_returns_node_on_success(self, client):
        """Test returns node info on success."""
        client._request = AsyncMock(return_value={
            "code": 0,
            "data": {"node": {"node_token": "node-123", "title": "Test Doc"}}
        })
        
        result = await client.get_wiki_node_info("node-123")
        
        assert result is not None
        assert result["title"] == "Test Doc"


class TestGetSpaceIdFromNodeToken:
    """Tests for get_space_id_from_node_token method."""

    @pytest.fixture
    def client(self):
        """Create client for testing."""
        mock_settings = MagicMock()
        mock_settings.feishu_app_id = "app-123"
        mock_settings.feishu_app_secret = "secret-456"
        mock_settings.feishu_base_url = "https://open.feishu.cn/open-apis"
        
        with patch("atticus.tools.feishu_mcp.client.dynamic_settings", mock_settings):
            return FeishuMCPClient()

    @pytest.mark.asyncio
    async def test_returns_none_when_node_not_found(self, client):
        """Test returns None when node not found."""
        client.get_wiki_node_info = AsyncMock(return_value=None)
        
        result = await client.get_space_id_from_node_token("node-123")
        
        assert result is None

    @pytest.mark.asyncio
    async def test_returns_space_id(self, client):
        """Test returns space_id from node info."""
        client.get_wiki_node_info = AsyncMock(return_value={
            "node_token": "node-123",
            "space_id": "space-456",
        })
        
        result = await client.get_space_id_from_node_token("node-123")
        
        assert result == "space-456"


class TestSearchWiki:
    """Tests for search_wiki method."""

    @pytest.fixture
    def client(self):
        """Create client for testing."""
        mock_settings = MagicMock()
        mock_settings.feishu_app_id = "app-123"
        mock_settings.feishu_app_secret = "secret-456"
        mock_settings.feishu_base_url = "https://open.feishu.cn/open-apis"
        
        with patch("atticus.tools.feishu_mcp.client.dynamic_settings", mock_settings):
            return FeishuMCPClient()

    @pytest.mark.asyncio
    async def test_returns_matching_documents(self, client):
        """Test returns matching documents."""
        client.get_wiki_nodes = AsyncMock(return_value=[
            {"node_token": "node-1", "title": "Test Document", "has_child": False},
            {"node_token": "node-2", "title": "Other Doc", "has_child": False},
        ])
        
        result = await client.search_wiki(
            space_id="space-123",
            query="Test",
            recursive=False,
        )
        
        assert len(result) == 1
        assert result[0]["title"] == "Test Document"

    @pytest.mark.asyncio
    async def test_case_insensitive_search(self, client):
        """Test case insensitive search."""
        client.get_wiki_nodes = AsyncMock(return_value=[
            {"node_token": "node-1", "title": "TEST DOCUMENT", "has_child": False},
        ])
        
        result = await client.search_wiki(
            space_id="space-123",
            query="test",
            recursive=False,
        )
        
        assert len(result) == 1

    @pytest.mark.asyncio
    async def test_limits_results(self, client):
        """Test limits results."""
        nodes = [{"node_token": f"node-{i}", "title": f"Doc {i}", "has_child": False} for i in range(20)]
        client.get_wiki_nodes = AsyncMock(return_value=nodes)
        
        result = await client.search_wiki(
            space_id="space-123",
            query="Doc",
            limit=5,
            recursive=False,
        )
        
        assert len(result) == 5


class TestGetDocxContent:
    """Tests for get_docx_content method."""

    @pytest.fixture
    def client(self):
        """Create client for testing."""
        mock_settings = MagicMock()
        mock_settings.feishu_app_id = "app-123"
        mock_settings.feishu_app_secret = "secret-456"
        mock_settings.feishu_base_url = "https://open.feishu.cn/open-apis"
        
        with patch("atticus.tools.feishu_mcp.client.dynamic_settings", mock_settings):
            return FeishuMCPClient()

    @pytest.mark.asyncio
    async def test_returns_content_on_success(self, client):
        """Test returns content on successful response."""
        client._request = AsyncMock(return_value={
            "code": 0,
            "data": {"content": "Document content here"}
        })
        
        result = await client.get_docx_content("doc-123")
        
        assert result == "Document content here"

    @pytest.mark.asyncio
    async def test_returns_none_on_error_code(self, client):
        """Test returns None on non-zero error code."""
        client._request = AsyncMock(return_value={
            "code": 99999,
            "msg": "Error",
        })
        
        result = await client.get_docx_content("doc-123")
        
        assert result is None


class TestGetDocxBlocks:
    """Tests for get_docx_blocks method."""

    @pytest.fixture
    def client(self):
        """Create client for testing."""
        mock_settings = MagicMock()
        mock_settings.feishu_app_id = "app-123"
        mock_settings.feishu_app_secret = "secret-456"
        mock_settings.feishu_base_url = "https://open.feishu.cn/open-apis"
        
        with patch("atticus.tools.feishu_mcp.client.dynamic_settings", mock_settings):
            return FeishuMCPClient()

    @pytest.mark.asyncio
    async def test_returns_blocks_on_success(self, client):
        """Test returns blocks on successful response."""
        client._request = AsyncMock(return_value={
            "code": 0,
            "data": {
                "items": [
                    {"block_id": "1", "block_type": 1},
                    {"block_id": "2", "block_type": 2},
                ],
                "has_more": False,
            }
        })
        
        result = await client.get_docx_blocks("doc-123")
        
        assert len(result) == 2
        assert result[0]["block_id"] == "1"


class TestGetDocxContentExceptions:
    """Tests for get_docx_content exception handling."""

    @pytest.fixture
    def client(self):
        """Create client for testing."""
        mock_settings = MagicMock()
        mock_settings.feishu_app_id = "app-123"
        mock_settings.feishu_app_secret = "secret-456"
        mock_settings.feishu_base_url = "https://open.feishu.cn/open-apis"
        
        with patch("atticus.tools.feishu_mcp.client.dynamic_settings", mock_settings):
            return FeishuMCPClient()

    @pytest.mark.asyncio
    async def test_handles_http_status_error(self, client):
        """Test handles HTTPStatusError."""
        import httpx
        
        mock_response = MagicMock()
        mock_response.status_code = 404
        error = httpx.HTTPStatusError("Not Found", request=MagicMock(), response=mock_response)
        client._request = AsyncMock(side_effect=error)
        
        result = await client.get_docx_content("doc-123")
        
        assert result is None

    @pytest.mark.asyncio
    async def test_handles_request_error(self, client):
        """Test handles RequestError."""
        import httpx
        
        error = httpx.RequestError("Connection failed", request=MagicMock())
        client._request = AsyncMock(side_effect=error)
        
        result = await client.get_docx_content("doc-123")
        
        assert result is None


class TestSearchWikiRecursive:
    """Tests for search_wiki recursive functionality."""

    @pytest.fixture
    def client(self):
        """Create client for testing."""
        mock_settings = MagicMock()
        mock_settings.feishu_app_id = "app-123"
        mock_settings.feishu_app_secret = "secret-456"
        mock_settings.feishu_base_url = "https://open.feishu.cn/open-apis"
        
        with patch("atticus.tools.feishu_mcp.client.dynamic_settings", mock_settings):
            return FeishuMCPClient()

    @pytest.mark.asyncio
    async def test_recursive_search_traverses_folders(self, client):
        """Test recursive search traverses folders."""
        call_count = [0]
        
        async def mock_get_wiki_nodes(space_id, parent_node_token=None):
            call_count[0] += 1
            if parent_node_token is None:
                return [
                    {"node_token": "folder-1", "title": "Folder", "has_child": True},
                    {"node_token": "doc-1", "title": "Test Doc", "has_child": False},
                ]
            elif parent_node_token == "folder-1":
                return [
                    {"node_token": "doc-2", "title": "Nested Test", "has_child": False},
                ]
            return []
        
        client.get_wiki_nodes = mock_get_wiki_nodes
        
        result = await client.search_wiki(
            space_id="space-123",
            query="Test",
            recursive=True,
        )
        
        # Should find both "Test Doc" and "Nested Test"
        assert len(result) == 2
        assert call_count[0] >= 2  # Called at least twice

    @pytest.mark.asyncio
    async def test_non_recursive_does_not_traverse(self, client):
        """Test non-recursive search does not traverse folders."""
        call_count = [0]
        
        async def mock_get_wiki_nodes(space_id, parent_node_token=None):
            call_count[0] += 1
            return [
                {"node_token": "folder-1", "title": "Folder", "has_child": True},
                {"node_token": "doc-1", "title": "Test Doc", "has_child": False},
            ]
        
        client.get_wiki_nodes = mock_get_wiki_nodes
        
        result = await client.search_wiki(
            space_id="space-123",
            query="Test",
            recursive=False,
        )
        
        # Should only find "Test Doc" at root level
        assert len(result) == 1
        assert call_count[0] == 1  # Only one call


class TestGetWikiContent:
    """Tests for get_wiki_content method."""

    @pytest.fixture
    def client(self):
        """Create client for testing."""
        mock_settings = MagicMock()
        mock_settings.feishu_app_id = "app-123"
        mock_settings.feishu_app_secret = "secret-456"
        mock_settings.feishu_base_url = "https://open.feishu.cn/open-apis"
        
        with patch("atticus.tools.feishu_mcp.client.dynamic_settings", mock_settings):
            return FeishuMCPClient()

    @pytest.mark.asyncio
    async def test_returns_none_when_node_not_found(self, client):
        """Test returns None when wiki node not found."""
        client.get_wiki_node_info = AsyncMock(return_value=None)
        
        result = await client.get_wiki_content("node-123")
        
        assert result is None

    @pytest.mark.asyncio
    async def test_returns_content_for_doc_node(self, client):
        """Test returns content for doc type node."""
        from atticus.tools.feishu_mcp.blocks import TextPart

        client.get_wiki_node_info = AsyncMock(return_value={
            "node_token": "node-123",
            "obj_type": "doc",
            "obj_token": "doc-obj-456",
        })
        client.get_docx_content = AsyncMock(return_value="Document content")
        
        result = await client.get_wiki_content("node-123")
        
        assert isinstance(result, list)
        assert len(result) == 1
        assert isinstance(result[0], TextPart)
        assert result[0].text == "Document content"
