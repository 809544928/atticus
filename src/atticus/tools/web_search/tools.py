"""Web search tools powered by Tavily API.

Tavily is a search API optimized for AI agents, providing:
- Structured JSON responses (not raw HTML)
- Automatic content extraction and summarization
- High relevance filtering
- Fast response times

Use cases:
- Technical documentation lookup (API docs, error codes)
- Troubleshooting guides and solutions
- Security vulnerability information (CVEs)
- Open source project documentation
- Community discussions (Stack Overflow, GitHub Issues)
"""

import logging
import os
import warnings
from typing import Optional

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from atticus.infra.config import dynamic_settings

# Suppress langchain_tavily warnings about field name shadowing
# These are internal library issues that don't affect functionality
warnings.filterwarnings("ignore", message=".*shadows an attribute.*", category=UserWarning)

from langchain_tavily import TavilySearch

logger = logging.getLogger(__name__)


class WebSearchInput(BaseModel):
    """Input schema for web search tool."""
    query: str = Field(
        description="Search query. Be specific and include relevant keywords for better results."
    )
    max_results: int = Field(
        default=5,
        description="Maximum number of search results to return (default: 5, max: 10)"
    )


def _create_tavily_search() -> Optional[StructuredTool]:
    """Create Tavily search tool if API key is configured.
    
    Returns:
        TavilySearchResults tool instance or None if not configured
    """
    if not dynamic_settings.tavily_api_key:
        logger.warning(
            "Tavily API key not configured. Web search will not be available. "
            "Set TAVILY_API_KEY environment variable to enable."
        )
        return None
    
    try:
        # Set TAVILY_API_KEY environment variable for langchain-tavily
        # The library expects it to be in os.environ
        os.environ["TAVILY_API_KEY"] = dynamic_settings.tavily_api_key
        
        # Create Tavily search tool using new langchain-tavily package
        # TavilySearch is already a BaseTool, so we return it directly
        tavily_tool = TavilySearch(
            max_results=5,
            search_depth="advanced",  # Use advanced search for better results
            include_answer=True,  # Include AI-generated answer summary
            include_raw_content=False,  # Don't include full HTML to save tokens
            include_images=False,  # We don't need images for now
        )
        
        # Rename the tool for better clarity
        tavily_tool.name = "web_search"
        
        # Update description with more context
        tavily_tool.description = (
            "Search the web for real-time information, technical documentation, "
            "error solutions, and public knowledge. "
            "Use this when:\n"
            "- Looking up error codes or exception messages\n"
            "- Finding technical documentation (APIs, frameworks, tools)\n"
            "- Checking for known issues or CVEs\n"
            "- Searching for troubleshooting guides\n"
            "- Finding community discussions (Stack Overflow, GitHub)\n"
            "- Looking up external service status or announcements\n\n"
            "Examples:\n"
            "- 'Nginx 502 bad gateway common causes'\n"
            "- 'Redis connection timeout error solutions'\n"
            "- 'Kubernetes pod crash loop backoff'\n"
            "- 'Python asyncio memory leak'\n\n"
            "Returns: Structured search results with titles, URLs, and content excerpts."
        )
        
        return tavily_tool
        
    except Exception as e:
        logger.error(f"Failed to create Tavily search tool: {e}", exc_info=True)
        return None


def _get_web_search_tools() -> list:
    """Get all web search tools.
    
    Returns:
        List of web search tool instances
    """
    tools = []
    
    # Add Tavily search tool
    tavily_tool = _create_tavily_search()
    if tavily_tool:
        tools.append(tavily_tool)
        logger.info("Web search tool (Tavily) loaded successfully")
    
    return tools


# Export web search tools
web_search_tools = _get_web_search_tools()

# Log status
if web_search_tools:
    logger.info(f"Loaded {len(web_search_tools)} web search tool(s)")
else:
    logger.warning("No web search tools available. Check TAVILY_API_KEY configuration.")


def get_tool_defs() -> list:
    """Get framework-agnostic tool definitions for web search tools.

    Note: Web search tools use TavilySearch which is already a LangChain tool.
    For now, return empty list since they can't be easily converted to ToolDef.
    The web_search_tools list should be used directly for these tools.

    TODO: Implement proper ToolDef wrapper for TavilySearch.

    Returns:
        Empty list (use web_search_tools directly instead).
    """
    return []

