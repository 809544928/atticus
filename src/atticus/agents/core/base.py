"""Foundation types for framework-agnostic agent definitions.

This module provides the base abstractions for defining subagents that can be
converted to different framework formats (DeepAgents, Claude SDK, etc.).

Usage:
    from atticus.agents.base import SubagentDef
    from atticus.tools.base import ToolDef

    # Define a subagent
    subagent = SubagentDef(
        name="apm_analysis",
        description="APM Analysis - diagnose performance issues",
        system_prompt=APM_SYSTEM_PROMPT,
        tools=[tool1, tool2, ...],
    )

    # Convert to DeepAgents format
    from atticus.agents.adapters.deepagents import DeepAgentsOrchestrator
    orchestrator = DeepAgentsOrchestrator(
        llm=llm,
        system_prompt=coordinator_prompt,
        subagents=[subagent],
        tools=[coord_tools],
    )
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel

    from atticus.tools.base import ToolDef


@dataclass
class SubagentDef:
    """Framework-agnostic subagent definition.

    This is the foundation abstraction for defining subagents (specialized agents
    that handle specific domains) that can be converted to various framework formats
    (DeepAgents, Claude SDK, etc.).

    Attributes:
        name: Unique subagent name (used by coordinator to delegate).
        description: Description shown to coordinator for delegation decisions.
        system_prompt: The system prompt that defines subagent behavior.
        tools: List of ToolDef instances available to this subagent.
        model: Optional LLM model override for this subagent.
        use_cases: Optional guidance for when the coordinator should delegate to this subagent (e.g. "用户提供 GitLab URL 时...").
        tool_summary: Optional short summary of tools (e.g. "gitlab_get_file, gitlab_list_dir, ...") for coordinator prompt.
        metadata: Optional metadata for framework-specific extensions.
    """

    name: str
    description: str
    system_prompt: str
    tools: list["ToolDef"] = field(default_factory=list)
    model: Optional["BaseChatModel"] = None
    use_cases: str = ""
    tool_summary: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validate required fields."""
        if not self.name:
            raise ValueError("SubagentDef.name cannot be empty")
        if not self.description:
            raise ValueError("SubagentDef.description cannot be empty")
        if not self.system_prompt:
            raise ValueError("SubagentDef.system_prompt cannot be empty")

    def to_deepagents_dict(self) -> dict[str, Any]:
        """Convert to dict format expected by create_deep_agent().

        The DeepAgents library expects subagent configs as dicts with:
        - name: str
        - description: str
        - system_prompt: str
        - tools: list[StructuredTool]
        - model: Optional[BaseChatModel]

        Returns:
            Dict config compatible with deepagents.create_deep_agent()
        """
        from atticus.tools.adapters.langchain import to_langchain_list

        config: dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "system_prompt": self.system_prompt,
            "tools": to_langchain_list(self.tools),
        }

        if self.model is not None:
            config["model"] = self.model

        return config

    def with_tools(self, tools: list["ToolDef"]) -> "SubagentDef":
        """Return a new SubagentDef with different tools.

        This is useful for dynamically customizing subagent tools
        without modifying the original definition.
        """
        return SubagentDef(
            name=self.name,
            description=self.description,
            system_prompt=self.system_prompt,
            tools=tools,
            model=self.model,
            use_cases=self.use_cases,
            tool_summary=self.tool_summary,
            metadata=self.metadata,
        )

    def with_model(self, model: "BaseChatModel") -> "SubagentDef":
        """Return a new SubagentDef with a different model.

        This is useful for overriding the model for specific use cases
        (e.g., fast mode with cheaper models).
        """
        return SubagentDef(
            name=self.name,
            description=self.description,
            system_prompt=self.system_prompt,
            tools=self.tools,
            model=model,
            use_cases=self.use_cases,
            tool_summary=self.tool_summary,
            metadata=self.metadata,
        )

    def with_metadata(self, **kwargs: Any) -> "SubagentDef":
        """Return a new SubagentDef with additional metadata.

        This is useful for adding framework-specific extensions without
        modifying the original definition.
        """
        new_metadata = {**self.metadata, **kwargs}
        return SubagentDef(
            name=self.name,
            description=self.description,
            system_prompt=self.system_prompt,
            tools=self.tools,
            model=self.model,
            use_cases=self.use_cases,
            tool_summary=self.tool_summary,
            metadata=new_metadata,
        )
