"""Agent adapters for converting SubagentDef to framework-specific formats.

This package provides adapter implementations for the OrchestratorProtocol:

- deepagents: Uses deepagents.create_deep_agent() for orchestration
- claude (future): Uses Claude Agent SDK directly

Usage:
    from atticus.agents.adapters.deepagents import DeepAgentsOrchestrator

    orchestrator = DeepAgentsOrchestrator(
        llm=llm,
        system_prompt=prompt,
        subagents=[subagent1, subagent2],
        tools=[tool1, tool2],
    )
"""

from atticus.agents.adapters.deepagents import DeepAgentsOrchestrator

__all__ = ["DeepAgentsOrchestrator"]
