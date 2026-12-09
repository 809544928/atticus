import json
import logging
from dataclasses import dataclass, field
from typing import Optional

from atticus.business.custom_agent import build_custom_analysis_subagents

logger = logging.getLogger(__name__)


def _parse_prompt_json(prompt: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """Parse prompt JSON string to (analysis_guidelines, domain_knowledge)."""
    if not prompt or not prompt.strip():
        return None, None
    try:
        data = json.loads(prompt)
        if not isinstance(data, dict):
            return None, None
        return (
            data.get("analysis_guidelines") or None,
            data.get("domain_knowledge") or None,
        )
    except json.JSONDecodeError:
        return None, None


@dataclass
class BusinessConfig:
    """Configuration for a specific agent (loaded from agent_config)."""
    agent_name: str
    description: str = ""
    feishu_root_node: Optional[str] = None
    metrics_sources: list[dict] = field(default_factory=list)
    mcp_servers: list[dict] = field(default_factory=list)
    # External skill 引用列表 ─ 单项 schema 见 ExternalSkillRef
    # (item_id, commit_sha, name, description, mcp_servers_snapshot)
    external_skills: list[dict] = field(default_factory=list)
    analysis_guidelines: Optional[str] = None
    domain_knowledge: Optional[str] = None

    def config_hash(self) -> str:
        import hashlib
        import json as _json

        config_data = {
            "agent_name": self.agent_name,
            "description": self.description,
            "feishu_root_node": self.feishu_root_node,
            "metrics_sources": self.metrics_sources,
            "mcp_servers": self.mcp_servers,
            "external_skills": self.external_skills,
            "analysis_guidelines": self.analysis_guidelines,
            "domain_knowledge": self.domain_knowledge,
        }
        config_str = _json.dumps(config_data, sort_keys=True)
        return hashlib.md5(config_str.encode()).hexdigest()

    async def get_deepagent_subagents(self, *, fast: bool = True) -> list[dict]:
        """会解析 domain_knowledge：若为飞书 wiki 地址则拉取正文后与 analysis_guidelines 一起注入 prompt。"""
        from atticus.agents.prompt_template.domain_knowledge_loader import resolve_domain_knowledge_content

        resolved_domain = await resolve_domain_knowledge_content(self.domain_knowledge)
        parts = [self.analysis_guidelines, resolved_domain]
        combined_prompt = "\n\n".join(p for p in parts if p and p.strip()) or None
        return build_custom_analysis_subagents(
            metrics_sources=self.metrics_sources,
            mcp_servers=self.mcp_servers,
            prompt=combined_prompt,
            fast=fast,
        )


async def get_business_config(agent_name: Optional[str]) -> Optional[BusinessConfig]:
    """从 agent_config 集合直接查询并返回 BusinessConfig，无缓存。"""
    from atticus.infra.agent_config_store import AgentConfigStore

    lookup_name = agent_name if agent_name is not None else "default"
    store = AgentConfigStore()
    config_data = await store.get_config(lookup_name)

    if not config_data:
        logger.warning("Agent config not found: %s", lookup_name)
        return None

    analysis_guidelines, domain_knowledge = _parse_prompt_json(config_data.get("prompt"))
    return BusinessConfig(
        agent_name=config_data.get("agent_name", ""),
        description=config_data.get("description", ""),
        feishu_root_node=config_data.get("feishu_root_link"),
        metrics_sources=config_data.get("metrics_sources", []),
        mcp_servers=config_data.get("mcp_servers", []),
        external_skills=config_data.get("external_skills", []),
        analysis_guidelines=analysis_guidelines,
        domain_knowledge=domain_knowledge,
    )
