"""Tests for atticus.agents.adapters.deepagents."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import BaseModel, Field

from atticus.agents.adapters.deepagents import (
    DeepAgentsOrchestrator,
    create_orchestrator_from_legacy_config,
)
from atticus.agents.core.base import SubagentDef
from atticus.agents.orchestration import OrchestratorProtocol
from atticus.tools.base import ToolDef


class SampleInput(BaseModel):
    """Sample input schema for testing."""
    query: str = Field(description="Test query")


async def sample_handler(query: str) -> str:
    """Sample async handler for testing."""
    return f"Result: {query}"


def create_sample_tool(name: str = "test_tool") -> ToolDef:
    """Create a sample ToolDef for testing."""
    return ToolDef(
        name=name,
        description=f"A {name} tool",
        parameters=SampleInput,
        handler=sample_handler,
    )


def create_sample_subagent(name: str = "test_agent") -> SubagentDef:
    """Create a sample SubagentDef for testing."""
    return SubagentDef(
        name=name,
        description=f"A {name} agent",
        system_prompt=f"You are {name}.",
        tools=[create_sample_tool(f"{name}_tool")],
    )


class TestDeepAgentsOrchestrator:
    """Tests for DeepAgentsOrchestrator."""

    def test_implements_protocol(self):
        """Test that DeepAgentsOrchestrator implements OrchestratorProtocol."""
        assert issubclass(DeepAgentsOrchestrator, OrchestratorProtocol)

    @patch("atticus.agents.adapters.deepagents.create_deep_agent")
    def test_creation(self, mock_create_deep_agent):
        """Test orchestrator creation."""
        mock_graph = MagicMock()
        mock_create_deep_agent.return_value = mock_graph

        mock_llm = MagicMock()
        tools = [create_sample_tool("tool1")]
        subagents = [create_sample_subagent("agent1")]

        orchestrator = DeepAgentsOrchestrator(
            llm=mock_llm,
            system_prompt="You are the coordinator.",
            subagents=subagents,
            tools=tools,
        )

        # Verify create_deep_agent was called
        mock_create_deep_agent.assert_called_once()
        call_kwargs = mock_create_deep_agent.call_args[1]

        assert call_kwargs["model"] is mock_llm
        assert call_kwargs["system_prompt"] == "You are the coordinator."
        assert len(call_kwargs["tools"]) == 1
        assert len(call_kwargs["subagents"]) == 1

        # Verify orchestrator properties
        assert orchestrator.llm is mock_llm
        assert orchestrator.graph is mock_graph
        assert len(orchestrator.subagents) == 1
        assert len(orchestrator.tools) == 1

    @patch("atticus.agents.adapters.deepagents.create_deep_agent")
    @pytest.mark.asyncio
    async def test_invoke(self, mock_create_deep_agent):
        """Test orchestrator invoke method."""
        mock_graph = MagicMock()
        mock_graph.ainvoke = AsyncMock(return_value={"messages": ["result"]})
        mock_create_deep_agent.return_value = mock_graph

        orchestrator = DeepAgentsOrchestrator(
            llm=MagicMock(),
            system_prompt="You are the coordinator.",
            subagents=[],
            tools=[],
        )

        result = await orchestrator.invoke("test query", context={"key": "value"})

        mock_graph.ainvoke.assert_called_once()
        call_args = mock_graph.ainvoke.call_args
        assert call_args[0][0]["messages"] == [{"role": "user", "content": "test query"}]
        assert call_args[0][0]["context"] == {"key": "value"}
        assert result == {"messages": ["result"]}

    @patch("atticus.agents.adapters.deepagents.create_deep_agent")
    @pytest.mark.asyncio
    async def test_stream(self, mock_create_deep_agent):
        """Test orchestrator stream method."""
        mock_graph = MagicMock()

        async def mock_stream(*args, **kwargs):
            yield {"event": "on_tool_start"}
            yield {"event": "on_tool_end"}

        mock_graph.astream_events = mock_stream
        mock_create_deep_agent.return_value = mock_graph

        orchestrator = DeepAgentsOrchestrator(
            llm=MagicMock(),
            system_prompt="You are the coordinator.",
            subagents=[],
            tools=[],
        )

        events = []
        async for event in orchestrator.stream("test query"):
            events.append(event)

        assert len(events) == 2
        assert events[0]["event"] == "on_tool_start"
        assert events[1]["event"] == "on_tool_end"


class TestCreateOrchestratorFromLegacyConfig:
    """Tests for create_orchestrator_from_legacy_config helper."""

    @patch("atticus.agents.adapters.deepagents.create_deep_agent")
    def test_creates_orchestrator(self, mock_create_deep_agent):
        """Test creating orchestrator from legacy config."""
        mock_graph = MagicMock()
        mock_create_deep_agent.return_value = mock_graph

        mock_llm = MagicMock()
        legacy_subagents = [{"name": "agent1", "description": "Agent 1", "tools": []}]
        legacy_tools = [MagicMock()]

        orchestrator = create_orchestrator_from_legacy_config(
            llm=mock_llm,
            system_prompt="You are the coordinator.",
            subagents=legacy_subagents,
            tools=legacy_tools,
        )

        # Verify it's a DeepAgentsOrchestrator
        assert isinstance(orchestrator, DeepAgentsOrchestrator)
        assert orchestrator.graph is mock_graph
        assert orchestrator.llm is mock_llm

        # Legacy config means empty _subagents and _tools
        assert orchestrator._subagents == []
        assert orchestrator._tools == []
