from atticus.agents.core.base_agent import BaseAgent
from atticus.agents.endpoints.chat_agent import ChatAgent, get_chat_agent
from atticus.agents.endpoints.coordinator_agent import CoordinatorAgent, get_coordinator_agent
from atticus.agents.endpoints.custom_debug import CustomDebugAgent, get_custom_debug_agent
from atticus.agents.routing.chat_router import get_chat_agent_for_request
from atticus.agents.routing.static_router import get_agent_for_request

__all__ = [
    # Core types
    "BaseAgent",
    # Built-in endpoints
    "ChatAgent",
    "CoordinatorAgent",
    "CustomDebugAgent",
    # Routing / factory functions
    "get_agent_for_request",
    "get_chat_agent",
    "get_chat_agent_for_request",
    "get_coordinator_agent",
    "get_custom_debug_agent",
]
