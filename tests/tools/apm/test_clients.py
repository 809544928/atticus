"""Tests for APM client modules."""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

from atticus.tools.apm.rhino_client import RhinoAPMClient
from atticus.tools.apm.appcenter_client import AppCenterClient


class TestRhinoAPMClient:
    """Tests for RhinoAPMClient."""

    def test_init_with_base_url(self):
        """Test initialization with explicit base URL."""
        client = RhinoAPMClient(base_url="http://localhost:8080/")
        assert client.base_url == "http://localhost:8080"  # trailing slash stripped
        assert client.timeout_seconds == 30

    def test_init_with_custom_timeout(self):
        """Test initialization with custom timeout."""
        client = RhinoAPMClient(base_url="http://localhost", timeout_seconds=60)
        assert client.timeout_seconds == 60

    def test_url_with_leading_slash(self):
        """Test URL construction with leading slash."""
        client = RhinoAPMClient(base_url="http://localhost:8080")
        url = client._url("/api/test")
        assert url == "http://localhost:8080/api/test"

    def test_url_without_leading_slash(self):
        """Test URL construction without leading slash."""
        client = RhinoAPMClient(base_url="http://localhost:8080")
        url = client._url("api/test")
        assert url == "http://localhost:8080/api/test"

    def test_url_raises_when_no_base_url(self):
        """Test URL construction raises error when no base URL."""
        # Mock dynamic_settings to return empty string for base_url
        with patch("atticus.infra.config.dynamic_settings") as mock_settings:
            mock_settings.apm_rhino_base_url = ""
            client = RhinoAPMClient(base_url="")
            # Force clear the base_url
            client.base_url = ""
            with pytest.raises(RuntimeError, match="Rhino APM base URL not configured"):
                client._url("/api/test")

    @pytest.mark.asyncio
    async def test_post_json_success(self):
        """Test successful POST request."""
        client = RhinoAPMClient(base_url="http://localhost:8080")
        
        mock_response = MagicMock()
        mock_response.json.return_value = {"status": "ok", "data": "test"}
        mock_response.raise_for_status = MagicMock()
        
        with patch("httpx.AsyncClient") as mock_client_class:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=mock_response)
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock()
            mock_client_class.return_value = mock_client
            
            result = await client.post_json("/api/test", {"key": "value"})
            assert result == {"status": "ok", "data": "test"}

    @pytest.mark.asyncio
    async def test_post_json_wraps_non_dict_response(self):
        """Test that non-dict response is wrapped in body key."""
        client = RhinoAPMClient(base_url="http://localhost:8080")
        
        mock_response = MagicMock()
        mock_response.json.return_value = ["item1", "item2"]  # List response
        mock_response.raise_for_status = MagicMock()
        
        with patch("httpx.AsyncClient") as mock_client_class:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=mock_response)
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock()
            mock_client_class.return_value = mock_client
            
            result = await client.post_json("/api/test", {})
            assert result == {"body": ["item1", "item2"]}


class TestAppCenterClient:
    """Tests for AppCenterClient."""

    def test_init_with_base_url(self):
        """Test initialization with explicit base URL."""
        client = AppCenterClient(base_url="http://localhost:8080/")
        assert client.base_url == "http://localhost:8080"
        assert client.timeout_seconds == 15
        assert client.cache_ttl_seconds == 600

    def test_init_with_custom_values(self):
        """Test initialization with custom values."""
        client = AppCenterClient(
            base_url="http://localhost",
            timeout_seconds=30,
            cache_ttl_seconds=300,
        )
        assert client.timeout_seconds == 30
        assert client.cache_ttl_seconds == 300

    def test_init_with_negative_cache_ttl(self):
        """Test that negative cache TTL is converted to 0."""
        client = AppCenterClient(base_url="http://localhost", cache_ttl_seconds=-100)
        assert client.cache_ttl_seconds == 0

    def test_url_with_leading_slash(self):
        """Test URL construction with leading slash."""
        client = AppCenterClient(base_url="http://localhost:8080")
        url = client._url("/api/test")
        assert url == "http://localhost:8080/api/test"

    def test_url_without_leading_slash(self):
        """Test URL construction without leading slash."""
        client = AppCenterClient(base_url="http://localhost:8080")
        url = client._url("api/test")
        assert url == "http://localhost:8080/api/test"

    def test_url_raises_when_no_base_url(self):
        """Test URL construction raises error when no base URL."""
        # Mock dynamic_settings to return empty string for base_url
        with patch("atticus.infra.config.dynamic_settings") as mock_settings:
            mock_settings.apm_appcenter_base_url = ""
            client = AppCenterClient(base_url="")
            # Force clear the base_url
            client.base_url = ""
            with pytest.raises(RuntimeError, match="AppCenter base URL not configured"):
                client._url("/api/test")

    @pytest.mark.asyncio
    async def test_fetch_app_records_success(self):
        """Test fetching app records successfully."""
        client = AppCenterClient(base_url="http://localhost", cache_ttl_seconds=0)
        
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "status": {"code": 0},
            "body": {
                "data": [
                    {"id": 1, "name": "app1", "region": "cn"},
                    {"id": 2, "name": "app2", "region": "us"},
                ]
            }
        }
        mock_response.raise_for_status = MagicMock()
        
        with patch("httpx.AsyncClient") as mock_client_class:
            mock_client = AsyncMock()
            mock_client.get = AsyncMock(return_value=mock_response)
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock()
            mock_client_class.return_value = mock_client
            
            result = await client._fetch_app_records(name="app1")
            assert len(result) == 2
            assert result[0]["name"] == "app1"

    @pytest.mark.asyncio
    async def test_fetch_app_records_empty_response(self):
        """Test fetching app records with empty response."""
        client = AppCenterClient(base_url="http://localhost", cache_ttl_seconds=0)
        
        mock_response = MagicMock()
        mock_response.json.return_value = {"body": None}
        mock_response.raise_for_status = MagicMock()
        
        with patch("httpx.AsyncClient") as mock_client_class:
            mock_client = AsyncMock()
            mock_client.get = AsyncMock(return_value=mock_response)
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock()
            mock_client_class.return_value = mock_client
            
            result = await client._fetch_app_records(name="app1")
            assert result == []

    @pytest.mark.asyncio
    async def test_resolve_app_id_exact_found(self):
        """Test resolving app ID when exact match is found."""
        client = AppCenterClient(base_url="http://localhost", cache_ttl_seconds=0)
        
        with patch.object(client, "_fetch_app_records", return_value=[
            {"id": 123, "name": "my-app"},
            {"id": 456, "name": "my-app-2"},
        ]):
            result = await client.resolve_app_id_exact(name="my-app")
            assert result == 123

    @pytest.mark.asyncio
    async def test_resolve_app_id_exact_not_found(self):
        """Test resolving app ID when no exact match."""
        client = AppCenterClient(base_url="http://localhost", cache_ttl_seconds=0)
        
        with patch.object(client, "_fetch_app_records", return_value=[
            {"id": 123, "name": "different-app"},
        ]):
            result = await client.resolve_app_id_exact(name="my-app")
            assert result is None

    @pytest.mark.asyncio
    async def test_resolve_app_id_exact_empty_records(self):
        """Test resolving app ID with empty records."""
        client = AppCenterClient(base_url="http://localhost", cache_ttl_seconds=0)
        
        with patch.object(client, "_fetch_app_records", return_value=[]):
            result = await client.resolve_app_id_exact(name="my-app")
            assert result is None

    @pytest.mark.asyncio
    async def test_resolve_app_id_exact_invalid_id(self):
        """Test resolving app ID when ID is not convertible to int."""
        client = AppCenterClient(base_url="http://localhost", cache_ttl_seconds=0)
        
        with patch.object(client, "_fetch_app_records", return_value=[
            {"id": "not_a_number", "name": "my-app"},
        ]):
            result = await client.resolve_app_id_exact(name="my-app")
            assert result is None

    @pytest.mark.asyncio
    async def test_resolve_app_region_exact_found(self):
        """Test resolving region when exact match is found."""
        client = AppCenterClient(base_url="http://localhost", cache_ttl_seconds=0)
        
        with patch.object(client, "_fetch_app_records", return_value=[
            {"id": 123, "name": "my-app", "region": "cn-shanghai"},
        ]):
            result = await client.resolve_app_region_exact(name="my-app")
            assert result == "cn-shanghai"

    @pytest.mark.asyncio
    async def test_resolve_app_region_exact_not_found(self):
        """Test resolving region when no exact match."""
        client = AppCenterClient(base_url="http://localhost", cache_ttl_seconds=0)
        
        with patch.object(client, "_fetch_app_records", return_value=[
            {"id": 123, "name": "other-app", "region": "cn-shanghai"},
        ]):
            result = await client.resolve_app_region_exact(name="my-app")
            assert result is None

    @pytest.mark.asyncio
    async def test_resolve_app_region_exact_empty_region(self):
        """Test resolving region when region is empty."""
        client = AppCenterClient(base_url="http://localhost", cache_ttl_seconds=0)
        
        with patch.object(client, "_fetch_app_records", return_value=[
            {"id": 123, "name": "my-app", "region": "   "},
        ]):
            result = await client.resolve_app_region_exact(name="my-app")
            assert result is None

    @pytest.mark.asyncio
    async def test_resolve_app_region_exact_non_string_region(self):
        """Test resolving region when region is not a string."""
        client = AppCenterClient(base_url="http://localhost", cache_ttl_seconds=0)
        
        with patch.object(client, "_fetch_app_records", return_value=[
            {"id": 123, "name": "my-app", "region": 12345},
        ]):
            result = await client.resolve_app_region_exact(name="my-app")
            assert result is None

    @pytest.mark.asyncio
    async def test_cache_hit(self):
        """Test that cache is used for repeated requests."""
        client = AppCenterClient(base_url="http://localhost", cache_ttl_seconds=60)
        
        # Clear any existing cache
        client._app_records_cache.clear()
        
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "body": {"data": [{"id": 1, "name": "app1"}]}
        }
        mock_response.raise_for_status = MagicMock()
        
        call_count = 0
        
        async def mock_get(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            return mock_response
        
        with patch("httpx.AsyncClient") as mock_client_class:
            mock_client = AsyncMock()
            mock_client.get = mock_get
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock()
            mock_client_class.return_value = mock_client
            
            # First call - should hit network
            await client._fetch_app_records(name="app1")
            assert call_count == 1
            
            # Second call - should hit cache
            await client._fetch_app_records(name="app1")
            assert call_count == 1  # Still 1, not 2
