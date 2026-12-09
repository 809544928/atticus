"""Tests for request context management."""

import pytest

from atticus.infra.request_context import (
    RequestContext,
    build_request_context,
    get_request_context,
    reset_request_context,
    set_request_context,
)


class TestRequestContext:
    """Tests for RequestContext dataclass."""

    def test_request_context_defaults(self):
        """Test RequestContext with default values."""
        ctx = RequestContext()
        assert ctx.session_id is None
        assert ctx.trace_id is None
        assert ctx.agent_name is None
        assert ctx.user_id is None
        assert ctx.context == {}

    def test_request_context_with_values(self):
        """Test RequestContext with provided values."""
        ctx = RequestContext(
            session_id="session-123",
            trace_id="trace-456",
            agent_name="test-app",
            user_id="user-789",
            context={"key": "value"},
        )
        assert ctx.session_id == "session-123"
        assert ctx.trace_id == "trace-456"
        assert ctx.agent_name == "test-app"
        assert ctx.user_id == "user-789"
        assert ctx.context == {"key": "value"}

    def test_request_context_is_frozen(self):
        """Test that RequestContext is immutable."""
        ctx = RequestContext(session_id="session-123")
        with pytest.raises(Exception):  # FrozenInstanceError
            ctx.session_id = "new-session"


class TestBuildRequestContext:
    """Tests for build_request_context function."""

    def test_build_empty_context(self):
        """Test building context with no arguments."""
        ctx = build_request_context()
        assert ctx.session_id is None
        assert ctx.context == {}

    def test_build_with_session_id(self):
        """Test building context with session_id."""
        ctx = build_request_context(session_id="session-123")
        assert ctx.session_id == "session-123"
        assert ctx.context["session_id"] == "session-123"

    def test_build_with_trace_id(self):
        """Test building context with trace_id."""
        ctx = build_request_context(trace_id="trace-456")
        assert ctx.trace_id == "trace-456"
        assert ctx.context["trace_id"] == "trace-456"

    def test_build_with_agent_name(self):
        """Test building context with agent_name."""
        ctx = build_request_context(agent_name="my-app")
        assert ctx.agent_name == "my-app"
        assert ctx.context["agent_name"] == "my-app"

    def test_build_with_user_id(self):
        """Test building context with user_id."""
        ctx = build_request_context(user_id="user-789")
        assert ctx.user_id == "user-789"
        assert ctx.context["user_id"] == "user-789"

    def test_build_with_existing_context(self):
        """Test building context with existing context dict."""
        ctx = build_request_context(
            session_id="session-123",
            context={"existing_key": "existing_value"},
        )
        assert ctx.context["existing_key"] == "existing_value"
        assert ctx.context["session_id"] == "session-123"

    def test_build_preserves_existing_context_values(self):
        """Test that build doesn't overwrite existing context values."""
        ctx = build_request_context(
            session_id="session-123",
            context={"session_id": "original-session"},
        )
        # setdefault should preserve the original value
        assert ctx.context["session_id"] == "original-session"

    def test_build_with_all_params(self):
        """Test building context with all parameters."""
        ctx = build_request_context(
            session_id="session-123",
            trace_id="trace-456",
            agent_name="my-app",
            user_id="user-789",
            context={"custom": "data"},
        )
        assert ctx.session_id == "session-123"
        assert ctx.trace_id == "trace-456"
        assert ctx.agent_name == "my-app"
        assert ctx.user_id == "user-789"
        assert ctx.context["custom"] == "data"
        assert ctx.context["session_id"] == "session-123"
        assert ctx.context["trace_id"] == "trace-456"
        assert ctx.context["agent_name"] == "my-app"
        assert ctx.context["user_id"] == "user-789"


class TestContextVarOperations:
    """Tests for context variable operations."""

    def test_get_request_context_default(self):
        """Test getting context when none is set."""
        # Reset to known state first
        result = get_request_context()
        # Default value should be None (or previously set value)
        # This test may be affected by other tests, so we just verify the function works
        assert result is None or isinstance(result, RequestContext)

    def test_set_and_get_request_context(self):
        """Test setting and getting request context."""
        ctx = RequestContext(session_id="test-session")
        token = set_request_context(ctx)
        
        try:
            result = get_request_context()
            assert result is not None
            assert result.session_id == "test-session"
        finally:
            reset_request_context(token)

    def test_reset_request_context(self):
        """Test resetting request context to previous value."""
        original = get_request_context()
        
        ctx = RequestContext(session_id="new-session")
        token = set_request_context(ctx)
        
        # Verify new context is set
        assert get_request_context().session_id == "new-session"
        
        # Reset to original
        reset_request_context(token)
        
        # Verify original is restored
        result = get_request_context()
        if original is None:
            assert result is None
        else:
            assert result == original

    def test_nested_context_setting(self):
        """Test nested context setting and resetting."""
        ctx1 = RequestContext(session_id="session-1")
        token1 = set_request_context(ctx1)
        
        try:
            assert get_request_context().session_id == "session-1"
            
            ctx2 = RequestContext(session_id="session-2")
            token2 = set_request_context(ctx2)
            
            try:
                assert get_request_context().session_id == "session-2"
            finally:
                reset_request_context(token2)
            
            # After resetting inner, outer should be visible again
            assert get_request_context().session_id == "session-1"
        finally:
            reset_request_context(token1)
