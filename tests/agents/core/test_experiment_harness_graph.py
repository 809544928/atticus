"""ExperimentHarnessAgent ─ verify graph wiring (tools / skill / mode / snapshot)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest


@pytest.mark.asyncio
async def test_experiment_harness_agent_builds_graph_with_lifesaver_tools(monkeypatch):
    """Graph build uses build_experiment_harness_tools + create_deep_agent."""
    from atticus.agents.endpoints.experiment_harness_agent import ExperimentHarnessAgent

    fake_tools = [MagicMock(name="tool", description="x") for _ in range(5)]
    for t in fake_tools:
        t.name = "fake_tool"

    captured: dict = {}

    def fake_create(**kwargs):
        captured.update(kwargs)
        return "GRAPH"

    monkeypatch.setattr(
        "atticus.agents.endpoints.experiment_harness_agent.create_deep_agent",
        fake_create,
    )
    monkeypatch.setattr(
        "atticus.agents.endpoints.experiment_harness_agent.build_experiment_harness_tools",
        AsyncMock(return_value=fake_tools),
    )
    monkeypatch.setattr(
        "atticus.agents.endpoints.experiment_harness_agent.create_llm_for_agent",
        MagicMock(return_value="LLM"),
    )
    monkeypatch.setattr(
        "atticus.agents.endpoints.experiment_harness_agent.get_checkpointer",
        MagicMock(return_value="CK"),
    )

    agent = ExperimentHarnessAgent()
    graph = await agent._get_graph(
        query="hi",
        agent_name="default",
        context={
            "source": "experiment_harness",
            "experiment_harness_mode": "generate",
            "experiment_snapshot": {"name": "x"},
        },
    )

    assert graph == "GRAPH"
    # Tools wired through
    assert captured["tools"] == fake_tools
    # No subagents
    assert captured["subagents"] == []
    # System prompt contains mode + snapshot markers from the template
    assert "generate" in captured["system_prompt"]
    assert "EXPERIMENT_PATCH" in captured["system_prompt"]
    # Snapshot JSON makes it into the prompt
    assert '"name": "x"' in captured["system_prompt"]


@pytest.mark.asyncio
async def test_experiment_harness_agent_edit_mode_directive(monkeypatch):
    """edit mode 应在 prompt 中体现 '默认只动用户明确提及的字段' 的边界。"""
    from atticus.agents.endpoints.experiment_harness_agent import ExperimentHarnessAgent

    captured: dict = {}

    def fake_create(**kwargs):
        captured.update(kwargs)
        return "GRAPH"

    monkeypatch.setattr(
        "atticus.agents.endpoints.experiment_harness_agent.create_deep_agent",
        fake_create,
    )
    monkeypatch.setattr(
        "atticus.agents.endpoints.experiment_harness_agent.build_experiment_harness_tools",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(
        "atticus.agents.endpoints.experiment_harness_agent.create_llm_for_agent",
        MagicMock(return_value="LLM"),
    )
    monkeypatch.setattr(
        "atticus.agents.endpoints.experiment_harness_agent.get_checkpointer",
        MagicMock(return_value="CK"),
    )

    agent = ExperimentHarnessAgent()
    await agent._get_graph(
        query="hi",
        context={
            "source": "experiment_harness",
            "experiment_harness_mode": "edit",
            "experiment_snapshot": {"spec": {"datasource": "x"}},
        },
    )

    prompt = captured["system_prompt"]
    assert "edit" in prompt
    assert "默认只动用户明确提及的字段" in prompt


@pytest.mark.asyncio
async def test_experiment_harness_agent_uses_model_override(monkeypatch):
    """Explicit model_name should override default agent model."""
    from atticus.agents.endpoints.experiment_harness_agent import ExperimentHarnessAgent

    monkeypatch.setattr(
        "atticus.agents.endpoints.experiment_harness_agent.create_deep_agent",
        MagicMock(return_value="GRAPH"),
    )
    monkeypatch.setattr(
        "atticus.agents.endpoints.experiment_harness_agent.build_experiment_harness_tools",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(
        "atticus.agents.endpoints.experiment_harness_agent.get_checkpointer",
        MagicMock(return_value="CK"),
    )
    create_with_model = MagicMock(return_value="LLM-OVERRIDE")
    create_for_agent = MagicMock(return_value="LLM-DEFAULT")
    monkeypatch.setattr(
        "atticus.agents.endpoints.experiment_harness_agent.create_llm_with_model",
        create_with_model,
    )
    monkeypatch.setattr(
        "atticus.agents.endpoints.experiment_harness_agent.create_llm_for_agent",
        create_for_agent,
    )

    agent = ExperimentHarnessAgent()
    await agent._get_graph(
        query="hi",
        context={"source": "experiment_harness", "experiment_harness_mode": "generate"},
        model_name="gpt-test",
    )

    create_with_model.assert_called_once_with("gpt-test", agent.endpoint_name)
    create_for_agent.assert_not_called()


def test_get_experiment_harness_agent_is_singleton():
    from atticus.agents.endpoints.experiment_harness_agent import (
        get_experiment_harness_agent,
    )

    a1 = get_experiment_harness_agent()
    a2 = get_experiment_harness_agent()
    assert a1 is a2
    assert a1.name == "experiment-harness-agent"
    assert a1.endpoint_name == "experiment-harness"


@pytest.mark.asyncio
async def test_coordinator_base_no_longer_handles_experiment_harness_source():
    """旧路径已下线：CoordinatorBase 不再识别 source=experiment_harness。

    现在该 source 在 static_router 层就被旁路到 ExperimentHarnessAgent。
    本测试守护重构不被回滚。
    """
    from atticus.agents.core.coordinator_base import CoordinatorBaseAgent

    assert not hasattr(CoordinatorBaseAgent, "_build_experiment_harness_graph")
