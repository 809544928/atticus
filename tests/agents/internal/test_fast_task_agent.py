"""Tests for FastTaskAgent (single-LLM-call internal agent)."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.messages import AIMessage

from atticus.agents.internal.fast_task_agent import (
    FastTaskAgent,
    _build_fast_task_graph,
    extract_last_message_text,
)


class TestExtractLastMessageText:
    """Tests for extract_last_message_text helper (state -> text)."""

    def test_extracts_string_content_from_state(self):
        msg = MagicMock(content="hello")
        assert extract_last_message_text({"messages": [msg]}) == "hello"

    def test_extracts_dict_content_from_state(self):
        assert extract_last_message_text({"messages": [{"content": "world"}]}) == "world"

    def test_extracts_list_content_mixed(self):
        msg = MagicMock(content=["a", {"text": "b"}, "c"])
        assert extract_last_message_text({"messages": [msg]}) == "abc"

    def test_takes_last_message_when_multiple(self):
        first = MagicMock(content="first")
        last = MagicMock(content="last")
        assert extract_last_message_text({"messages": [first, last]}) == "last"

    def test_returns_empty_string_when_no_messages(self):
        assert extract_last_message_text({"messages": []}) == ""
        assert extract_last_message_text({}) == ""
        assert extract_last_message_text(None) == ""

    def test_returns_empty_string_when_content_missing(self):
        assert extract_last_message_text({"messages": [{}]}) == ""


class TestBuildFastTaskGraph:
    """Tests that the compiled graph wires LLM correctly."""

    @pytest.mark.asyncio
    async def test_graph_invokes_llm_with_system_prompt(self):
        mock_llm = MagicMock()
        mock_llm.ainvoke = AsyncMock(return_value=AIMessage(content="response text"))

        graph = _build_fast_task_graph(mock_llm, "SYS PROMPT")
        result = await graph.ainvoke({"messages": [{"role": "user", "content": "hi"}]})

        mock_llm.ainvoke.assert_awaited_once()
        sent_messages = mock_llm.ainvoke.call_args.args[0]
        assert sent_messages[0] == {"role": "system", "content": "SYS PROMPT"}
        # The user message may have been normalized into a HumanMessage by add_messages
        assert getattr(sent_messages[1], "content", None) == "hi" or sent_messages[1].get("content") == "hi"
        assert result["messages"][-1].content == "response text"

    @pytest.mark.asyncio
    async def test_graph_omits_system_message_when_empty(self):
        mock_llm = MagicMock()
        mock_llm.ainvoke = AsyncMock(return_value=AIMessage(content="ok"))

        graph = _build_fast_task_graph(mock_llm, "")
        await graph.ainvoke({"messages": [{"role": "user", "content": "q"}]})

        sent_messages = mock_llm.ainvoke.call_args.args[0]
        for m in sent_messages:
            if isinstance(m, dict):
                assert m.get("role") != "system"
            else:
                assert getattr(m, "type", None) != "system"


class TestFastTaskAgentRun:
    """Tests for FastTaskAgent.run end-to-end (with patched super().run)."""

    @pytest.mark.asyncio
    async def test_returns_text_from_last_message(self):
        agent = FastTaskAgent()
        fake_msg = MagicMock(content="  summary text  ")

        with patch(
                "atticus.agents.core.base_agent.BaseAgent.run",
                new=AsyncMock(return_value={"messages": [fake_msg]}),
        ):
            text = await agent.run(query="report", system_prompt="SYS")

        assert text == "summary text"

    @pytest.mark.asyncio
    async def test_returns_empty_string_on_exception(self):
        agent = FastTaskAgent()

        with patch(
                "atticus.agents.core.base_agent.BaseAgent.run",
                new=AsyncMock(side_effect=RuntimeError("boom")),
        ):
            text = await agent.run(query="report", system_prompt="SYS")

        assert text == ""

    @pytest.mark.asyncio
    async def test_returns_empty_string_when_no_messages(self):
        agent = FastTaskAgent()

        with patch(
                "atticus.agents.core.base_agent.BaseAgent.run",
                new=AsyncMock(return_value={"messages": []}),
        ):
            text = await agent.run(query="report", system_prompt="SYS")

        assert text == ""

    @pytest.mark.asyncio
    async def test_forwards_langfuse_trace_id_and_session_id(self):
        agent = FastTaskAgent()
        fake_msg = MagicMock(content="ok")

        super_run = AsyncMock(return_value={"messages": [fake_msg]})
        with patch("atticus.agents.core.base_agent.BaseAgent.run", new=super_run):
            await agent.run(
                query="q",
                system_prompt="SYS",
                session_id="sess-1",
                trace_id="biz-trace",
                langfuse_trace_id="lf-trace-xyz",
                tags=["alpha", "beta"],
                metadata={"foo": "bar"},
            )

        kwargs = super_run.call_args.kwargs
        assert kwargs["langfuse_trace_id"] == "lf-trace-xyz"
        assert kwargs["session_id"] == "sess-1"
        assert kwargs["trace_id"] == "biz-trace"
        ctx = kwargs["context"]
        assert ctx["__fast_task_system_prompt"] == "SYS"
        assert ctx["langfuse_extra_tags"] == ["alpha", "beta"]
        assert ctx["foo"] == "bar"

    @pytest.mark.asyncio
    async def test_metadata_does_not_overwrite_reserved_keys(self):
        agent = FastTaskAgent()
        fake_msg = MagicMock(content="ok")
        super_run = AsyncMock(return_value={"messages": [fake_msg]})

        with patch("atticus.agents.core.base_agent.BaseAgent.run", new=super_run):
            await agent.run(
                query="q",
                system_prompt="SYS",
                metadata={
                    "__fast_task_system_prompt": "EVIL",
                    "langfuse_extra_tags": ["evil"],
                },
                tags=["good"],
            )

        ctx = super_run.call_args.kwargs["context"]
        assert ctx["__fast_task_system_prompt"] == "SYS"
        assert ctx["langfuse_extra_tags"] == ["good"]
