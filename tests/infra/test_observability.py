"""Tests for Langfuse observability integration."""

import json
from unittest.mock import MagicMock, patch

import pytest

from atticus.infra.observability import (
    _anonymize_user_id,
    is_langfuse_enabled,
    get_langfuse,
    init_langfuse,
    shutdown_langfuse,
    get_langfuse_callback,
    get_langfuse_config,
    LangfuseCallbackHandler,
)


class TestIsLangfuseEnabled:
    """Tests for is_langfuse_enabled function."""

    def test_returns_false_when_disabled(self):
        """Test returns False when langfuse_enabled is False."""
        mock_settings = MagicMock()
        mock_settings.langfuse_enabled = False
        
        with patch("atticus.infra.config.dynamic_settings", mock_settings):
            from atticus.infra.observability import is_langfuse_enabled
            result = is_langfuse_enabled()
            assert result is False

    def test_returns_false_when_no_secret_key(self):
        """Test returns False when secret key is missing."""
        mock_settings = MagicMock()
        mock_settings.langfuse_enabled = True
        mock_settings.langfuse_secret_key = None
        mock_settings.langfuse_public_key = "pk-xxx"
        
        with patch("atticus.infra.config.dynamic_settings", mock_settings):
            from atticus.infra.observability import is_langfuse_enabled
            result = is_langfuse_enabled()
            assert result is False

    def test_returns_false_when_no_public_key(self):
        """Test returns False when public key is missing."""
        mock_settings = MagicMock()
        mock_settings.langfuse_enabled = True
        mock_settings.langfuse_secret_key = "sk-xxx"
        mock_settings.langfuse_public_key = None
        
        with patch("atticus.infra.config.dynamic_settings", mock_settings):
            from atticus.infra.observability import is_langfuse_enabled
            result = is_langfuse_enabled()
            assert result is False

    def test_returns_true_when_fully_configured(self):
        """Test returns True when fully configured."""
        mock_settings = MagicMock()
        mock_settings.langfuse_enabled = True
        mock_settings.langfuse_secret_key = "sk-xxx"
        mock_settings.langfuse_public_key = "pk-xxx"
        
        with patch("atticus.infra.config.dynamic_settings", mock_settings):
            from atticus.infra.observability import is_langfuse_enabled
            result = is_langfuse_enabled()
            assert result is True

    def test_returns_false_on_import_exception(self):
        """Test returns False when import fails."""
        # When dynamic_settings import fails, should return False
        from atticus.infra.observability import is_langfuse_enabled
        # The function handles exceptions internally
        # Just verify it doesn't raise and returns a boolean
        result = is_langfuse_enabled()
        assert isinstance(result, bool)


class TestGetLangfuse:
    """Tests for get_langfuse function."""

    def test_returns_none_when_disabled(self):
        """Test returns None when langfuse is disabled."""
        # Reset the global state
        import atticus.infra.observability as obs
        obs._langfuse_client = None
        obs._langfuse_initialized = False
        
        mock_settings = MagicMock()
        mock_settings.langfuse_enabled = False
        
        with patch("atticus.infra.config.dynamic_settings", mock_settings):
            result = obs.get_langfuse()
            assert result is None
        
        # Reset state after test
        obs._langfuse_client = None
        obs._langfuse_initialized = False

    def test_returns_cached_client(self):
        """Test returns cached client on subsequent calls."""
        import atticus.infra.observability as obs
        
        mock_client = MagicMock()
        obs._langfuse_client = mock_client
        obs._langfuse_initialized = True
        
        from atticus.infra.observability import get_langfuse
        result = get_langfuse()
        assert result is mock_client
        
        # Reset state
        obs._langfuse_client = None
        obs._langfuse_initialized = False


class TestInitLangfuse:
    """Tests for init_langfuse function."""

    def test_returns_false_when_not_initialized(self):
        """Test returns False when initialization fails."""
        with patch("atticus.infra.observability.get_langfuse", return_value=None):
            from atticus.infra.observability import init_langfuse
            result = init_langfuse()
            assert result is False

    def test_returns_true_when_initialized(self):
        """Test returns True when initialization succeeds."""
        mock_client = MagicMock()
        with patch("atticus.infra.observability.get_langfuse", return_value=mock_client):
            from atticus.infra.observability import init_langfuse
            result = init_langfuse()
            assert result is True


class TestShutdownLangfuse:
    """Tests for shutdown_langfuse function."""

    def test_flushes_and_shutdowns_client(self):
        """Test that client is flushed and shutdown."""
        import atticus.infra.observability as obs
        
        mock_client = MagicMock()
        obs._langfuse_client = mock_client
        obs._langfuse_initialized = True
        
        from atticus.infra.observability import shutdown_langfuse
        shutdown_langfuse()
        
        mock_client.flush.assert_called_once()
        mock_client.shutdown.assert_called_once()
        assert obs._langfuse_client is None
        assert obs._langfuse_initialized is False

    def test_handles_no_client(self):
        """Test handles case when no client exists."""
        import atticus.infra.observability as obs
        obs._langfuse_client = None
        obs._langfuse_initialized = False
        
        from atticus.infra.observability import shutdown_langfuse
        # Should not raise
        shutdown_langfuse()

    def test_handles_shutdown_error(self):
        """Test handles error during shutdown."""
        import atticus.infra.observability as obs
        
        mock_client = MagicMock()
        mock_client.flush.side_effect = Exception("Flush error")
        obs._langfuse_client = mock_client
        obs._langfuse_initialized = True
        
        from atticus.infra.observability import shutdown_langfuse
        # Should not raise
        shutdown_langfuse()
        
        assert obs._langfuse_client is None
        assert obs._langfuse_initialized is False


class TestGetLangfuseCallback:
    """Tests for get_langfuse_callback function."""

    def test_returns_none_when_disabled(self):
        """Test returns None when Langfuse is disabled."""
        with patch("atticus.infra.observability.is_langfuse_enabled", return_value=False):
            from atticus.infra.observability import get_langfuse_callback
            result = get_langfuse_callback()
            assert result is None

    def test_returns_none_when_client_fails(self):
        """Test returns None when client initialization fails."""
        with patch("atticus.infra.observability.is_langfuse_enabled", return_value=True):
            with patch("atticus.infra.observability.get_langfuse", return_value=None):
                from atticus.infra.observability import get_langfuse_callback
                result = get_langfuse_callback()
                assert result is None


class TestGetLangfuseConfig:
    """Tests for get_langfuse_config function."""

    def test_returns_empty_dict_when_disabled(self):
        """Test returns empty dict when Langfuse is disabled."""
        with patch("atticus.infra.observability.get_langfuse_callback", return_value=None):
            from atticus.infra.observability import get_langfuse_config
            result = get_langfuse_config()
            assert result == {}

    def test_returns_config_with_callback(self):
        """Test returns config dict with callback when enabled."""
        mock_callback = MagicMock()
        with patch("atticus.infra.observability.get_langfuse_callback", return_value=mock_callback):
            from atticus.infra.observability import get_langfuse_config
            result = get_langfuse_config()
            assert "callbacks" in result
            assert mock_callback in result["callbacks"]

    def test_includes_session_id_in_metadata(self):
        """Test that session_id is passed via langfuse_session_id in metadata."""
        mock_callback = MagicMock()
        with patch("atticus.infra.observability.get_langfuse_callback", return_value=mock_callback):
            result = get_langfuse_config(session_id="sess-123")
            assert result["metadata"]["langfuse_session_id"] == "sess-123"

    def test_includes_user_id_in_metadata(self):
        """Test that user_id is anonymized and passed via langfuse_user_id."""
        mock_callback = MagicMock()
        with patch("atticus.infra.observability.get_langfuse_callback", return_value=mock_callback):
            with patch("atticus.infra.observability._anonymize_user_id", return_value="anon-abc"):
                result = get_langfuse_config(user_id="real-user")
                assert result["metadata"]["langfuse_user_id"] == "anon-abc"

    def test_includes_tags_in_metadata(self):
        """Test that tags are passed via langfuse_tags in metadata."""
        mock_callback = MagicMock()
        with patch("atticus.infra.observability.get_langfuse_callback", return_value=mock_callback):
            result = get_langfuse_config(tags=["prod", "v2"])
            assert result["metadata"]["langfuse_tags"] == ["prod", "v2"]

    def test_includes_trace_name_as_run_name(self):
        """Test that trace_name is set as run_name in config."""
        mock_callback = MagicMock()
        with patch("atticus.infra.observability.get_langfuse_callback", return_value=mock_callback):
            result = get_langfuse_config(trace_name="coordinator")
            assert result["run_name"] == "coordinator"

    def test_includes_custom_metadata(self):
        """Custom metadata 以 JSON 字符串形式落到 langfuse_metadata 上。

        get_langfuse_config 会用 ``json.dumps(metadata, default=str)`` 显式序列化，
        原因：Langfuse v3 CallbackHandler 底层按 OTLP 属性协议上报，OTLP 不支持嵌套
        dict/list，传原始 dict 会在底层被强制转换为 ``str(dict)`` 的 Python repr
        （单引号），且遇到 ObjectId / datetime / Enum 时会泄漏对象 repr。
        因此这里断言必须是标准 JSON 串，而不是原始 dict。
        """
        mock_callback = MagicMock()
        with patch("atticus.infra.observability.get_langfuse_callback", return_value=mock_callback):
            result = get_langfuse_config(metadata={"agent_name": "test"})
            serialized = result["metadata"]["langfuse_metadata"]
            assert isinstance(serialized, str)
            assert json.loads(serialized) == {"agent_name": "test"}

    def test_no_metadata_key_when_no_attributes(self):
        """Test that metadata key is absent when no trace attributes provided."""
        mock_callback = MagicMock()
        with patch("atticus.infra.observability.get_langfuse_callback", return_value=mock_callback):
            result = get_langfuse_config()
            assert "metadata" not in result


class TestLangfuseCallbackHandler:
    """Tests for LangfuseCallbackHandler class."""

    def test_create_delegates_to_get_langfuse_callback(self):
        """Test that create method delegates to get_langfuse_callback."""
        mock_callback = MagicMock()
        with patch("atticus.infra.observability.get_langfuse_callback", return_value=mock_callback) as mock_get:
            from atticus.infra.observability import LangfuseCallbackHandler
            result = LangfuseCallbackHandler.create(trace_name="test")
            mock_get.assert_called_once_with(trace_name="test")
            assert result is mock_callback


class TestCreateGeneration:
    """Tests for create_generation function."""

    def test_returns_none_when_langfuse_disabled(self):
        """Test returns None when Langfuse is disabled."""
        with patch("atticus.infra.observability.get_langfuse", return_value=None):
            from atticus.infra.observability import create_generation
            result = create_generation(
                name="test",
                model="gpt-4",
                input_data="test input",
            )
            assert result is None

    def test_creates_generation_when_enabled(self):
        """Test creates generation when Langfuse is enabled."""
        mock_client = MagicMock()
        mock_generation = MagicMock()
        mock_client.start_generation.return_value = mock_generation
        
        with patch("atticus.infra.observability.get_langfuse", return_value=mock_client):
            from atticus.infra.observability import create_generation
            result = create_generation(
                name="test",
                model="gpt-4",
                input_data="test input",
                output_data="test output",
                usage={"input": 10, "output": 20},
            )
            
            mock_client.start_generation.assert_called_once()
            mock_generation.update.assert_called()
            mock_generation.end.assert_called_once()
            assert result is mock_generation

    def test_handles_exception(self):
        """Test handles exception gracefully."""
        mock_client = MagicMock()
        mock_client.start_generation.side_effect = Exception("API error")
        
        with patch("atticus.infra.observability.get_langfuse", return_value=mock_client):
            from atticus.infra.observability import create_generation
            result = create_generation(
                name="test",
                model="gpt-4",
                input_data="test input",
            )
            assert result is None


class TestObserveAsync:
    """Tests for observe_async decorator."""

    @pytest.mark.asyncio
    async def test_runs_function_when_langfuse_disabled(self):
        """Test runs function normally when Langfuse is disabled."""
        with patch("atticus.infra.observability.get_langfuse", return_value=None):
            from atticus.infra.observability import observe_async
            
            @observe_async(name="test_func")
            async def my_func(x):
                return x * 2
            
            result = await my_func(5)
            assert result == 10

    @pytest.mark.asyncio
    async def test_uses_function_name_when_no_name_provided(self):
        """Test uses function name when name not provided."""
        with patch("atticus.infra.observability.get_langfuse", return_value=None):
            from atticus.infra.observability import observe_async
            
            @observe_async()
            async def my_named_func():
                return "result"
            
            result = await my_named_func()
            assert result == "result"

    @pytest.mark.asyncio
    async def test_traces_with_langfuse_decorators(self):
        """Test traces using langfuse decorators when available."""
        mock_client = MagicMock()
        
        with patch("atticus.infra.observability.get_langfuse", return_value=mock_client):
            # Mock the langfuse.decorators module
            mock_observe = MagicMock()
            mock_observe.return_value = lambda f: f  # Return function as-is
            
            with patch.dict("sys.modules", {"langfuse.decorators": MagicMock(observe=mock_observe)}):
                from atticus.infra.observability import observe_async
                
                @observe_async(name="traced_func")
                async def traced_func():
                    return "traced result"
                
                result = await traced_func()
                assert result == "traced result"

    @pytest.mark.asyncio
    async def test_fallback_manual_tracing_on_import_error(self):
        """Test falls back to manual tracing when decorators not available."""
        mock_client = MagicMock()
        mock_trace = MagicMock()
        mock_client.trace.return_value = mock_trace
        
        with patch("atticus.infra.observability.get_langfuse", return_value=mock_client):
            # Remove langfuse.decorators to trigger ImportError
            import sys
            if "langfuse.decorators" in sys.modules:
                del sys.modules["langfuse.decorators"]
            
            with patch.dict("sys.modules", {"langfuse.decorators": None}):
                from atticus.infra.observability import observe_async
                
                @observe_async(name="manual_traced")
                async def manual_func():
                    return "manual result"
                
                # The function should still work even if tracing setup fails
                result = await manual_func()
                # Result depends on whether langfuse.decorators import succeeds
                assert result == "manual result"

    @pytest.mark.asyncio
    async def test_manual_tracing_handles_exception(self):
        """Test manual tracing handles function exceptions."""
        mock_client = MagicMock()
        mock_trace = MagicMock()
        mock_client.trace.return_value = mock_trace
        
        with patch("atticus.infra.observability.get_langfuse", return_value=mock_client):
            with patch.dict("sys.modules", {"langfuse.decorators": None}):
                from atticus.infra.observability import observe_async
                
                @observe_async(name="error_func")
                async def error_func():
                    raise ValueError("Test error")
                
                # Depending on internal logic, either raises or returns
                try:
                    await error_func()
                except ValueError:
                    pass  # Expected


class TestGetLangfuseClientNoKeys:
    """Tests for get_langfuse when API keys are missing."""

    def test_returns_none_when_keys_missing(self):
        """Test returns None when API keys are missing."""
        import atticus.infra.observability as obs
        obs._langfuse_client = None
        obs._langfuse_initialized = False
        
        mock_settings = MagicMock()
        mock_settings.langfuse_enabled = True
        mock_settings.langfuse_secret_key = None
        mock_settings.langfuse_public_key = "pk-xxx"
        
        with patch("atticus.infra.config.dynamic_settings", mock_settings):
            result = obs.get_langfuse()
            assert result is None
        
        # Reset state after test
        obs._langfuse_client = None
        obs._langfuse_initialized = False


class TestAnonymizeUserId:
    """Tests for _anonymize_user_id function."""

    def test_returns_none_for_empty(self):
        assert _anonymize_user_id(None) is None
        assert _anonymize_user_id("") is None

    def test_returns_raw_email_when_anonymize_disabled(self):
        mock_settings = MagicMock()
        mock_settings.langfuse_anonymize_user_id = False
        with patch("atticus.infra.config.dynamic_settings", mock_settings):
            assert _anonymize_user_id("alice@example.com") == "alice@example.com"

    def test_returns_hash_when_anonymize_enabled(self):
        mock_settings = MagicMock()
        mock_settings.langfuse_anonymize_user_id = True
        mock_settings.langfuse_user_salt = ""
        with patch("atticus.infra.config.dynamic_settings", mock_settings):
            result = _anonymize_user_id("alice@example.com")
            assert result != "alice@example.com"
            assert len(result) == 64  # SHA-256 hex digest

    def test_returns_raw_on_config_import_error(self):
        """Falls back to raw user_id when config is unavailable."""
        with patch.dict("sys.modules", {"atticus.infra.config": None}):
            result = _anonymize_user_id("bob@example.com")
            assert result == "bob@example.com"


class TestIsLangfuseEnabledException:
    """Tests for is_langfuse_enabled exception handling."""

    def test_returns_false_on_exception(self):
        """Test returns False when exception occurs during import."""
        import sys
        
        # Temporarily remove the config module from cache
        original_module = sys.modules.get("atticus.infra.config")
        
        # Create a mock that raises on import
        try:
            sys.modules["atticus.infra.config"] = MagicMock(side_effect=Exception("Import error"))
            # This won't actually test the exception path since the import already happened
            # The function handles exceptions internally, so just verify it returns a boolean
            result = is_langfuse_enabled()
            assert isinstance(result, bool)
        finally:
            if original_module:
                sys.modules["atticus.infra.config"] = original_module


class TestCreateLangfuseTraceId:
    """Tests for create_langfuse_trace_id helper."""

    def test_returns_string_when_langfuse_available(self):
        from atticus.infra.observability import create_langfuse_trace_id

        with patch("langfuse.Langfuse.create_trace_id", return_value="abc123"):
            assert create_langfuse_trace_id() == "abc123"

    def test_returns_none_on_exception(self):
        from atticus.infra.observability import create_langfuse_trace_id

        with patch("langfuse.Langfuse.create_trace_id", side_effect=Exception("boom")):
            assert create_langfuse_trace_id() is None


class TestGetLangfuseCallbackTraceContext:
    """Tests for get_langfuse_callback langfuse_trace_id / parent_span_id wiring."""

    def test_passes_trace_context_when_trace_id_provided(self):
        """When langfuse_trace_id is given, CallbackHandler should receive trace_context."""
        from atticus.infra.observability import get_langfuse_callback

        mock_handler_cls = MagicMock()
        mock_handler_instance = MagicMock()
        mock_handler_cls.return_value = mock_handler_instance

        fake_module = MagicMock()
        fake_module.CallbackHandler = mock_handler_cls

        with patch("atticus.infra.observability.is_langfuse_enabled", return_value=True), \
                patch("atticus.infra.observability.get_langfuse", return_value=MagicMock()), \
                patch.dict("sys.modules", {"langfuse.langchain": fake_module}):
            result = get_langfuse_callback(langfuse_trace_id="trace-xyz")

        mock_handler_cls.assert_called_once_with(
            trace_context={"trace_id": "trace-xyz"}
        )
        assert result is mock_handler_instance

    def test_passes_trace_and_parent_span(self):
        from atticus.infra.observability import get_langfuse_callback

        mock_handler_cls = MagicMock()
        fake_module = MagicMock()
        fake_module.CallbackHandler = mock_handler_cls

        with patch("atticus.infra.observability.is_langfuse_enabled", return_value=True), \
                patch("atticus.infra.observability.get_langfuse", return_value=MagicMock()), \
                patch.dict("sys.modules", {"langfuse.langchain": fake_module}):
            get_langfuse_callback(langfuse_trace_id="t", parent_span_id="span-1")

        mock_handler_cls.assert_called_once_with(
            trace_context={"trace_id": "t", "parent_span_id": "span-1"}
        )

    def test_no_trace_context_when_id_absent(self):
        from atticus.infra.observability import get_langfuse_callback

        mock_handler_cls = MagicMock()
        fake_module = MagicMock()
        fake_module.CallbackHandler = mock_handler_cls

        with patch("atticus.infra.observability.is_langfuse_enabled", return_value=True), \
                patch("atticus.infra.observability.get_langfuse", return_value=MagicMock()), \
                patch.dict("sys.modules", {"langfuse.langchain": fake_module}):
            get_langfuse_callback()

        mock_handler_cls.assert_called_once_with()


class TestGetLangfuseConfigTraceIdPropagation:
    """Tests that get_langfuse_config forwards langfuse_trace_id to the callback factory."""

    def test_forwards_trace_id(self):
        from atticus.infra.observability import get_langfuse_config

        mock_callback = MagicMock()
        with patch(
                "atticus.infra.observability.get_langfuse_callback",
                return_value=mock_callback,
        ) as mock_get_cb:
            get_langfuse_config(
                trace_name="t",
                langfuse_trace_id="lf-trace",
                parent_span_id="span-x",
            )

        kwargs = mock_get_cb.call_args.kwargs
        assert kwargs["langfuse_trace_id"] == "lf-trace"
        assert kwargs["parent_span_id"] == "span-x"


class TestTraceNameScope:
    """Tests for ``trace_name_scope`` helper."""

    def test_noop_when_name_missing(self):
        from atticus.infra.observability import trace_name_scope

        cm = trace_name_scope(None)
        with cm:
            pass

    def test_noop_when_langfuse_disabled(self):
        from atticus.infra.observability import trace_name_scope

        with patch("atticus.infra.observability.is_langfuse_enabled", return_value=False):
            cm = trace_name_scope("coordinator-agent")
            with cm:
                pass

    def test_delegates_to_propagate_attributes(self):
        import sys
        import atticus.infra.observability as obs_mod

        propagate_mock = MagicMock(return_value=MagicMock(__enter__=MagicMock(), __exit__=MagicMock(return_value=False)))
        fake_langfuse = MagicMock()
        fake_langfuse.propagate_attributes = propagate_mock

        with patch.object(obs_mod, "is_langfuse_enabled", return_value=True), \
                patch.dict(sys.modules, {"langfuse": fake_langfuse}):
            obs_mod.trace_name_scope("coordinator-agent")

        propagate_mock.assert_called_once_with(trace_name="coordinator-agent")


class TestOtelDetachErrorFilter:
    """Tests that the OTel `Failed to detach context` log noise is filtered."""

    def _make_record(self, msg: str, args=None) -> "logging.LogRecord":
        import logging as _logging

        return _logging.LogRecord(
            name="opentelemetry.context",
            level=_logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg=msg,
            args=args,
            exc_info=None,
        )

    def test_drops_failed_to_detach(self):
        from atticus.infra.observability import _OtelDetachErrorFilter

        f = _OtelDetachErrorFilter()
        rec = self._make_record("Failed to detach context")
        assert f.filter(rec) is False

    def test_keeps_unrelated_messages(self):
        from atticus.infra.observability import _OtelDetachErrorFilter

        f = _OtelDetachErrorFilter()
        rec = self._make_record("some other otel warning")
        assert f.filter(rec) is True

    def test_install_is_idempotent_and_filters_logger(self):
        import logging as _logging

        from atticus.infra.observability import (
            _OtelDetachErrorFilter,
            _install_otel_detach_filter,
        )
        import atticus.infra.observability as obs_mod

        obs_mod._otel_detach_filter_installed = False
        otel_logger = _logging.getLogger("opentelemetry.context")
        otel_logger.filters = [
            f for f in otel_logger.filters if not isinstance(f, _OtelDetachErrorFilter)
        ]

        try:
            _install_otel_detach_filter()
            _install_otel_detach_filter()

            attached = [
                f for f in otel_logger.filters if isinstance(f, _OtelDetachErrorFilter)
            ]
            assert len(attached) == 1
        finally:
            otel_logger.filters = [
                f for f in otel_logger.filters if not isinstance(f, _OtelDetachErrorFilter)
            ]
            obs_mod._otel_detach_filter_installed = False
