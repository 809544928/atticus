"""DeepAgents adapter implementing OrchestratorProtocol.

This module wraps the deepagents.create_deep_agent() function to provide
a consistent OrchestratorProtocol interface.

Usage:
    from atticus.agents.adapters.deepagents import DeepAgentsOrchestrator
    from atticus.agents.base import SubagentDef

    orchestrator = DeepAgentsOrchestrator(
        llm=llm,
        system_prompt=prompt,
        subagents=[subagent1, subagent2],
        tools=[tool1, tool2],
        checkpointer=checkpointer,
    )

    # Invoke
    result = await orchestrator.invoke("analyze performance")

    # Stream
    async for event in orchestrator.stream("analyze performance"):
        handle(event)
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, AsyncIterator, Optional

from deepagents import create_deep_agent

from atticus.agents.core.backend import create_agent_backend
from atticus.agents.orchestration import OrchestratorProtocol

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel
    from langgraph.checkpoint.base import BaseCheckpointSaver

    from atticus.agents.base import SubagentDef
    from atticus.tools.base import ToolDef


class DeepAgentsOrchestrator(OrchestratorProtocol):
    """DeepAgents-based orchestrator implementation.

    This wraps the deepagents library to provide the OrchestratorProtocol
    interface, allowing the coordinator to work with the existing deepagents
    infrastructure.

    Attributes:
        graph: The compiled LangGraph agent.
        llm: The LLM model used for the coordinator.
        system_prompt: The coordinator system prompt.
    """

    def __init__(
        self,
        llm: "BaseChatModel",
        system_prompt: str,
        subagents: list["SubagentDef"],
        tools: list["ToolDef"],
        checkpointer: Optional["BaseCheckpointSaver"] = None,
    ):
        """Initialize the DeepAgentsOrchestrator.

        Args:
            llm: The LLM model to use for the coordinator agent.
            system_prompt: The system prompt for the coordinator.
            subagents: List of SubagentDef instances for delegation.
            tools: List of ToolDef instances for the coordinator.
            checkpointer: Optional LangGraph checkpointer for state persistence.
        """
        from atticus.tools.adapters.langchain import to_langchain_list

        self.llm = llm
        self.system_prompt = system_prompt
        self._subagents = subagents
        self._tools = tools
        self._checkpointer = checkpointer

        # Convert tools and subagents to DeepAgents format
        langchain_tools = to_langchain_list(tools)
        subagent_configs = [s.to_deepagents_dict() for s in subagents]

        # Create the deep agent graph
        self.graph = create_deep_agent(
            model=llm,
            tools=langchain_tools,
            system_prompt=system_prompt,
            subagents=subagent_configs,
            checkpointer=checkpointer,
            backend=create_agent_backend,
        )

    async def invoke(
        self,
        query: str,
        context: Optional[dict[str, Any]] = None,
        config: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Execute a query and return the final result.

        Args:
            query: The user query or task to process.
            context: Optional context dict to pass to the agent state.
            config: Optional config dict (e.g., thread_id, callbacks).

        Returns:
            Dict containing the final response and messages.
        """
        safe_content = (query or "").strip()
        input_messages: dict[str, Any] = {
            "messages": [{"role": "user", "content": safe_content}],
        }
        if context:
            input_messages["context"] = context

        config = config or {}
        config.setdefault("recursion_limit", 100)

        return await self.graph.ainvoke(input_messages, config=config)

    async def stream(
        self,
        query: str,
        context: Optional[dict[str, Any]] = None,
        config: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Execute a query and stream events as they occur.

        Args:
            query: The user query or task to process.
            context: Optional context dict to pass to the agent state.
            config: Optional config dict (e.g., thread_id, callbacks).

        Yields:
            Event dicts from astream_events (v2 format).
        """
        safe_content = (query or "").strip()
        input_messages: dict[str, Any] = {
            "messages": [{"role": "user", "content": safe_content}],
        }
        if context:
            input_messages["context"] = context

        config = config or {}
        config.setdefault("recursion_limit", 100)

        async for event in self.graph.astream_events(
            input_messages, config=config, version="v2"
        ):
            yield event

    @property
    def subagents(self) -> list["SubagentDef"]:
        """Return the list of subagents."""
        return self._subagents

    @property
    def tools(self) -> list["ToolDef"]:
        """Return the list of coordinator tools."""
        return self._tools


def create_orchestrator_from_legacy_config(
    llm: "BaseChatModel",
    system_prompt: str,
    subagents: list[dict[str, Any]],
    tools: list[Any],
    checkpointer: Optional["BaseCheckpointSaver"] = None,
) -> DeepAgentsOrchestrator:
    """Create an orchestrator from legacy dict-based configs.

    This is a compatibility helper for gradual migration. It accepts the
    old-style dict configs and LangChain tools, and creates an orchestrator.

    Note: This function directly uses the legacy configs without converting
    them to ToolDef/SubagentDef, so it's a shallow adapter for backward
    compatibility during migration.

    Args:
        llm: The LLM model to use.
        system_prompt: The coordinator system prompt.
        subagents: List of subagent config dicts (legacy format).
        tools: List of LangChain StructuredTool instances (legacy format).
        checkpointer: Optional LangGraph checkpointer.

    Returns:
        A DeepAgentsOrchestrator instance wrapping the legacy configs.
    """
    # Create the graph directly with legacy configs
    graph = create_deep_agent(
        model=llm,
        tools=tools,
        system_prompt=system_prompt,
        subagents=subagents,
        checkpointer=checkpointer,
        backend=create_agent_backend,
    )

    # Create a minimal orchestrator wrapper
    orchestrator = object.__new__(DeepAgentsOrchestrator)
    orchestrator.llm = llm
    orchestrator.system_prompt = system_prompt
    orchestrator._subagents = []  # Legacy configs, no SubagentDef
    orchestrator._tools = []  # Legacy tools, no ToolDef
    orchestrator._checkpointer = checkpointer
    orchestrator.graph = graph

    return orchestrator
