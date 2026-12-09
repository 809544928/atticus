from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal


@dataclass
class ToolSpec:
    name: str
    description: str


@dataclass
class SubAgentSpec:
    name: str
    description: str
    tool_summary: str
    use_cases: str


@dataclass
class SkillSpec:
    name: str
    description: str
    path: str  # Path to SKILL.md; full content loaded on-demand via get_skill_procedure(skill_name)
    agents: list[str] | None = (
        None  # If None, available to all agents; else only these endpoint/agent ids
    )


@dataclass
class ExternalSkillSpec:
    """外部 skill 在 system prompt 与运行期 registry 之间的传递载体（设计 §6.1 / §6.3）。

    与 :class:`SkillSpec` 隔离：
    - 内置侧用 ``SkillSpec`` + 本地文件路径
    - 外部侧用 ``ExternalSkillSpec`` + ``(item_id, commit_sha)`` ─ 运行期按 OSS key 反查
    """

    name: str
    description: str
    item_id: str
    commit_sha: str


@dataclass
class EndpointPromptConfig:
    # Section 1: Identity
    agent_name: str
    endpoint_name: str
    endpoint_description: str
    role_description: str

    # Section 2: Env
    mode: Literal["coordinator", "specialist", "single"]

    # Section 3: Tools
    tools: list[ToolSpec] = field(default_factory=list)

    # Section 5: Subagents (coordinator only)
    subagents: list[SubAgentSpec] | None = None

    # Section 6: Skills (single + select specialists)
    skills: list[SkillSpec] | None = None

    # Section 6b: External skills (user-authorized; loaded on-demand via OSS)
    external_skills: list[ExternalSkillSpec] | None = None

    # Section 7: Domain knowledge (markdown paths, to be loaded by caller)
    domain_knowledge: str | None = None

    # Section 8: Analysis guidelines
    analysis_guidelines: str | None = None

    # Section 12: Events
    include_events: bool = False
    event_time_window: str = "2h"
    events: list[dict] | None = None

    # Rendering: which Jinja2 template under prompt_template/templates/ to use.
    # Defaults to the shared coordinator template; specialised endpoints (e.g.
    # LangfuseAnalyst) can point to a dedicated template.
    template_name: str = "template.jinja2"
