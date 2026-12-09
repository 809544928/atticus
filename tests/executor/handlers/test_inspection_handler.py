"""Regression tests for inspection_handler langfuse_trace_id propagation.

These tests focus on the trace-stitching contract introduced for
``FastTaskAgent``: the same ``langfuse_trace_id`` must reach both the main
inspection agent and the summary generator so they show up under one Langfuse
trace.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from atticus.executor.handlers import inspection_handler


@pytest.mark.asyncio
async def test_generate_summary_delegates_to_fast_task_agent():
    """_generate_summary should invoke FastTaskAgent.run with the proper system prompt."""
    fake_agent = MagicMock()
    fake_agent.run = AsyncMock(return_value="✅ all good")

    with patch.object(inspection_handler, "FastTaskAgent", return_value=fake_agent):
        result = await inspection_handler._generate_summary(
            "raw inspection answer",
            langfuse_trace_id="lf-trace-123",
            trace_id="biz-trace-456",
        )

    assert result == "✅ all good"
    fake_agent.run.assert_awaited_once()
    kwargs = fake_agent.run.call_args.kwargs
    assert kwargs["query"] == "raw inspection answer"
    assert kwargs["system_prompt"] == inspection_handler.INSPECTION_SUMMARY_SYSTEM_PROMPT
    assert kwargs["langfuse_trace_id"] == "lf-trace-123"
    assert kwargs["trace_id"] == "biz-trace-456"
    assert kwargs["tags"] == ["inspection", "summary"]
    # parent_span_id 默认 None；单独补一个断言用例验证透传
    assert kwargs.get("parent_span_id") is None


@pytest.mark.asyncio
async def test_generate_summary_forwards_parent_span_id():
    fake_agent = MagicMock()
    fake_agent.run = AsyncMock(return_value="ok")
    with patch.object(inspection_handler, "FastTaskAgent", return_value=fake_agent):
        await inspection_handler._generate_summary(
            "answer",
            langfuse_trace_id="lf-trace",
            parent_span_id="span-parent-1",
            trace_id="biz",
        )
    assert fake_agent.run.call_args.kwargs["parent_span_id"] == "span-parent-1"


@pytest.mark.asyncio
async def test_trigger_inspection_notify_passes_langfuse_trace_id_to_summary():
    """_trigger_inspection_notify must forward langfuse_trace_id to _generate_summary."""
    sent_summary_kwargs: dict = {}

    async def fake_summary(
        answer: str, *, langfuse_trace_id=None, parent_span_id=None, trace_id=None
    ):
        sent_summary_kwargs["answer"] = answer
        sent_summary_kwargs["langfuse_trace_id"] = langfuse_trace_id
        sent_summary_kwargs["parent_span_id"] = parent_span_id
        sent_summary_kwargs["trace_id"] = trace_id
        return "summary text"

    sent_notify_kwargs: dict = {}

    def fake_build_content(**kwargs):
        sent_notify_kwargs["build"] = kwargs
        return "notify content"

    async def fake_send(content, *, group_id=None, user_ids=None, webhook_urls=None):
        sent_notify_kwargs["sent"] = {
            "content": content,
            "group_id": group_id,
            "user_ids": user_ids,
            "webhook_urls": webhook_urls,
        }

    task = {"notify_group": "g-1", "notify_persons": ["p-1"]}

    with (
        patch.object(inspection_handler, "_generate_summary", new=fake_summary),
        patch.object(inspection_handler, "build_inspection_notify_content", new=fake_build_content),
        patch.object(inspection_handler, "send_inspection_notify", new=fake_send),
    ):
        await inspection_handler._trigger_inspection_notify(
            task=task,
            task_id="t-1",
            name="my-task",
            trace_id="biz-trace",
            answer="answer body",
            is_error=False,
            langfuse_trace_id="lf-trace-xyz",
            parent_span_id="root-span-abc",
        )

    assert sent_summary_kwargs["langfuse_trace_id"] == "lf-trace-xyz"
    assert sent_summary_kwargs["parent_span_id"] == "root-span-abc"
    assert sent_summary_kwargs["trace_id"] == "biz-trace"
    assert sent_notify_kwargs["build"]["summary"] == "summary text"
    assert sent_notify_kwargs["sent"]["group_id"] == "g-1"


@pytest.mark.asyncio
async def test_trigger_inspection_notify_skips_summary_on_error():
    """When is_error=True, skip _generate_summary entirely."""
    summary_calls = []

    async def fake_summary(*args, **kwargs):
        summary_calls.append((args, kwargs))
        return ""

    async def fake_send(content, *, group_id=None, user_ids=None, webhook_urls=None):
        pass

    task = {"notify_group": "g-1", "notify_persons": []}

    with (
        patch.object(inspection_handler, "_generate_summary", new=fake_summary),
        patch.object(inspection_handler, "build_inspection_notify_content", return_value="x"),
        patch.object(inspection_handler, "send_inspection_notify", new=fake_send),
    ):
        await inspection_handler._trigger_inspection_notify(
            task=task,
            task_id="t",
            name="n",
            trace_id="tr",
            answer="err",
            is_error=True,
            langfuse_trace_id="lf",
        )

    assert summary_calls == []


@pytest.mark.asyncio
async def test_run_inspection_unregisters_trace_when_agent_resolution_fails():
    """Regression: if ``get_agent_for_request`` raises, ``_run_inspection``
    must still hit the error-notify + ``unregister_trace`` + ``update_answer``
    path so we don't leak trace_heartbeat registrations or leave request_log
    with an empty answer."""

    task = {
        "_id": "task-x",
        "enabled": True,
        "instruction": "check it",
        "agent_name": "coordinator",
        "name": "my-task",
    }

    task_store = MagicMock()
    task_store.get_by_id = AsyncMock(return_value=task)
    log_store = MagicMock()
    log_store.log_request = AsyncMock(return_value="log-1")
    log_store.update_answer = AsyncMock()

    notify_calls: list[dict] = []

    async def fake_notify(**kwargs):
        notify_calls.append(kwargs)

    unreg_calls: list[str] = []

    async def fake_unregister(trace_id):
        unreg_calls.append(trace_id)

    async def fake_register(trace_id):
        return None

    async def fake_is_restricted(key, value):
        return False

    async def fake_check_agent_disabled(agent_name):
        return (False, None, None)

    def fake_build_context(**kwargs):
        return {}

    with (
        patch.object(inspection_handler, "InspectionTaskStore", return_value=task_store),
        patch.object(inspection_handler, "RequestLogStore", return_value=log_store),
        patch.object(inspection_handler, "register_trace", new=fake_register),
        patch.object(inspection_handler, "unregister_trace", new=fake_unregister),
        patch.object(inspection_handler, "build_agent_run_context", new=fake_build_context),
        patch.object(inspection_handler, "check_agent_disabled", new=fake_check_agent_disabled),
        patch("atticus.infra.risk_control_cache.is_restricted", new=fake_is_restricted),
        patch.object(
            inspection_handler,
            "get_agent_for_request",
            new=AsyncMock(side_effect=RuntimeError("mongo down")),
        ),
        patch.object(inspection_handler, "_trigger_inspection_notify", new=fake_notify),
    ):
        await inspection_handler._run_inspection("task-x", ignore_disabled=True)

    assert len(unreg_calls) == 1, "unregister_trace must fire even when agent resolution blows up"
    assert len(notify_calls) == 1
    assert notify_calls[0]["is_error"] is True
    assert "[Error] mongo down" in notify_calls[0]["answer"]
    log_store.update_answer.assert_awaited_once()
    awaited_answer = log_store.update_answer.call_args.args[1]
    assert "mongo down" in awaited_answer


@pytest.mark.asyncio
async def test_trigger_inspection_notify_skips_when_no_recipients():
    """No group / no persons -> early return, no summary, no send."""
    summary_calls = []

    async def fake_summary(*args, **kwargs):
        summary_calls.append(1)
        return "x"

    async def fake_send(*args, **kwargs):
        summary_calls.append("send")

    with (
        patch.object(inspection_handler, "_generate_summary", new=fake_summary),
        patch.object(inspection_handler, "send_inspection_notify", new=fake_send),
    ):
        await inspection_handler._trigger_inspection_notify(
            task={"notify_group": "", "notify_persons": []},
            task_id="t",
            name="n",
            trace_id="tr",
            answer="a",
            is_error=False,
            langfuse_trace_id="lf",
        )

    assert summary_calls == []
