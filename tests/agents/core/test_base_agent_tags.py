"""Tests for ``BaseAgent._build_config`` Langfuse tag construction.

Verifies that:
- ``self.name`` and ``stream`` are NOT included (duplicated by trace name)
- ``context["source"]`` is automatically injected
- ``langfuse_extra_tags`` / deduplication still work
- ``agentName`` (business-configured name) is present
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from atticus.agents.core.base_agent import BaseAgent
from atticus.infra.request_context import build_request_context


class _StubAgent(BaseAgent):
    """Minimal concrete subclass for testing ``_build_config``."""

    name = "stub"

    async def _get_graph(self, **kwargs):
        raise NotImplementedError


def _build_tags(
    context: dict | None = None, *, for_stream: bool = False, agent_name: str | None = None
) -> list[str]:
    """Helper: build config via stub agent and extract the tags list."""
    agent = _StubAgent()
    req_ctx = build_request_context(context=context)
    with patch("atticus.agents.core.base_agent.get_langfuse_config") as mock_lf:
        mock_lf.return_value = {}
        agent._build_config(req_ctx, for_stream=for_stream, agent_name=agent_name)
        return mock_lf.call_args.kwargs["tags"]


class TestSelfNameExcluded:
    """``self.name`` should NOT appear in tags — it duplicates trace name."""

    def test_self_name_not_in_tags(self):
        tags = _build_tags({})
        assert "stub" not in tags

    def test_empty_tags_when_no_context(self):
        tags = _build_tags({})
        assert tags == []

    def test_self_name_not_in_tags_with_source(self):
        tags = _build_tags({"source": "chat_send"})
        assert "stub" not in tags


class TestSourceAutoTag:
    def test_source_added_to_tags(self):
        tags = _build_tags({"source": "alert_discuss"})
        assert "alert_discuss" in tags

    @pytest.mark.parametrize(
        "source",
        [
            "chat_send",
            "alert_analysis",
            "alert_reanalyze",
            "alert_discuss",
            "inspection",
            "inspection_discuss",
            "sop_harness",
            "inspection_harness",
            "quality_risk",
            "quality_risk_discuss",
            "trace_recovery",
            "agent_run",
        ],
    )
    def test_all_known_sources_propagated(self, source: str):
        tags = _build_tags({"source": source})
        assert source in tags

    def test_no_source_when_absent(self):
        tags = _build_tags({})
        assert tags == []

    def test_no_source_when_empty_string(self):
        tags = _build_tags({"source": ""})
        assert tags == []

    def test_no_source_when_non_string(self):
        tags = _build_tags({"source": 123})
        assert tags == []


class TestExtraTagsInteraction:
    def test_extra_tags_still_appended(self):
        tags = _build_tags({"langfuse_extra_tags": ["custom"]})
        assert "custom" in tags

    def test_source_and_extra_tags_combined(self):
        tags = _build_tags({"source": "inspection", "langfuse_extra_tags": ["custom"]})
        assert "inspection" in tags
        assert "custom" in tags

    def test_extra_tag_not_duplicated_with_source(self):
        tags = _build_tags({"source": "inspection", "langfuse_extra_tags": ["inspection"]})
        assert tags.count("inspection") == 1

    def test_stream_flag_not_in_tags(self):
        tags = _build_tags({"source": "chat_send"}, for_stream=True)
        assert "stream" not in tags
        assert "chat_send" in tags

    def test_agent_name_with_source(self):
        tags = _build_tags({"source": "alert_discuss"}, agent_name="my-agent")
        assert "my-agent" in tags
        assert "alert_discuss" in tags

    def test_only_agent_name_no_source(self):
        tags = _build_tags({}, agent_name="my-agent")
        assert tags == ["my-agent"]
