"""Tests for vision providers."""

import base64
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from atticus.tools.feishu_mcp.vision_providers import (
    DEFAULT_VISION_PROMPT,
    VisionProviderType,
    VisionProvider,
    AzureOpenAIVisionProvider,
    OpenAIVisionProvider,
    _get_image_hash,
)


class TestGetImageHash:
    """Tests for _get_image_hash function."""

    def test_get_image_hash_returns_string(self):
        """Test that hash returns a string."""
        image_bytes = b"test image data"
        result = _get_image_hash(image_bytes)
        
        assert isinstance(result, str)
        assert len(result) == 8

    def test_get_image_hash_consistent(self):
        """Test that same input produces same hash."""
        image_bytes = b"test image data"
        hash1 = _get_image_hash(image_bytes)
        hash2 = _get_image_hash(image_bytes)
        
        assert hash1 == hash2

    def test_get_image_hash_different_for_different_input(self):
        """Test that different input produces different hash."""
        image1 = b"test image data 1"
        image2 = b"test image data 2"
        
        hash1 = _get_image_hash(image1)
        hash2 = _get_image_hash(image2)
        
        assert hash1 != hash2


class TestVisionProviderType:
    """Tests for VisionProviderType enum."""

    def test_azure_openai_value(self):
        """Test Azure OpenAI provider type value."""
        assert VisionProviderType.AZURE_OPENAI.value == "azure_openai"

    def test_openai_value(self):
        """Test OpenAI provider type value."""
        assert VisionProviderType.OPENAI.value == "openai"

    def test_anthropic_value(self):
        """Test Anthropic provider type value."""
        assert VisionProviderType.ANTHROPIC.value == "anthropic"

    def test_enum_membership(self):
        """Test enum membership."""
        assert "azure_openai" in [e.value for e in VisionProviderType]
        assert "openai" in [e.value for e in VisionProviderType]
        assert "anthropic" in [e.value for e in VisionProviderType]


class TestDefaultVisionPrompt:
    """Tests for default vision prompt."""

    def test_prompt_contains_key_instructions(self):
        """Test that default prompt contains key instructions."""
        assert "TABLE" in DEFAULT_VISION_PROMPT
        assert "CHART" in DEFAULT_VISION_PROMPT or "GRAPH" in DEFAULT_VISION_PROMPT
        assert "FLOWCHART" in DEFAULT_VISION_PROMPT
        assert "ARCHITECTURE" in DEFAULT_VISION_PROMPT or "DIAGRAM" in DEFAULT_VISION_PROMPT
        assert "SCREENSHOT" in DEFAULT_VISION_PROMPT

    def test_prompt_mentions_data_extraction(self):
        """Test that prompt mentions data extraction."""
        assert "extract" in DEFAULT_VISION_PROMPT.lower()
        assert "data" in DEFAULT_VISION_PROMPT.lower() or "numbers" in DEFAULT_VISION_PROMPT.lower()


class TestAzureOpenAIVisionProvider:
    """Tests for AzureOpenAIVisionProvider class."""

    def test_initialization(self):
        """Test provider initialization."""
        provider = AzureOpenAIVisionProvider(
            api_key="test-key",
            endpoint="https://test.openai.azure.com",
            deployment="gpt-4-vision",
        )
        
        assert provider.api_key == "test-key"
        assert provider.endpoint == "https://test.openai.azure.com"
        assert provider.deployment == "gpt-4-vision"
        assert provider.api_version == "2024-02-15-preview"
        assert provider.max_tokens == 2000

    def test_initialization_with_custom_params(self):
        """Test provider initialization with custom parameters."""
        provider = AzureOpenAIVisionProvider(
            api_key="test-key",
            endpoint="https://test.openai.azure.com",
            deployment="gpt-4o",
            api_version="2024-06-01",
            max_tokens=4000,
        )
        
        assert provider.api_version == "2024-06-01"
        assert provider.max_tokens == 4000

    def test_provider_type(self):
        """Test provider_type property."""
        provider = AzureOpenAIVisionProvider(
            api_key="test-key",
            endpoint="https://test.openai.azure.com",
            deployment="gpt-4-vision",
        )
        
        assert provider.provider_type == VisionProviderType.AZURE_OPENAI

    def test_model_name(self):
        """Test model_name property."""
        provider = AzureOpenAIVisionProvider(
            api_key="test-key",
            endpoint="https://test.openai.azure.com",
            deployment="gpt-4-vision",
        )
        
        assert provider.model_name == "azure/gpt-4-vision"


class TestVisionProviderEncodeImage:
    """Tests for VisionProvider._encode_image method."""

    def test_encode_image_png(self):
        """Test encoding PNG image."""
        provider = AzureOpenAIVisionProvider(
            api_key="test-key",
            endpoint="https://test.openai.azure.com",
            deployment="gpt-4-vision",
        )
        
        image_bytes = b"fake png data"
        result = provider._encode_image(image_bytes, "png")
        
        assert result.startswith("data:image/png;base64,")
        # Verify base64 encoding
        base64_part = result.split(",")[1]
        decoded = base64.b64decode(base64_part)
        assert decoded == image_bytes

    def test_encode_image_jpeg(self):
        """Test encoding JPEG image."""
        provider = AzureOpenAIVisionProvider(
            api_key="test-key",
            endpoint="https://test.openai.azure.com",
            deployment="gpt-4-vision",
        )
        
        image_bytes = b"fake jpeg data"
        result = provider._encode_image(image_bytes, "jpeg")
        
        assert result.startswith("data:image/jpeg;base64,")

    def test_encode_image_gif(self):
        """Test encoding GIF image."""
        provider = AzureOpenAIVisionProvider(
            api_key="test-key",
            endpoint="https://test.openai.azure.com",
            deployment="gpt-4-vision",
        )
        
        image_bytes = b"fake gif data"
        result = provider._encode_image(image_bytes, "gif")
        
        assert result.startswith("data:image/gif;base64,")


class TestOpenAIVisionProvider:
    """Tests for OpenAIVisionProvider class."""

    def test_initialization(self):
        """Test provider initialization."""
        provider = OpenAIVisionProvider(
            api_key="test-key",
            model="gpt-4o",
        )
        
        assert provider.api_key == "test-key"
        assert provider.model == "gpt-4o"
        assert provider.max_tokens == 2000
        assert provider.base_url is None

    def test_initialization_with_custom_params(self):
        """Test provider initialization with custom parameters."""
        provider = OpenAIVisionProvider(
            api_key="test-key",
            model="gpt-4-vision-preview",
            max_tokens=4000,
            base_url="https://custom.api.com",
        )
        
        assert provider.model == "gpt-4-vision-preview"
        assert provider.max_tokens == 4000
        assert provider.base_url == "https://custom.api.com"

    def test_provider_type(self):
        """Test provider_type property."""
        provider = OpenAIVisionProvider(api_key="test-key")
        
        assert provider.provider_type == VisionProviderType.OPENAI

    def test_model_name(self):
        """Test model_name property."""
        provider = OpenAIVisionProvider(api_key="test-key", model="gpt-4o")
        
        assert provider.model_name == "gpt-4o"


class TestVisionProviderLogToLangfuse:
    """Tests for VisionProvider._log_to_langfuse method."""

    def test_log_to_langfuse_handles_exception(self):
        """Test _log_to_langfuse handles exceptions gracefully."""
        provider = AzureOpenAIVisionProvider(
            api_key="test-key",
            endpoint="https://test.openai.azure.com",
            deployment="gpt-4-vision",
        )
        
        # Should not raise even when create_generation fails
        with patch("atticus.infra.observability.create_generation", side_effect=Exception("Error")):
            # This should not raise
            provider._log_to_langfuse(
                prompt="test prompt",
                output="test output",
                image_bytes=b"test",
                image_format="png",
            )

    def test_log_to_langfuse_with_usage(self):
        """Test _log_to_langfuse logs usage correctly."""
        provider = AzureOpenAIVisionProvider(
            api_key="test-key",
            endpoint="https://test.openai.azure.com",
            deployment="gpt-4-vision",
        )
        
        # Should not raise - just logs
        provider._log_to_langfuse(
            prompt="test prompt",
            output="output",
            image_bytes=b"test image",
            image_format="png",
            usage={"input": 100, "output": 50},
        )


class TestAzureOpenAIVisionProviderDescribeImage:
    """Tests for AzureOpenAIVisionProvider.describe_image method."""

    @pytest.mark.asyncio
    async def test_describe_image_success(self):
        """Test successful image description."""
        provider = AzureOpenAIVisionProvider(
            api_key="test-key",
            endpoint="https://test.openai.azure.com",
            deployment="gpt-4-vision",
        )
        
        mock_response = MagicMock()
        mock_response.choices = [MagicMock(message=MagicMock(content="Image description"))]
        mock_response.usage = MagicMock(prompt_tokens=100, completion_tokens=50)
        
        mock_client = MagicMock()
        mock_client.chat.completions.create = AsyncMock(return_value=mock_response)
        provider._client = mock_client
        
        result = await provider.describe_image(
            image_bytes=b"fake image data",
            image_format="png",
        )
        
        assert result == "Image description"

    @pytest.mark.asyncio
    async def test_describe_image_handles_error(self):
        """Test error handling in describe_image."""
        provider = AzureOpenAIVisionProvider(
            api_key="test-key",
            endpoint="https://test.openai.azure.com",
            deployment="gpt-4-vision",
        )
        
        mock_client = MagicMock()
        mock_client.chat.completions.create = AsyncMock(side_effect=Exception("API error"))
        provider._client = mock_client
        
        result = await provider.describe_image(
            image_bytes=b"fake image data",
            image_format="png",
        )
        
        assert "error" in result.lower() or "Error" in result


class TestOpenAIVisionProviderDescribeImage:
    """Tests for OpenAIVisionProvider.describe_image method."""

    @pytest.mark.asyncio
    async def test_describe_image_success(self):
        """Test successful image description."""
        provider = OpenAIVisionProvider(
            api_key="test-key",
            model="gpt-4o",
        )
        
        mock_response = MagicMock()
        mock_response.choices = [MagicMock(message=MagicMock(content="OpenAI description"))]
        mock_response.usage = MagicMock(prompt_tokens=100, completion_tokens=50)
        
        mock_client = MagicMock()
        mock_client.chat.completions.create = AsyncMock(return_value=mock_response)
        provider._client = mock_client
        
        result = await provider.describe_image(
            image_bytes=b"fake image data",
            image_format="png",
        )
        
        assert result == "OpenAI description"

    @pytest.mark.asyncio
    async def test_describe_image_handles_error(self):
        """Test error handling in describe_image."""
        provider = OpenAIVisionProvider(
            api_key="test-key",
            model="gpt-4o",
        )
        
        mock_client = MagicMock()
        mock_client.chat.completions.create = AsyncMock(side_effect=Exception("API error"))
        provider._client = mock_client
        
        result = await provider.describe_image(
            image_bytes=b"fake image data",
            image_format="png",
        )
        
        assert "error" in result.lower() or "Error" in result


class TestAzureOpenAIVisionProviderGetClient:
    """Tests for AzureOpenAIVisionProvider._get_client method."""

    @pytest.mark.asyncio
    async def test_get_client_returns_cached(self):
        """Test that client is cached."""
        provider = AzureOpenAIVisionProvider(
            api_key="test-key",
            endpoint="https://test.openai.azure.com",
            deployment="gpt-4-vision",
        )
        
        mock_client = MagicMock()
        provider._client = mock_client
        
        result = await provider._get_client()
        
        assert result is mock_client

    @pytest.mark.asyncio
    async def test_get_client_initializes_when_none(self):
        """Test that client initializes when None."""
        provider = AzureOpenAIVisionProvider(
            api_key="test-key",
            endpoint="https://test.openai.azure.com",
            deployment="gpt-4-vision",
        )
        
        assert provider._client is None
        
        with patch("openai.AsyncAzureOpenAI") as mock_client_class:
            mock_client = MagicMock()
            mock_client_class.return_value = mock_client
            
            result = await provider._get_client()
            
            assert result is mock_client


class TestOpenAIVisionProviderGetClient:
    """Tests for OpenAIVisionProvider._get_client method."""

    @pytest.mark.asyncio
    async def test_get_client_returns_cached(self):
        """Test that client is cached."""
        provider = OpenAIVisionProvider(
            api_key="test-key",
            model="gpt-4o",
        )
        
        mock_client = MagicMock()
        provider._client = mock_client
        
        result = await provider._get_client()
        
        assert result is mock_client


class TestAnthropicVisionProvider:
    """Tests for AnthropicVisionProvider class."""

    def test_initialization(self):
        """Test provider initialization."""
        from atticus.tools.feishu_mcp.vision_providers import AnthropicVisionProvider
        
        provider = AnthropicVisionProvider(
            api_key="test-key",
            model="claude-3-sonnet-20240229",
        )
        
        assert provider.api_key == "test-key"
        assert provider.model == "claude-3-sonnet-20240229"
        assert provider._client is None

    def test_provider_type(self):
        """Test provider_type property."""
        from atticus.tools.feishu_mcp.vision_providers import AnthropicVisionProvider
        
        provider = AnthropicVisionProvider(api_key="test-key")
        
        assert provider.provider_type == VisionProviderType.ANTHROPIC

    def test_model_name(self):
        """Test model_name property."""
        from atticus.tools.feishu_mcp.vision_providers import AnthropicVisionProvider
        
        provider = AnthropicVisionProvider(api_key="test-key", model="claude-3-opus")
        
        assert provider.model_name == "claude-3-opus"


class TestAnthropicVisionProviderGetClient:
    """Tests for AnthropicVisionProvider._get_client method."""

    @pytest.mark.asyncio
    async def test_get_client_returns_cached(self):
        """Test that client is cached."""
        from atticus.tools.feishu_mcp.vision_providers import AnthropicVisionProvider
        
        provider = AnthropicVisionProvider(api_key="test-key")
        
        mock_client = MagicMock()
        provider._client = mock_client
        
        result = await provider._get_client()
        
        assert result is mock_client

    @pytest.mark.asyncio
    async def test_get_client_initializes_when_none(self):
        """Test that client initializes when None."""
        from atticus.tools.feishu_mcp.vision_providers import AnthropicVisionProvider
        
        provider = AnthropicVisionProvider(api_key="test-key")
        
        assert provider._client is None
        
        with patch("anthropic.AsyncAnthropic") as mock_client_class:
            mock_client = MagicMock()
            mock_client_class.return_value = mock_client
            
            result = await provider._get_client()
            
            assert result is mock_client


class TestAnthropicVisionProviderDescribeImage:
    """Tests for AnthropicVisionProvider.describe_image method."""

    @pytest.mark.asyncio
    async def test_describe_image_success(self):
        """Test successful image description."""
        from atticus.tools.feishu_mcp.vision_providers import AnthropicVisionProvider
        
        provider = AnthropicVisionProvider(
            api_key="test-key",
            model="claude-3-sonnet",
        )
        
        mock_response = MagicMock()
        mock_response.content = [MagicMock(text="Image description")]
        mock_response.usage = MagicMock(input_tokens=100, output_tokens=50)
        
        mock_client = MagicMock()
        mock_client.messages.create = AsyncMock(return_value=mock_response)
        provider._client = mock_client
        
        result = await provider.describe_image(
            image_bytes=b"fake image data",
            image_format="png",
        )
        
        assert result == "Image description"

    @pytest.mark.asyncio
    async def test_describe_image_handles_error(self):
        """Test error handling in describe_image."""
        from atticus.tools.feishu_mcp.vision_providers import AnthropicVisionProvider
        
        provider = AnthropicVisionProvider(
            api_key="test-key",
            model="claude-3-sonnet",
        )
        
        mock_client = MagicMock()
        mock_client.messages.create = AsyncMock(side_effect=Exception("API Error"))
        provider._client = mock_client
        
        result = await provider.describe_image(
            image_bytes=b"fake image data",
            image_format="png",
        )
        
        assert "Error" in result or "error" in result.lower()
