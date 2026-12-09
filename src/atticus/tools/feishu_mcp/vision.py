"""Vision model integration for image analysis.

This module provides backward-compatible access to vision model functionality.
The actual implementation is now in vision_providers.py, which supports multiple
providers (Azure OpenAI, OpenAI, Anthropic Claude, etc.).

For new code, consider using VisionProviderFactory directly from vision_providers.py.
"""

import logging

from atticus.tools.feishu_mcp.vision_providers import (
    DEFAULT_VISION_PROMPT,
    VisionProvider,
    VisionProviderFactory,
    VisionProviderType,
    AzureOpenAIVisionProvider,
    OpenAIVisionProvider,
    AnthropicVisionProvider,
    describe_image_with_vision,
)

logger = logging.getLogger(__name__)


# Re-export for backward compatibility
__all__ = [
    "DEFAULT_VISION_PROMPT",
    "VisionProvider",
    "VisionProviderFactory",
    "VisionProviderType",
    "AzureOpenAIVisionProvider",
    "OpenAIVisionProvider",
    "AnthropicVisionProvider",
    "describe_image_with_vision",
]

