"""Smoke: source=experiment_harness should route to ExperimentHarnessAgent.

After the refactor the dispatch happens in ``static_router.get_agent_for_request``
(not inside ``CoordinatorBaseAgent._get_graph`` like the original draft).
"""

from __future__ import annotations

from unittest.mock import patch

import pytest


@pytest.mark.asyncio
async def test_source_experiment_harness_returns_experiment_harness_agent():
    from atticus.agents.endpoints.experiment_harness_agent import (
        get_experiment_harness_agent,
    )
    from atticus.agents.routing.static_router import get_agent_for_request

    agent, name = await get_agent_for_request(
        agent_name="some-random-agent",
        source="experiment_harness",
    )

    expected = get_experiment_harness_agent()
    assert agent is expected
    assert name == expected.name


@pytest.mark.asyncio
async def test_source_other_does_not_short_circuit_to_experiment_harness():
    """source 不在 _SOURCE_DRIVEN_AGENTS 时走正常 agent_config 路径。"""
    from atticus.agents.endpoints.coordinator_agent import get_coordinator_agent
    from atticus.agents.routing.static_router import get_agent_for_request

    with patch("atticus.agents.routing.static_router.AgentConfigStore") as mock_store_cls:
        mock_store = mock_store_cls.return_value
        mock_store.db = None  # 触发 fallback 到 coordinator
        agent, name = await get_agent_for_request(
            agent_name="default",
            source="chat_send",
        )

    assert agent is get_coordinator_agent()
    assert name


@pytest.mark.asyncio
async def test_source_none_keeps_legacy_behaviour():
    """不传 source 时维持原有 agent_config 路由（向后兼容）。"""
    from atticus.agents.endpoints.coordinator_agent import get_coordinator_agent
    from atticus.agents.routing.static_router import get_agent_for_request

    with patch("atticus.agents.routing.static_router.AgentConfigStore") as mock_store_cls:
        mock_store = mock_store_cls.return_value
        mock_store.db = None
        agent, _name = await get_agent_for_request(agent_name="default")

    assert agent is get_coordinator_agent()
