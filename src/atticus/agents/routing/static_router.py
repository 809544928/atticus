"""Static Router - 按 agent_name 从 agent_config 加载，再按 agent_type 路由。

- get_agent_for_request(agent_name) -> (agent, agent_name); 先查 agent_config，再选 Coordinator 或 CustomDebug
- list_agent_options() -> 从 agent_config 表查全部
"""

from __future__ import annotations

import logging

from atticus.agents.core.base_agent import BaseAgent
from atticus.agents.endpoints.coordinator_agent import get_coordinator_agent
from atticus.agents.endpoints.custom_debug import get_custom_debug_agent
from atticus.infra.agent_config_store import AGENT_NAME_DEFAULT, AgentConfigStore

logger = logging.getLogger(__name__)

AGENT_RUN_PATH_PREFIX = "/atticus/agent"


_LANGFUSE_ANALYST_NAMES = frozenset({"langfuse-analyst", "langfuse-analyst-agent"})

# Source-driven 路由：source 标识完全决定 agent 选择，与 agent_name / agent_config
# 无关。每个 harness 类对话场景对应一个独立 endpoint agent；前端在请求里带
# ``source=<key>`` 即可命中，无需协调 agent_name 与 agent_config。
_SOURCE_DRIVEN_AGENTS: dict[str, str] = {
    "experiment_harness": "experiment-harness-agent",
}


def _get_langfuse_analyst() -> BaseAgent:
    from atticus.agents.endpoints.langfuse_analyst import get_langfuse_analyst_agent

    return get_langfuse_analyst_agent()


def _get_experiment_harness_agent() -> BaseAgent:
    from atticus.agents.endpoints.experiment_harness_agent import (
        get_experiment_harness_agent,
    )

    return get_experiment_harness_agent()


def _resolve_source_driven_agent(source: str | None) -> tuple[BaseAgent, str] | None:
    """source-driven 旁路：source 命中专用 agent 时直接返回。

    返回的 effective agent_name 是 agent 自己的 ``name`` ─ 让下游 trace /
    日志能识别真实执行体，而不是误用上游请求里的 agent_name（对 harness
    场景而言是 noise）。
    """
    if not source:
        return None
    agent_key = _SOURCE_DRIVEN_AGENTS.get(source)
    if not agent_key:
        return None
    if agent_key == "experiment-harness-agent":
        agent = _get_experiment_harness_agent()
        return agent, agent.name
    # Future source-driven agents go here.
    return None


async def get_agent_for_request(
    agent_name: str | None = None,
    *,
    source: str | None = None,
) -> tuple[BaseAgent, str]:
    """根据 agent_name 与 source 路由到具体 Agent。

    优先级：source-driven > agent_config(agent_name) > 兜底 coordinator。

    source-driven 适用于由对话入口（而非 agent 配置）决定行为的场景，例如
    评测中心的 ``experiment_harness``——这类场景不应被 ``agent_name`` 干扰。
    """
    resolved = _resolve_source_driven_agent(source)
    if resolved is not None:
        return resolved

    lookup = (agent_name or "").strip() or AGENT_NAME_DEFAULT
    store = AgentConfigStore()
    config = await store.get_config(lookup) if store.db is not None else None
    if not config:
        if lookup in _LANGFUSE_ANALYST_NAMES:
            return _get_langfuse_analyst(), lookup
        logger.warning("Agent config not found: %s, using coordinator", lookup)
        return get_coordinator_agent(), AGENT_NAME_DEFAULT
    atype = (config.get("agent_type") or "custom").strip().lower()
    name = config.get("agent_name") or lookup
    if atype == "custom":
        return get_custom_debug_agent(), name
    if atype == "langfuse-analyst":
        return _get_langfuse_analyst(), name
    return get_coordinator_agent(), name


async def list_agent_options() -> list[dict[str, str]]:
    """从 agent_config 表返回所有可用 agent 选项（含 copyPath、source、description）。

    返回顺序：系统内置类型（system）优先，其次按 agent_name 升序，保证
    前端下拉列表中 default 等系统 agent 始终排在最前面。
    """
    store = AgentConfigStore()
    if store.db is None:
        return []
    configs = await store.list_configs(skip=0, limit=500)
    options: list[dict[str, str]] = []
    for cfg in configs:
        name = str(cfg.get("agent_name") or "")
        if not name:
            continue
        atype = cfg.get("agent_type") or "custom"
        options.append(
            {
                "agentType": atype,
                "agentName": name,
                "label": name,
                "source": atype,
                "copyPath": f"{AGENT_RUN_PATH_PREFIX}/{name}/run",
                "description": cfg.get("description") or "",
            }
        )
    options.sort(
        key=lambda o: (
            0 if (o.get("agentType") or "").strip().lower() == "system" else 1,
            o.get("agentName") or "",
        )
    )
    return options
