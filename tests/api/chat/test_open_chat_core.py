"""Unit tests for ``_run_open_chat_core``.

覆盖四条核心路径：正常 / user_frozen / agent_disabled / agent stream 抛异常 →
internal_error。``ChatStreamStore`` / ``RequestLogStore`` / 风控 / agent 全部
mock，避免依赖 Redis / Mongo / LLM。
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from atticus.api.chat.open_chat import _run_open_chat_core


def _make_async_stream(events: list[dict[str, Any]]):
    """构造一个返回固定 events 列表的 ``async for`` 可迭代对象。"""

    async def _gen():
        for ev in events:
            yield ev

    return _gen()


@pytest.fixture
def mock_stream_store_cls():
    """patch ``ChatStreamStore`` 类，使每个实例化都返回同一个 AsyncMock 实例。"""
    instance = MagicMock()
    instance.push_event = AsyncMock()
    instance.mark_done = AsyncMock()
    with patch("atticus.api.chat.open_chat.ChatStreamStore", return_value=instance) as cls:
        cls.instance = instance
        yield cls


@pytest.fixture
def mock_log_store_cls():
    """patch ``RequestLogStore``，``update_answer`` 全部 AsyncMock。"""
    instance = MagicMock()
    instance.update_answer = AsyncMock()
    with patch("atticus.api.chat.open_chat.RequestLogStore", return_value=instance) as cls:
        cls.instance = instance
        yield cls


@pytest.fixture
def mock_resolve_image_urls():
    with patch(
        "atticus.api.chat.open_chat._resolve_image_urls", new=AsyncMock(return_value=None)
    ) as m:
        yield m


class TestRunOpenChatCore:
    """``_run_open_chat_core`` 四条主要路径。"""

    @pytest.mark.asyncio
    async def test_normal_path_returns_final_content(
        self, mock_stream_store_cls, mock_log_store_cls, mock_resolve_image_urls
    ):
        """正常路径：风控放行 → stream 出 message 事件 → 写 Mongo + mark_done。"""
        with (
            patch(
                "atticus.api.chat.open_chat.check_user_frozen",
                new=AsyncMock(return_value=(False, "")),
            ),
            patch(
                "atticus.api.chat.open_chat.check_agent_disabled",
                new=AsyncMock(return_value=(False, "agent-id", "")),
            ),
            patch(
                "atticus.api.chat.open_chat.get_chat_agent_for_request",
                new=AsyncMock(),
            ) as mock_get_agent,
        ):
            agent = MagicMock()
            agent.stream = MagicMock(
                return_value=_make_async_stream(
                    [
                        {"type": "tool_start", "tool": "foo"},
                        {"type": "content_delta", "content": "Hel"},
                        {"type": "content_delta", "content": "lo"},
                        {"type": "message", "content": "Hello world"},
                    ]
                )
            )
            mock_get_agent.return_value = (agent, "default")

            result = await _run_open_chat_core(
                trace_id="t1",
                query="q",
                agent_name="default",
                user_id="u@example.com",
                session_id="s1",
                image_urls=None,
                model_name=None,
            )

            assert result.blocked_reason is None
            assert result.final_content == "Hello world"
            assert result.trace_id == "t1"
            assert result.session_id == "s1"

            mock_log_store_cls.instance.update_answer.assert_awaited_once_with(
                trace_id="t1", answer="Hello world"
            )
            mock_stream_store_cls.instance.mark_done.assert_awaited_once_with("t1")
            # tool_start 事件应被 push 到 Redis
            mock_stream_store_cls.instance.push_event.assert_awaited()

    @pytest.mark.asyncio
    async def test_user_frozen_short_circuits(
        self, mock_stream_store_cls, mock_log_store_cls, mock_resolve_image_urls
    ):
        """``user_frozen`` 命中时 core 不进 stream，直接写 Mongo + mark_done + 返回。"""
        with (
            patch(
                "atticus.api.chat.open_chat.check_user_frozen",
                new=AsyncMock(return_value=(True, "账号被冻结")),
            ),
            patch(
                "atticus.api.chat.open_chat.check_agent_disabled",
                new=AsyncMock(return_value=(False, "agent-id", "")),
            ),
            patch(
                "atticus.api.chat.open_chat.get_chat_agent_for_request",
                new=AsyncMock(),
            ) as mock_get_agent,
        ):
            result = await _run_open_chat_core(
                trace_id="t2",
                query="q",
                agent_name="default",
                user_id="u@example.com",
                session_id="s2",
                image_urls=None,
                model_name=None,
            )

            assert result.blocked_reason == "user_frozen"
            assert result.final_content == "账号被冻结"
            mock_get_agent.assert_not_called()
            mock_log_store_cls.instance.update_answer.assert_awaited_once_with(
                trace_id="t2", answer="账号被冻结"
            )
            mock_stream_store_cls.instance.mark_done.assert_awaited_once_with("t2")
            # blocked 路径下会 push 一条 message 事件
            push_calls = mock_stream_store_cls.instance.push_event.await_args_list
            assert any(call.args[0] == "t2" for call in push_calls)

    @pytest.mark.asyncio
    async def test_agent_disabled_short_circuits(
        self, mock_stream_store_cls, mock_log_store_cls, mock_resolve_image_urls
    ):
        """``agent_disabled`` 命中时 core 不进 stream，直接落库返回。"""
        with (
            patch(
                "atticus.api.chat.open_chat.check_user_frozen",
                new=AsyncMock(return_value=(False, "")),
            ),
            patch(
                "atticus.api.chat.open_chat.check_agent_disabled",
                new=AsyncMock(return_value=(True, "agent-id", "能力被禁用")),
            ),
            patch(
                "atticus.api.chat.open_chat.get_chat_agent_for_request",
                new=AsyncMock(),
            ) as mock_get_agent,
        ):
            result = await _run_open_chat_core(
                trace_id="t3",
                query="q",
                agent_name="some-agent",
                user_id="u@example.com",
                session_id="s3",
                image_urls=None,
                model_name=None,
            )

            assert result.blocked_reason == "agent_disabled"
            assert result.final_content == "能力被禁用"
            mock_get_agent.assert_not_called()
            mock_log_store_cls.instance.update_answer.assert_awaited_once_with(
                trace_id="t3", answer="能力被禁用"
            )

    @pytest.mark.asyncio
    async def test_agent_stream_exception_returns_internal_error(
        self, mock_stream_store_cls, mock_log_store_cls, mock_resolve_image_urls
    ):
        """agent.stream 抛 ``Exception`` 时被 core 内部捕获、转 ``internal_error``。"""
        with (
            patch(
                "atticus.api.chat.open_chat.check_user_frozen",
                new=AsyncMock(return_value=(False, "")),
            ),
            patch(
                "atticus.api.chat.open_chat.check_agent_disabled",
                new=AsyncMock(return_value=(False, "agent-id", "")),
            ),
            patch(
                "atticus.api.chat.open_chat.get_chat_agent_for_request",
                new=AsyncMock(),
            ) as mock_get_agent,
        ):

            async def _explode():
                raise RuntimeError("boom")
                yield  # pragma: no cover

            agent = MagicMock()
            agent.stream = MagicMock(return_value=_explode())
            mock_get_agent.return_value = (agent, "default")

            result = await _run_open_chat_core(
                trace_id="t4",
                query="q",
                agent_name="default",
                user_id="u@example.com",
                session_id="s4",
                image_urls=None,
                model_name=None,
            )

            assert result.blocked_reason == "internal_error"
            assert "出现错误" in result.final_content
            # 错误兜底文案应写 Mongo
            mock_log_store_cls.instance.update_answer.assert_awaited_with(
                trace_id="t4", answer=result.final_content
            )
            # Redis 也要 mark_done
            mock_stream_store_cls.instance.mark_done.assert_awaited_with("t4")

    @pytest.mark.asyncio
    async def test_no_message_event_falls_back_to_accumulated(
        self, mock_stream_store_cls, mock_log_store_cls, mock_resolve_image_urls
    ):
        """没有 message 事件时，``final_content`` fallback 到 content_delta 累积值。"""
        with (
            patch(
                "atticus.api.chat.open_chat.check_user_frozen",
                new=AsyncMock(return_value=(False, "")),
            ),
            patch(
                "atticus.api.chat.open_chat.check_agent_disabled",
                new=AsyncMock(return_value=(False, "agent-id", "")),
            ),
            patch(
                "atticus.api.chat.open_chat.get_chat_agent_for_request",
                new=AsyncMock(),
            ) as mock_get_agent,
        ):
            agent = MagicMock()
            agent.stream = MagicMock(
                return_value=_make_async_stream(
                    [
                        {"type": "content_delta", "content": "abc"},
                        {"type": "content_delta", "content": "def"},
                    ]
                )
            )
            mock_get_agent.return_value = (agent, "default")

            result = await _run_open_chat_core(
                trace_id="t5",
                query="q",
                agent_name="default",
                user_id="u@example.com",
                session_id="s5",
                image_urls=None,
                model_name=None,
            )

            assert result.blocked_reason is None
            assert result.final_content == "abcdef"
