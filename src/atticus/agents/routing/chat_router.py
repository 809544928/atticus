"""Chat Router - 主菜单 / open-send 接口的独立路由。

与 ``static_router`` 的差异：
- 不读 ``agent_type``、不分发到其他 endpoint，恒定返回 ``ChatAgent``。
- 仍按 ``agent_name`` 调 ``AgentConfigStore.get_config`` 拉业务个性化字段
  （供下游 ``load_agent_prompt_config`` 使用），但 endpoint 类型固定。

意义：``ChatAgent`` 仅通过本路由 + ``/atticus/chat/open-send`` 暴露，从代码层
杜绝任何老接口路径触达 ``ChatAgent``。
"""

from __future__ import annotations

import logging

from atticus.agents.core.base_agent import BaseAgent
from atticus.agents.endpoints.chat_agent import get_chat_agent
from atticus.infra.agent_config_store import AGENT_NAME_DEFAULT, AgentConfigStore

logger = logging.getLogger(__name__)


async def get_chat_agent_for_request(agent_name: str | None = None) -> tuple[BaseAgent, str]:
    """根据 ``agent_name`` 加载业务个性化字段，但 endpoint 始终返回 ``ChatAgent``。

    返回 ``(ChatAgent 单例, 生效的 agent_name)``。``agent_name`` 解析顺序：
    传入值 → ``agent_config`` 中的 ``agent_name`` → ``AGENT_NAME_DEFAULT``。
    """
    lookup = (agent_name or "").strip() or AGENT_NAME_DEFAULT
    store = AgentConfigStore()
    config = await store.get_config(lookup) if store.db is not None else None
    if not config:
        logger.debug("chat_router: agent_config not found for %s, using lookup as effective name", lookup)
        return get_chat_agent(), lookup
    name = config.get("agent_name") or lookup
    return get_chat_agent(), name
