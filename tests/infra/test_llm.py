"""Tests for LLM factory module."""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.messages import AIMessage

import atticus.infra.llm as llm_module
from atticus.infra.llm import (
    _create_llm_from_config,
    _get_fast_fallback_chain_config,
    _LazyFallbackChatModel,
    _LLMContentNormalizer,
    _parse_llm_config,
    create_llm,
    create_llm_for_agent,
    create_subagent_llm,
)


class TestParseLLMConfig:
    """Tests for _parse_llm_config function."""

    def test_parse_valid_config(self):
        """Test parsing valid config JSON."""
        config_str = json.dumps(
            {
                "apiUrl": "https://api.example.com",
                "apiKey": "test-key",
                "model": "gpt-4o",
            }
        )
        result = _parse_llm_config(config_str)

        assert result is not None
        assert result["apiUrl"] == "https://api.example.com"
        assert result["apiKey"] == "test-key"
        assert result["model"] == "gpt-4o"

    def test_parse_config_with_version(self):
        """Test parsing config with version."""
        config_str = json.dumps(
            {
                "apiUrl": "https://api.example.com",
                "apiKey": "test-key",
                "model": "gpt-4o",
                "version": "2024-01-01",
            }
        )
        result = _parse_llm_config(config_str)

        assert result is not None
        assert result["version"] == "2024-01-01"

    def test_parse_none_config(self):
        """Test parsing None config."""
        result = _parse_llm_config(None)
        assert result is None

    def test_parse_empty_config(self):
        """Test parsing empty config string."""
        result = _parse_llm_config("")
        assert result is None

    def test_parse_invalid_json(self):
        """Test parsing invalid JSON."""
        result = _parse_llm_config("not valid json")
        assert result is None

    def test_parse_missing_api_url(self):
        """Test parsing config missing apiUrl."""
        config_str = json.dumps(
            {
                "apiKey": "test-key",
                "model": "gpt-4o",
            }
        )
        result = _parse_llm_config(config_str)
        assert result is None

    def test_parse_missing_api_key(self):
        """Test parsing config missing apiKey."""
        config_str = json.dumps(
            {
                "apiUrl": "https://api.example.com",
                "model": "gpt-4o",
            }
        )
        result = _parse_llm_config(config_str)
        assert result is None

    def test_parse_missing_model(self):
        """Test parsing config missing model."""
        config_str = json.dumps(
            {
                "apiUrl": "https://api.example.com",
                "apiKey": "test-key",
            }
        )
        result = _parse_llm_config(config_str)
        assert result is None


class TestCreateLLMFromConfig:
    """Tests for _create_llm_from_config function."""

    def test_creates_azure_openai_llm(self):
        """Test creating Azure OpenAI LLM from config."""
        config = {
            "apiUrl": "https://api.example.com",
            "apiKey": "test-key",
            "model": "gpt-4o",
        }

        with patch("atticus.infra.llm._create_azure_llm") as mock_azure:
            mock_llm = MagicMock()
            mock_azure.return_value = mock_llm

            result = _create_llm_from_config(config)

            assert isinstance(result, _LLMContentNormalizer)
            assert result.inner is mock_llm
            mock_azure.assert_called_once_with(config)

    def test_creates_llm_with_custom_version(self):
        """Test creating LLM with custom version."""
        config = {
            "apiUrl": "https://api.example.com",
            "apiKey": "test-key",
            "model": "gpt-4o",
            "version": "2024-01-01",
        }

        with patch("atticus.infra.llm._create_azure_llm") as mock_azure:
            mock_llm = MagicMock()
            mock_azure.return_value = mock_llm
            _create_llm_from_config(config)
            mock_azure.assert_called_once_with(config)

    def test_creates_anthropic_llm(self):
        """Test creating Anthropic LLM from config."""
        config = {
            "provider": "anthropic",
            "model": "claude-3-5-sonnet-20241022",
            "apiKey": "sk-ant-test",
            "apiUrl": "https://test-all-in-one-ai.yangqianguan.com/bedrock",
        }

        with patch("atticus.infra.llm._create_anthropic_llm") as mock_create:
            mock_inner = MagicMock()
            mock_create.return_value = mock_inner
            result = _create_llm_from_config(config)
            assert isinstance(result, _LLMContentNormalizer)
            assert result.inner is mock_inner
            mock_create.assert_called_once_with(config)

    def test_creates_openai_compatible_llm(self):
        """Test creating an OpenAI-compatible LLM from config."""
        config = {
            "provider": "openai",
            "apiUrl": "https://all-in-one-ai.fintopia.tech/qwen/v1",
            "apiKey": "test-key",
            "model": "deepseek-v4-pro",
        }

        with patch("langchain_openai.ChatOpenAI") as mock_openai:
            mock_inner = MagicMock()
            mock_openai.return_value = mock_inner

            result = _create_llm_from_config(config)

            assert isinstance(result, _LLMContentNormalizer)
            assert result.inner is mock_inner
            mock_openai.assert_called_once_with(
                model="deepseek-v4-pro",
                api_key="test-key",
                base_url="https://all-in-one-ai.fintopia.tech/qwen/v1",
                max_retries=3,
                streaming=False,
                disable_streaming=True,
            )


class TestGetFastFallbackChainConfig:
    """Tests for _get_fast_fallback_chain_config priority logic."""

    def test_returns_fast_chain_when_configured(self):
        fast_chain = {"enabled": True, "models": ["fast-a", "fast-b"]}
        mock_settings = MagicMock()
        mock_settings.llm_fast_fallback_chain = json.dumps(fast_chain)
        mock_settings.llm_fallback_chain = json.dumps(
            {"enabled": True, "models": ["general-a", "general-b"]}
        )
        with patch("atticus.infra.llm.dynamic_settings", mock_settings):
            result = _get_fast_fallback_chain_config()
        assert result == fast_chain

    def test_falls_back_to_general_chain(self):
        general_chain = {"enabled": True, "models": ["general-a", "general-b"]}
        mock_settings = MagicMock()
        mock_settings.llm_fast_fallback_chain = None
        mock_settings.llm_fallback_chain = json.dumps(general_chain)
        with patch("atticus.infra.llm.dynamic_settings", mock_settings):
            result = _get_fast_fallback_chain_config()
        assert result == general_chain

    def test_returns_none_when_neither_configured(self):
        mock_settings = MagicMock()
        mock_settings.llm_fast_fallback_chain = None
        mock_settings.llm_fallback_chain = None
        with patch("atticus.infra.llm.dynamic_settings", mock_settings):
            result = _get_fast_fallback_chain_config()
        assert result is None

    def test_ignores_disabled_fast_chain(self):
        """Disabled fast chain → fall back to general chain."""
        general_chain = {"enabled": True, "models": ["general-a", "general-b"]}
        mock_settings = MagicMock()
        mock_settings.llm_fast_fallback_chain = json.dumps(
            {"enabled": False, "models": ["fast-a", "fast-b"]}
        )
        mock_settings.llm_fallback_chain = json.dumps(general_chain)
        with patch("atticus.infra.llm.dynamic_settings", mock_settings):
            result = _get_fast_fallback_chain_config()
        assert result == general_chain


class TestLazyFallbackChain:
    """Fallback tiers are not built at wrap time."""

    def test_wrap_does_not_call_build_fallback_by_name(self):
        mock_settings = MagicMock()
        mock_settings.llm_config = json.dumps(
            {
                "apiUrl": "https://api.example.com",
                "apiKey": "test-key",
                "model": "gpt-4o",
            }
        )
        mock_settings.llm_fallback_chain = json.dumps(
            {
                "enabled": True,
                "models": ["gpt-4o", "backup-model"],
            }
        )
        mock_settings.llm_model_config = json.dumps(
            {
                "backup-model": {
                    "apiUrl": "https://api.example.com",
                    "apiKey": "k",
                    "model": "gpt-4o-mini",
                },
            }
        )

        with patch("atticus.infra.llm.dynamic_settings", mock_settings):
            with patch("langchain_openai.AzureChatOpenAI") as mock_azure:
                mock_azure.return_value = MagicMock()
                with patch("atticus.infra.llm._build_fallback_model_by_name") as mock_fb:
                    out = create_llm()
                    mock_fb.assert_not_called()
                    assert isinstance(out, _LazyFallbackChatModel)


class RateLimitError(Exception):
    """Same class name as SDK rate-limit errors (see _is_rate_limit_error)."""


@pytest.fixture(autouse=True)
def clear_model_cooldown():
    llm_module._model_cooldown.clear()
    yield
    llm_module._model_cooldown.clear()


class TestLazyFallbackBehavior:
    """invoke / bind_tools / ainvoke switch to backup on rate-limit."""

    def test_invoke_builds_backup_only_after_primary_429(self):
        primary = MagicMock()
        primary.invoke.side_effect = RateLimitError("429")
        backup = MagicMock()
        ok_msg = AIMessage(content="from-backup")
        backup.invoke.return_value = ok_msg

        with patch.object(
            llm_module, "_build_fallback_model_by_name", return_value=backup
        ) as mock_build:
            model = _LazyFallbackChatModel(primary, "primary-a", ["backup-b"])
            out = model.invoke([{"role": "user", "content": "hi"}])

        mock_build.assert_called_once_with("backup-b")
        backup.invoke.assert_called_once()
        assert out is ok_msg

    def test_invoke_primary_ok_skips_backup_build(self):
        primary = MagicMock()
        ok_msg = AIMessage(content="p")
        primary.invoke.return_value = ok_msg

        with patch.object(llm_module, "_build_fallback_model_by_name") as mock_build:
            model = _LazyFallbackChatModel(primary, "primary-a", ["backup-b"])
            out = model.invoke([])

        mock_build.assert_not_called()
        assert out is ok_msg

    def test_bind_tools_falls_back_with_same_tools(self):
        tool = MagicMock()

        primary = MagicMock()
        primary_bound = MagicMock()
        primary_bound.invoke.side_effect = RateLimitError("429")
        primary.bind_tools.return_value = primary_bound

        backup = MagicMock()
        backup_bound = MagicMock()
        backup_bound.invoke.return_value = AIMessage(content="tool-backup")
        backup.bind_tools.return_value = backup_bound

        with patch.object(llm_module, "_build_fallback_model_by_name", return_value=backup):
            model = _LazyFallbackChatModel(primary, "p", ["fb"])
            bound = model.bind_tools([tool], parallel_tool_calls=False)
            out = bound.invoke([])

        primary.bind_tools.assert_called_once_with([tool], parallel_tool_calls=False)
        backup.bind_tools.assert_called_once_with([tool], parallel_tool_calls=False)
        assert out.content == "tool-backup"

    @pytest.mark.asyncio
    async def test_ainvoke_falls_back(self):
        primary = MagicMock()
        primary.ainvoke = AsyncMock(side_effect=RateLimitError("429"))
        backup = MagicMock()
        backup.ainvoke = AsyncMock(return_value=AIMessage(content="async-ok"))

        with patch.object(llm_module, "_build_fallback_model_by_name", return_value=backup):
            model = _LazyFallbackChatModel(primary, "p", ["fb"])
            out = await model.ainvoke([])

        backup.ainvoke.assert_called_once()
        assert out.content == "async-ok"

    @pytest.mark.asyncio
    async def test_ainvoke_skips_cooled_primary(self):
        # Option A: a known-limited (cooled-down) primary is skipped up-front so
        # we don't burn a guaranteed-429 round-trip; fallback is used directly.
        primary = MagicMock()
        primary.ainvoke = AsyncMock(return_value=AIMessage(content="primary"))
        backup = MagicMock()
        backup.ainvoke = AsyncMock(return_value=AIMessage(content="async-backup"))

        llm_module._set_cooldown("p")
        try:
            with patch.object(llm_module, "_build_fallback_model_by_name", return_value=backup):
                model = _LazyFallbackChatModel(primary, "p", ["fb"])
                out = await model.ainvoke([])
        finally:
            llm_module._model_cooldown.pop("p", None)

        primary.ainvoke.assert_not_called()
        backup.ainvoke.assert_called_once()
        assert out.content == "async-backup"

    @pytest.mark.asyncio
    async def test_with_structured_output_falls_back(self):
        primary = MagicMock()
        primary_runnable = MagicMock()
        primary_runnable.ainvoke = AsyncMock(side_effect=RateLimitError("429"))
        primary.with_structured_output.return_value = primary_runnable

        backup = MagicMock()
        backup_runnable = MagicMock()
        backup_runnable.ainvoke = AsyncMock(return_value="structured-backup")
        backup.with_structured_output.return_value = backup_runnable

        schema = MagicMock()
        with patch.object(llm_module, "_build_fallback_model_by_name", return_value=backup):
            model = _LazyFallbackChatModel(primary, "p", ["fb"])
            runnable = model.with_structured_output(schema)
            out = await runnable.ainvoke([{"role": "user", "content": "hi"}])

        primary.with_structured_output.assert_called_once_with(schema)
        backup.with_structured_output.assert_called_once_with(schema)
        assert out == "structured-backup"


class TestCreateLLM:
    """Tests for create_llm function."""

    def test_creates_llm_from_config(self):
        """Test creating LLM from dynamic_settings config."""
        mock_settings = MagicMock()
        mock_settings.llm_config = json.dumps(
            {
                "apiUrl": "https://api.example.com",
                "apiKey": "test-key",
                "model": "gpt-4o",
            }
        )
        mock_settings.llm_fallback_chain = None

        with patch("atticus.infra.llm.dynamic_settings", mock_settings):
            with patch("langchain_openai.AzureChatOpenAI") as mock_azure:
                mock_inner = MagicMock()
                mock_azure.return_value = mock_inner

                result = create_llm()

                assert isinstance(result, _LLMContentNormalizer)
                assert result.inner is mock_inner


class TestCreateLLMForAgent:
    """Tests for agent model routing."""

    def test_uses_agent_model_routing_before_legacy_configs(self):
        """Agent model routing should resolve model names from llm_model_config."""
        mock_settings = MagicMock()
        mock_settings.agent_model_routing = json.dumps(
            {
                "coordinator": "deepseek-v4-pro",
                "default": "gpt-5.4",
            }
        )
        mock_settings.llm_model_config = json.dumps(
            {
                "deepseek-v4-pro": {
                    "provider": "openai",
                    "apiUrl": "https://all-in-one-ai.fintopia.tech/qwen/v1",
                    "apiKey": "deepseek-key",
                    "model": "deepseek-v4-pro",
                },
                "gpt-5.4": {
                    "apiUrl": "https://azure.example.com",
                    "apiKey": "azure-key",
                    "model": "gpt-5.4",
                },
            }
        )
        mock_settings.agent_llm_config = json.dumps(
            {
                "coordinator": {
                    "apiUrl": "https://legacy.example.com",
                    "apiKey": "legacy-key",
                    "model": "legacy-model",
                }
            }
        )
        mock_settings.llm_fallback_chain = None

        with patch("atticus.infra.llm.dynamic_settings", mock_settings):
            with patch("langchain_openai.ChatOpenAI") as mock_openai:
                mock_inner = MagicMock()
                mock_openai.return_value = mock_inner

                result = create_llm_for_agent("coordinator")

                assert isinstance(result, _LLMContentNormalizer)
                assert result.inner is mock_inner
                mock_openai.assert_called_once_with(
                    model="deepseek-v4-pro",
                    api_key="deepseek-key",
                    base_url="https://all-in-one-ai.fintopia.tech/qwen/v1",
                    max_retries=3,
                    streaming=False,
                    disable_streaming=True,
                )

    def test_agent_model_routing_default_is_used_when_agent_missing(self):
        """Agent model routing default should apply when agent is not explicitly listed."""
        mock_settings = MagicMock()
        mock_settings.agent_model_routing = json.dumps({"default": "deepseek-v4-pro"})
        mock_settings.llm_model_config = json.dumps(
            {
                "deepseek-v4-pro": {
                    "provider": "openai",
                    "apiUrl": "https://all-in-one-ai.fintopia.tech/qwen/v1",
                    "apiKey": "deepseek-key",
                    "model": "deepseek-v4-pro",
                }
            }
        )
        mock_settings.agent_llm_config = None
        mock_settings.llm_fallback_chain = None

        with patch("atticus.infra.llm.dynamic_settings", mock_settings):
            with patch("langchain_openai.ChatOpenAI") as mock_openai:
                mock_inner = MagicMock()
                mock_openai.return_value = mock_inner

                result = create_llm_for_agent("unknown-agent")

                assert isinstance(result, _LLMContentNormalizer)
                assert result.inner is mock_inner
                mock_openai.assert_called_once()

    def test_raises_when_config_missing(self):
        """Test raises ValueError when config is missing."""
        mock_settings = MagicMock()
        mock_settings.llm_config = None

        with patch("atticus.infra.llm.dynamic_settings", mock_settings):
            with pytest.raises(ValueError, match="llm_config not configured"):
                create_llm()

    def test_raises_when_config_invalid(self):
        """Test raises ValueError when config is invalid."""
        mock_settings = MagicMock()
        mock_settings.llm_config = "invalid json"

        with patch("atticus.infra.llm.dynamic_settings", mock_settings):
            with pytest.raises(ValueError, match="llm_config not configured"):
                create_llm()


class TestCreateSubagentLLM:
    """Tests for create_subagent_llm function."""

    def test_returns_none_when_fast_false(self):
        """Test returns None when fast=False."""
        result = create_subagent_llm(fast=False)
        assert result is None

    def test_creates_fast_llm(self):
        """Test creates LLM when fast=True and llm_fast_model exists."""
        mock_settings = MagicMock()
        mock_settings.llm_fast_model = "gpt-4o-mini"
        mock_settings.llm_model_config = json.dumps(
            {
                "gpt-4o-mini": {
                    "apiUrl": "https://api.example.com",
                    "apiKey": "test-key",
                    "model": "gpt-4o-mini",
                }
            }
        )
        mock_settings.llm_fast_fallback_chain = None
        mock_settings.llm_fallback_chain = None

        with patch("atticus.infra.llm.dynamic_settings", mock_settings):
            with patch("langchain_openai.AzureChatOpenAI") as mock_azure:
                mock_inner = MagicMock()
                mock_azure.return_value = mock_inner

                result = create_subagent_llm(fast=True)

                assert isinstance(result, _LLMContentNormalizer)
                assert result.inner is mock_inner

    def test_fast_llm_uses_model_name_as_fallback_label(self):
        """Fast LLM fallback should skip duplicate chain entries for the primary model."""
        mock_settings = MagicMock()
        mock_settings.llm_fast_model = "haiku-fast"
        mock_settings.llm_model_config = json.dumps(
            {
                "haiku-fast": {
                    "apiUrl": "https://api.example.com",
                    "apiKey": "test-key",
                    "model": "haiku-fast",
                }
            }
        )
        mock_settings.llm_fast_fallback_chain = None
        mock_settings.llm_fallback_chain = None
        mock_llm = MagicMock()

        with patch("atticus.infra.llm.dynamic_settings", mock_settings):
            with patch("atticus.infra.llm._create_llm_from_config", return_value=mock_llm):
                with patch("atticus.infra.llm._wrap_with_fallback") as mock_wrap:
                    create_subagent_llm(fast=True)

        mock_wrap.assert_called_once_with(
            mock_llm,
            primary_label="haiku-fast",
            fallback_chain_config=None,
        )

    def test_fast_llm_uses_dedicated_fast_fallback_chain(self):
        """Fast LLM should use llm_fast_fallback_chain over llm_fallback_chain."""
        fast_chain = {"enabled": True, "models": ["haiku-fast", "gpt-4o-mini"]}
        general_chain = {"enabled": True, "models": ["gpt-5.4", "sonnet-4.6"]}
        mock_settings = MagicMock()
        mock_settings.llm_fast_model = "haiku-fast"
        mock_settings.llm_model_config = json.dumps(
            {
                "haiku-fast": {
                    "apiUrl": "https://api.example.com",
                    "apiKey": "test-key",
                    "model": "haiku-fast",
                }
            }
        )
        mock_settings.llm_fast_fallback_chain = json.dumps(fast_chain)
        mock_settings.llm_fallback_chain = json.dumps(general_chain)
        mock_llm = MagicMock()

        with patch("atticus.infra.llm.dynamic_settings", mock_settings):
            with patch("atticus.infra.llm._create_llm_from_config", return_value=mock_llm):
                with patch("atticus.infra.llm._wrap_with_fallback") as mock_wrap:
                    create_subagent_llm(fast=True)

        mock_wrap.assert_called_once_with(
            mock_llm,
            primary_label="haiku-fast",
            fallback_chain_config=fast_chain,
        )

    def test_fast_llm_falls_back_to_general_chain_when_no_fast_chain(self):
        """When llm_fast_fallback_chain is not set, fall back to llm_fallback_chain."""
        general_chain = {"enabled": True, "models": ["gpt-5.4", "sonnet-4.6"]}
        mock_settings = MagicMock()
        mock_settings.llm_fast_model = "haiku-fast"
        mock_settings.llm_model_config = json.dumps(
            {
                "haiku-fast": {
                    "apiUrl": "https://api.example.com",
                    "apiKey": "test-key",
                    "model": "haiku-fast",
                }
            }
        )
        mock_settings.llm_fast_fallback_chain = None
        mock_settings.llm_fallback_chain = json.dumps(general_chain)
        mock_llm = MagicMock()

        with patch("atticus.infra.llm.dynamic_settings", mock_settings):
            with patch("atticus.infra.llm._create_llm_from_config", return_value=mock_llm):
                with patch("atticus.infra.llm._wrap_with_fallback") as mock_wrap:
                    create_subagent_llm(fast=True)

        mock_wrap.assert_called_once_with(
            mock_llm,
            primary_label="haiku-fast",
            fallback_chain_config=general_chain,
        )

    def test_returns_none_when_fast_model_missing(self):
        """Test returns None when fast=True but llm_fast_model missing."""
        mock_settings = MagicMock()
        mock_settings.llm_fast_model = None

        with patch("atticus.infra.llm.dynamic_settings", mock_settings):
            result = create_subagent_llm(fast=True)
            assert result is None

    def test_returns_none_when_fast_model_not_in_model_config(self):
        """Test returns None when llm_fast_model is not in llm_model_config."""
        mock_settings = MagicMock()
        mock_settings.llm_fast_model = "missing-fast"
        mock_settings.llm_model_config = json.dumps({})

        with patch("atticus.infra.llm.dynamic_settings", mock_settings):
            result = create_subagent_llm(fast=True)
            assert result is None
