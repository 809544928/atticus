"""Tests for chat_model_routing resolution logic."""

import json
from unittest.mock import MagicMock, patch

import pytest

from atticus.api.chat.chat import _resolve_chat_model


class TestResolveChatModel:
    """Tests for _resolve_chat_model."""

    def test_returns_model_for_matching_source(self):
        routing = {"chat_send": "deepseek-v4-pro", "alert_discuss": "gpt-5.4"}
        mock_settings = MagicMock()
        mock_settings.chat_model_routing = json.dumps(routing)
        with patch("atticus.api.chat.chat.dynamic_settings", mock_settings):
            assert _resolve_chat_model("chat_send") == "deepseek-v4-pro"
            assert _resolve_chat_model("alert_discuss") == "gpt-5.4"

    def test_falls_back_to_default_key(self):
        routing = {"chat_send": "deepseek-v4-pro", "default": "sonnet-4.6"}
        mock_settings = MagicMock()
        mock_settings.chat_model_routing = json.dumps(routing)
        with patch("atticus.api.chat.chat.dynamic_settings", mock_settings):
            assert _resolve_chat_model("sop_harness") == "sonnet-4.6"

    def test_returns_none_when_no_match_and_no_default(self):
        routing = {"chat_send": "deepseek-v4-pro"}
        mock_settings = MagicMock()
        mock_settings.chat_model_routing = json.dumps(routing)
        with patch("atticus.api.chat.chat.dynamic_settings", mock_settings):
            assert _resolve_chat_model("sop_harness") is None

    def test_returns_none_when_not_configured(self):
        mock_settings = MagicMock()
        mock_settings.chat_model_routing = None
        with patch("atticus.api.chat.chat.dynamic_settings", mock_settings):
            assert _resolve_chat_model("chat_send") is None

    def test_returns_none_on_invalid_json(self):
        mock_settings = MagicMock()
        mock_settings.chat_model_routing = "not-json"
        with patch("atticus.api.chat.chat.dynamic_settings", mock_settings):
            assert _resolve_chat_model("chat_send") is None

    def test_returns_none_on_empty_string(self):
        mock_settings = MagicMock()
        mock_settings.chat_model_routing = ""
        with patch("atticus.api.chat.chat.dynamic_settings", mock_settings):
            assert _resolve_chat_model("chat_send") is None

    @pytest.mark.parametrize(
        "source",
        [
            "chat_send",
            "alert_discuss",
            "inspection_discuss",
            "quality_risk_discuss",
            "sop_harness",
            "inspection_harness",
        ],
    )
    def test_all_known_sources_can_be_routed(self, source):
        routing = {source: "target-model"}
        mock_settings = MagicMock()
        mock_settings.chat_model_routing = json.dumps(routing)
        with patch("atticus.api.chat.chat.dynamic_settings", mock_settings):
            assert _resolve_chat_model(source) == "target-model"

    def test_strips_whitespace_from_value(self):
        routing = {"chat_send": "  deepseek-v4-pro  "}
        mock_settings = MagicMock()
        mock_settings.chat_model_routing = json.dumps(routing)
        with patch("atticus.api.chat.chat.dynamic_settings", mock_settings):
            assert _resolve_chat_model("chat_send") == "deepseek-v4-pro"

    def test_ignores_empty_value(self):
        routing = {"chat_send": "  ", "default": "fallback-model"}
        mock_settings = MagicMock()
        mock_settings.chat_model_routing = json.dumps(routing)
        with patch("atticus.api.chat.chat.dynamic_settings", mock_settings):
            assert _resolve_chat_model("chat_send") == "fallback-model"
