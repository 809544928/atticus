"""Shared helpers for risk control (agent/user).

Provides a single place to:
- Resolve a stable agent_id from agent_name
- Check whether the agent is currently disabled via Redis
- Check whether the current user is frozen
- Reuse consistent blocked messages for all callers
"""

from __future__ import annotations

import logging
from typing import Tuple

from atticus.infra.agent_config_store import AGENT_NAME_DEFAULT, AgentConfigStore
from atticus.infra.risk_control_cache import is_restricted

logger = logging.getLogger(__name__)

# Unified user-facing blocked messages.
AGENT_BLOCKED_MESSAGE = "当前能力已被风控管控禁用，本次未实际执行，请稍后再试或联系管理员解除。"
USER_FROZEN_MESSAGE = "当前账号已被管控冻结，暂无法发起新的对话，请联系管理员或稍后再试。"


async def check_agent_disabled(agent_name: str | None) -> Tuple[bool, str, str]:
    """Resolve agent_id from agent_name and check disable_agent restriction.

    Returns:
        blocked:   True if agent is disabled by risk control
        agent_id:  Stable identifier used for restriction key
        message:   User-facing blocked message (empty when not blocked)
    """
    lookup = (agent_name or "").strip() or AGENT_NAME_DEFAULT
    agent_id = lookup

    try:
        store = AgentConfigStore()
        cfg = await store.get_config(lookup)
        if cfg:
            agent_id = str(cfg.get("id") or cfg.get("_id") or lookup)
    except Exception:
        logger.warning("agent_risk_control: failed to resolve agent_id for %s", lookup, exc_info=True)

    try:
        if await is_restricted("disable_agent", agent_id):
            return True, agent_id, AGENT_BLOCKED_MESSAGE
    except Exception:
        logger.warning("agent_risk_control: failed to check restriction for %s", agent_id, exc_info=True)

    return False, agent_id, ""


async def check_user_frozen(user_id: str | None) -> Tuple[bool, str]:
    """Check whether a user is frozen via freeze_user restriction."""
    uid = (user_id or "").strip()
    if not uid:
        return False, ""
    try:
        if await is_restricted("freeze_user", uid):
            return True, USER_FROZEN_MESSAGE
    except Exception:
        logger.warning("agent_risk_control: failed to check freeze_user for %s", uid, exc_info=True)
    return False, ""

