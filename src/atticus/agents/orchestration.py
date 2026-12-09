"""Abstract orchestrator protocol for multi-agent systems.

This module defines the OrchestratorProtocol ABC that abstracts over
different orchestration implementations (DeepAgents, Claude SDK, etc.).

Usage:
    from atticus.agents.orchestration import OrchestratorProtocol
    from atticus.agents.adapters.deepagents import DeepAgentsOrchestrator

    # Create an orchestrator
    orchestrator: OrchestratorProtocol = DeepAgentsOrchestrator(
        llm=llm,
        system_prompt=prompt,
        subagents=[subagent1, subagent2],
        tools=[tool1, tool2],
    )

    # Use uniformly
    result = await orchestrator.invoke("analyze performance", context={})
    async for event in orchestrator.stream("analyze performance"):
        handle(event)
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, AsyncIterator, Optional


class OrchestratorProtocol(ABC):
    """Abstract orchestrator that can be backed by DeepAgents or Claude SDK.

    This protocol defines the interface for multi-agent orchestrators,
    allowing the coordinator to work with different underlying implementations.

    Implementations:
        - DeepAgentsOrchestrator: Wraps deepagents.create_deep_agent()
        - ClaudeOrchestrator (future): Uses Claude Agent SDK directly
    """

    @abstractmethod
    async def invoke(
        self,
        query: str,
        context: Optional[dict[str, Any]] = None,
        config: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Execute a query and return the final result.

        Args:
            query: The user query or task to process.
            context: Optional context dict to pass to the agent.
            config: Optional config dict (e.g., thread_id, callbacks).

        Returns:
            Dict containing the final response and any metadata.
        """
        ...

    @abstractmethod
    async def stream(
        self,
        query: str,
        context: Optional[dict[str, Any]] = None,
        config: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Execute a query and stream events as they occur.

        Args:
            query: The user query or task to process.
            context: Optional context dict to pass to the agent.
            config: Optional config dict (e.g., thread_id, callbacks).

        Yields:
            Event dicts containing tool calls, messages, and other events.
        """
        ...
        # Make this an async generator
        if False:  # pragma: no cover
            yield {}  # type: ignore[misc]

    @property
    def name(self) -> str:
        """Return the orchestrator implementation name."""
        return self.__class__.__name__
