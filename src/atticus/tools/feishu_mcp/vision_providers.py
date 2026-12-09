"""Vision model providers for image analysis.

This module provides an abstraction layer for different vision model providers,
allowing easy switching between Azure OpenAI, OpenAI, Anthropic Claude, etc.

All providers support optional Langfuse tracing for observability.
"""

import base64
import hashlib
import logging
from abc import ABC, abstractmethod
from enum import Enum
from typing import Any, Optional

logger = logging.getLogger(__name__)


def _get_image_hash(image_bytes: bytes) -> str:
    """Get a short hash of image bytes for logging (avoid logging full image)."""
    return hashlib.md5(image_bytes).hexdigest()[:8]


class VisionProviderType(str, Enum):
    """Supported vision provider types."""
    AZURE_OPENAI = "azure_openai"
    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    # Future providers can be added here
    # GOOGLE = "google"
    # LOCAL = "local"


# Default prompt for image analysis
DEFAULT_VISION_PROMPT = """Analyze this image and extract ALL actionable information:

1. If it's a TABLE: Extract all rows and columns with exact values (thresholds, limits, configurations)
2. If it's a CHART/GRAPH: Read specific numbers, time points, trends, and anomalies
3. If it's a FLOWCHART: List each step and decision point with conditions
4. If it's an ARCHITECTURE DIAGRAM: Identify components, connections, and data flow
5. If it's a SCREENSHOT: Extract error messages, status codes, metric values

Focus on extracting concrete data (numbers, thresholds, error codes) that would help diagnose issues.
Respond in the same language as any text visible in the image."""


class VisionProvider(ABC):
    """Abstract base class for vision model providers."""
    
    @property
    @abstractmethod
    def provider_type(self) -> VisionProviderType:
        """Return the provider type identifier."""
        ...
    
    @property
    @abstractmethod
    def model_name(self) -> str:
        """Return the model name for logging/tracing."""
        ...
    
    @abstractmethod
    async def describe_image(
        self,
        image_bytes: bytes,
        image_format: str = "png",
        prompt: str = DEFAULT_VISION_PROMPT,
    ) -> str:
        """Analyze an image and return a text description.
        
        Args:
            image_bytes: Raw image binary data
            image_format: Image format (png, jpg, gif, webp)
            prompt: Prompt for the vision model
            
        Returns:
            Text description of the image content
        """
        ...
    
    def _encode_image(self, image_bytes: bytes, image_format: str) -> str:
        """Encode image bytes to base64 data URL."""
        image_base64 = base64.b64encode(image_bytes).decode("utf-8")
        return f"data:image/{image_format};base64,{image_base64}"
    
    def _log_to_langfuse(
        self,
        prompt: str,
        output: str,
        image_bytes: bytes,
        image_format: str,
        usage: Optional[dict] = None,
        error: Optional[str] = None,
    ) -> None:
        """Log the vision API call to Langfuse for observability.
        
        Args:
            prompt: The prompt sent to the model
            output: The model's response
            image_bytes: Image data (only hash is logged)
            image_format: Image format
            usage: Token usage information
            error: Error message if the call failed
        """
        try:
            from atticus.infra.observability import create_generation
            
            image_hash = _get_image_hash(image_bytes)
            image_size_kb = len(image_bytes) / 1024
            
            metadata = {
                "provider": self.provider_type.value,
                "image_hash": image_hash,
                "image_format": image_format,
                "image_size_kb": round(image_size_kb, 2),
            }
            
            if error:
                metadata["error"] = error
            
            create_generation(
                name="vision_analysis",
                model=self.model_name,
                input_data={
                    "prompt": prompt,
                    "image": f"[Image: {image_hash}, {image_size_kb:.1f}KB, {image_format}]",
                },
                output_data=output if not error else None,
                metadata=metadata,
                usage=usage,
            )
        except Exception as e:
            # Don't let Langfuse errors break the main flow
            logger.debug(f"Failed to log to Langfuse: {e}")


class AzureOpenAIVisionProvider(VisionProvider):
    """Azure OpenAI vision provider (GPT-4V, GPT-4o, etc.)."""
    
    def __init__(
        self,
        api_key: str,
        endpoint: str,
        deployment: str,
        api_version: str = "2024-02-15-preview",
        max_tokens: int = 2000,
    ):
        self.api_key = api_key
        self.endpoint = endpoint
        self.deployment = deployment
        self.api_version = api_version
        self.max_tokens = max_tokens
        self._client: Optional[Any] = None
    
    @property
    def provider_type(self) -> VisionProviderType:
        return VisionProviderType.AZURE_OPENAI
    
    @property
    def model_name(self) -> str:
        return f"azure/{self.deployment}"
    
    async def _get_client(self):
        """Lazy initialization of Azure OpenAI client."""
        if self._client is None:
            from openai import AsyncAzureOpenAI
            self._client = AsyncAzureOpenAI(
                api_key=self.api_key,
                api_version=self.api_version,
                azure_endpoint=self.endpoint,
            )
        return self._client
    
    async def describe_image(
        self,
        image_bytes: bytes,
        image_format: str = "png",
        prompt: str = DEFAULT_VISION_PROMPT,
    ) -> str:
        try:
            logger.debug(f"[AzureOpenAI] Analyzing image ({len(image_bytes)} bytes)")
            
            from openai.types.chat import ChatCompletionUserMessageParam
            
            client = await self._get_client()
            data_url = self._encode_image(image_bytes, image_format)
            
            # Build properly typed message
            message: ChatCompletionUserMessageParam = {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": data_url, "detail": "auto"},
                    },
                ],
            }
            
            response = await client.chat.completions.create(
                model=self.deployment,
                messages=[message],
                max_completion_tokens=self.max_tokens,
            )
            
            description = response.choices[0].message.content or ""
            
            # Extract usage info
            usage = None
            if response.usage:
                usage = {
                    "input": response.usage.prompt_tokens,
                    "output": response.usage.completion_tokens,
                    "total": response.usage.total_tokens,
                }
                logger.debug(f"[AzureOpenAI] Analysis complete (tokens: {usage['total']})")
            
            # Log to Langfuse
            self._log_to_langfuse(
                prompt=prompt,
                output=description,
                image_bytes=image_bytes,
                image_format=image_format,
                usage=usage,
            )
            
            return description
            
        except Exception as e:
            logger.error(f"[AzureOpenAI] Vision analysis failed: {e}")
            
            # Log error to Langfuse
            self._log_to_langfuse(
                prompt=prompt,
                output="",
                image_bytes=image_bytes,
                image_format=image_format,
                error=str(e),
            )
            
            return f"[图片分析失败: {str(e)}]"


class OpenAIVisionProvider(VisionProvider):
    """OpenAI vision provider (GPT-4V, GPT-4o, etc.)."""
    
    def __init__(
        self,
        api_key: str,
        model: str = "gpt-4o",
        max_tokens: int = 2000,
        base_url: Optional[str] = None,
    ):
        self.api_key = api_key
        self.model = model
        self.max_tokens = max_tokens
        self.base_url = base_url
        self._client: Optional[Any] = None
    
    @property
    def provider_type(self) -> VisionProviderType:
        return VisionProviderType.OPENAI
    
    @property
    def model_name(self) -> str:
        return self.model
    
    async def _get_client(self):
        """Lazy initialization of OpenAI client."""
        if self._client is None:
            from openai import AsyncOpenAI
            self._client = AsyncOpenAI(
                api_key=self.api_key,
                base_url=self.base_url,
            )
        return self._client
    
    async def describe_image(
        self,
        image_bytes: bytes,
        image_format: str = "png",
        prompt: str = DEFAULT_VISION_PROMPT,
    ) -> str:
        try:
            logger.debug(f"[OpenAI] Analyzing image ({len(image_bytes)} bytes)")
            
            from openai.types.chat import ChatCompletionUserMessageParam
            
            client = await self._get_client()
            data_url = self._encode_image(image_bytes, image_format)
            
            # Build properly typed message
            message: ChatCompletionUserMessageParam = {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": data_url, "detail": "auto"},
                    },
                ],
            }
            
            response = await client.chat.completions.create(
                model=self.model,
                messages=[message],
                max_tokens=self.max_tokens,
            )
            
            description = response.choices[0].message.content or ""
            
            # Extract usage info
            usage = None
            if response.usage:
                usage = {
                    "input": response.usage.prompt_tokens,
                    "output": response.usage.completion_tokens,
                    "total": response.usage.total_tokens,
                }
                logger.debug(f"[OpenAI] Analysis complete (tokens: {usage['total']})")
            
            # Log to Langfuse
            self._log_to_langfuse(
                prompt=prompt,
                output=description,
                image_bytes=image_bytes,
                image_format=image_format,
                usage=usage,
            )
            
            return description
            
        except Exception as e:
            logger.error(f"[OpenAI] Vision analysis failed: {e}")
            
            # Log error to Langfuse
            self._log_to_langfuse(
                prompt=prompt,
                output="",
                image_bytes=image_bytes,
                image_format=image_format,
                error=str(e),
            )
            
            return f"[图片分析失败: {str(e)}]"


class AnthropicVisionProvider(VisionProvider):
    """Anthropic Claude vision provider (Claude 3, etc.)."""
    
    def __init__(
        self,
        api_key: str,
        model: str = "claude-3-5-sonnet-20241022",
        max_tokens: int = 2000,
    ):
        self.api_key = api_key
        self.model = model
        self.max_tokens = max_tokens
        self._client: Optional[Any] = None
    
    @property
    def provider_type(self) -> VisionProviderType:
        return VisionProviderType.ANTHROPIC
    
    @property
    def model_name(self) -> str:
        return self.model
    
    async def _get_client(self):
        """Lazy initialization of Anthropic client."""
        if self._client is None:
            from anthropic import AsyncAnthropic
            self._client = AsyncAnthropic(api_key=self.api_key)
        return self._client
    
    async def describe_image(
        self,
        image_bytes: bytes,
        image_format: str = "png",
        prompt: str = DEFAULT_VISION_PROMPT,
    ) -> str:
        try:
            logger.debug(f"[Anthropic] Analyzing image ({len(image_bytes)} bytes)")
            
            from anthropic.types import (
                ImageBlockParam,
                TextBlockParam,
                Base64ImageSourceParam,
                MessageParam,
            )
            
            client = await self._get_client()
            image_base64 = base64.b64encode(image_bytes).decode("utf-8")
            
            # Map format to media type (must match Anthropic's expected literal types)
            media_type_map: dict[str, Base64ImageSourceParam["media_type"]] = {
                "png": "image/png",
                "jpg": "image/jpeg",
                "jpeg": "image/jpeg",
                "gif": "image/gif",
                "webp": "image/webp",
            }
            media_type = media_type_map.get(image_format.lower(), "image/png")
            
            # Build properly typed message
            image_block: ImageBlockParam = {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": media_type,
                    "data": image_base64,
                },
            }
            text_block: TextBlockParam = {
                "type": "text",
                "text": prompt,
            }
            message: MessageParam = {
                "role": "user",
                "content": [image_block, text_block],
            }
            
            response = await client.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                messages=[message],
            )
            
            # Extract text from response
            description = ""
            for block in response.content:
                if hasattr(block, "text"):
                    description += block.text
            
            # Extract usage info
            usage = {
                "input": response.usage.input_tokens,
                "output": response.usage.output_tokens,
                "total": response.usage.input_tokens + response.usage.output_tokens,
            }
            logger.debug(f"[Anthropic] Analysis complete (in: {usage['input']}, out: {usage['output']})")
            
            # Log to Langfuse
            self._log_to_langfuse(
                prompt=prompt,
                output=description,
                image_bytes=image_bytes,
                image_format=image_format,
                usage=usage,
            )
            
            return description
            
        except Exception as e:
            logger.error(f"[Anthropic] Vision analysis failed: {e}")
            
            # Log error to Langfuse
            self._log_to_langfuse(
                prompt=prompt,
                output="",
                image_bytes=image_bytes,
                image_format=image_format,
                error=str(e),
            )
            
            return f"[图片分析失败: {str(e)}]"


class VisionProviderFactory:
    """Factory for creating vision providers based on configuration."""
    
    _instance: Optional["VisionProviderFactory"] = None
    _provider: Optional[VisionProvider] = None
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance
    
    @classmethod
    def get_provider(cls) -> VisionProvider:
        """Get the configured vision provider singleton.
        
        Returns the cached provider instance, or creates one based on settings.
        """
        if cls._provider is not None:
            return cls._provider
        
        cls._provider = cls._create_provider_from_settings()
        return cls._provider
    
    @classmethod
    def set_provider(cls, provider: VisionProvider) -> None:
        """Manually set the vision provider (useful for testing)."""
        cls._provider = provider
        logger.info(f"Vision provider set to: {provider.provider_type.value}")
    
    @classmethod
    def reset(cls) -> None:
        """Reset the provider (useful for testing or reconfiguration)."""
        cls._provider = None
    
    @classmethod
    def _parse_config(cls, config_str: Optional[str]) -> Optional[dict]:
        """Parse JSON config string."""
        if not config_str:
            return None
        try:
            import json
            return json.loads(config_str)
        except Exception as e:
            logger.error(f"Failed to parse vision config JSON: {e}")
            return None
    
    @classmethod
    def _create_provider_from_settings(cls) -> VisionProvider:
        """Create a vision provider based on application settings.
        
        Uses vision_config if set, otherwise falls back to llm_config.
        Config format: {"apiUrl": "...", "apiKey": "...", "model": "...", "version": "..."}
        """
        from atticus.infra.config import dynamic_settings
        
        # Try vision_config first, then fallback to llm_config
        config = cls._parse_config(getattr(dynamic_settings, "vision_config", None))
        if not config:
            config = cls._parse_config(getattr(dynamic_settings, "llm_config", None))
        
        if not config:
            raise ValueError(
                "Neither vision_config nor llm_config is configured. "
                'Expected JSON: {"apiUrl": "...", "apiKey": "...", "model": "...", "version": "..."}'
            )
        
        api_url = config.get("apiUrl", "")
        api_key = config.get("apiKey", "")
        model = config.get("model", "gpt-4o")
        version = config.get("version", "2025-03-01-preview")
        
        if not api_url or not api_key:
            raise ValueError("Vision config missing required fields: apiUrl, apiKey")
        
        logger.info(f"Creating Azure OpenAI vision provider (model: {model})")
        return AzureOpenAIVisionProvider(
            api_key=api_key,
            endpoint=api_url,
            deployment=model,
            api_version=version,
        )


# Convenience function for backward compatibility
async def describe_image_with_vision(
    image_bytes: bytes,
    image_format: str = "png",
    prompt: str = DEFAULT_VISION_PROMPT,
) -> str:
    """Analyze an image using the configured vision provider.
    
    This is a convenience wrapper that maintains backward compatibility
    with the original vision.py interface.
    
    Args:
        image_bytes: Raw image binary data
        image_format: Image format (png, jpg, gif, webp)
        prompt: Prompt for the vision model
        
    Returns:
        Text description of the image content
    """
    provider = VisionProviderFactory.get_provider()
    return await provider.describe_image(image_bytes, image_format, prompt)

