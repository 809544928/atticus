"""Langfuse observability integration for LLM tracing.

This module provides centralized Langfuse configuration and utilities
for tracing LLM calls across the application.

Usage:
    # 1. With LangChain (recommended for agents)
    from atticus.infra.observability import get_langfuse_callback
    
    callback = get_langfuse_callback(
        trace_name="coordinator",
        user_id="user123",
        session_id="session456",
    )
    if callback:
        result = await agent.ainvoke(input, config={"callbacks": [callback]})
    
    # 2. Decorator for async functions
    from atticus.infra.observability import observe_async
    
    @observe_async(name="my_function")
    async def my_llm_function():
        ...
    
    # 3. Direct Langfuse client access
    from atticus.infra.observability import get_langfuse
    
    langfuse = get_langfuse()
    if langfuse:
        trace = langfuse.trace(name="my_trace")
        ...
"""

import hashlib
import json
import logging
import os
from contextlib import nullcontext
from functools import wraps
from typing import Any, Callable, ContextManager, Optional, TypeVar, ParamSpec

logger = logging.getLogger(__name__)

# Type variables for generic decorator
P = ParamSpec("P")
R = TypeVar("R")

# Global Langfuse client instance
_langfuse_client: Optional[Any] = None
_langfuse_initialized: bool = False
_otel_detach_filter_installed: bool = False


class _OtelDetachErrorFilter(logging.Filter):
    """Suppress the noisy ``Failed to detach context`` error emitted by
    ``opentelemetry.context`` when Langfuse's LangChain ``CallbackHandler``
    finishes a span in a different asyncio ``contextvars`` context than the
    one where it was attached.

    This is a known benign interaction between Langfuse v4 (OTel-backed),
    LangGraph async execution and Python's ``contextvars``: the OTel span /
    trace still gets exported correctly, only the ``detach`` token fails to
    reset, which OTel logs as ERROR. We filter just that one message and
    let every other ``opentelemetry.context`` log through.
    """

    _NEEDLE = "Failed to detach context"

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: D401
        try:
            return self._NEEDLE not in record.getMessage()
        except Exception:
            return True


def _install_otel_detach_filter() -> None:
    """Idempotently attach ``_OtelDetachErrorFilter`` to the
    ``opentelemetry.context`` logger. Safe to call multiple times."""
    global _otel_detach_filter_installed
    if _otel_detach_filter_installed:
        return
    try:
        otel_logger = logging.getLogger("opentelemetry.context")
        if not any(isinstance(f, _OtelDetachErrorFilter) for f in otel_logger.filters):
            otel_logger.addFilter(_OtelDetachErrorFilter())
        _otel_detach_filter_installed = True
    except Exception as e:  # defensive: never break app startup on logging config
        logger.debug("Failed to install OTel detach filter: %s", e)


def _anonymize_user_id(user_id: Optional[str]) -> Optional[str]:
    """Optionally anonymize user_id before sending to Langfuse.

    When ``langfuse_anonymize_user_id`` is True (opt-in), the raw
    identifier is SHA-256 hashed so the monitoring system only sees
    opaque IDs.  When False (default for self-hosted), the original
    value (e.g. email) is kept for easier debugging.
    """
    if not user_id:
        return None
    try:
        from atticus.infra.config import dynamic_settings

        if not getattr(dynamic_settings, "langfuse_anonymize_user_id", False):
            return user_id

        salt = str(getattr(dynamic_settings, "langfuse_user_salt", "") or "")
    except Exception:
        return user_id

    data = f"{salt}:{user_id}".encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def is_langfuse_enabled() -> bool:
    """Check if Langfuse is enabled in settings."""
    try:
        from atticus.infra.config import dynamic_settings
        return bool(
            dynamic_settings.langfuse_enabled
            and dynamic_settings.langfuse_secret_key
            and dynamic_settings.langfuse_public_key
        )
    except Exception:
        return False


def get_langfuse() -> Optional[Any]:
    """Get the global Langfuse client instance.
    
    Returns None if Langfuse is not enabled or not configured.
    Lazily initializes the client on first call.
    """
    global _langfuse_client, _langfuse_initialized
    
    if _langfuse_initialized:
        return _langfuse_client
    
    _langfuse_initialized = True
    
    try:
        from atticus.infra.config import dynamic_settings
        
        if not dynamic_settings.langfuse_enabled:
            logger.debug("Langfuse is disabled")
            return None
        
        if not dynamic_settings.langfuse_secret_key or not dynamic_settings.langfuse_public_key:
            logger.warning("Langfuse enabled but API keys not configured")
            return None
        
        # Set environment variables for Langfuse (required by v3+ CallbackHandler)
        os.environ["LANGFUSE_SECRET_KEY"] = dynamic_settings.langfuse_secret_key
        os.environ["LANGFUSE_PUBLIC_KEY"] = dynamic_settings.langfuse_public_key
        os.environ["LANGFUSE_HOST"] = dynamic_settings.langfuse_host
        
        # Disable media upload to avoid "[Errno 99] Cannot assign requested address"
        # errors when the self-hosted Langfuse's object storage is unreachable from pods.
        # Core trace data is unaffected; only multimodal media attachments are skipped.
        if not os.environ.get("LANGFUSE_MEDIA_UPLOAD_ENABLED"):
            os.environ["LANGFUSE_MEDIA_UPLOAD_ENABLED"] = "false"
        
        from langfuse import Langfuse
        
        _langfuse_client = Langfuse(
            secret_key=dynamic_settings.langfuse_secret_key,
            public_key=dynamic_settings.langfuse_public_key,
            host=dynamic_settings.langfuse_host,
            flush_at=10,  # Flush every 10 events
            flush_interval=5,  # Or every 5 seconds
        )
        
        _install_otel_detach_filter()

        logger.info(f"Langfuse initialized (host: {dynamic_settings.langfuse_host})")
        
        return _langfuse_client
        
    except ImportError:
        logger.warning("Langfuse package not installed. Run: pip install langfuse")
        return None
    except Exception as e:
        logger.error(f"Failed to initialize Langfuse: {e}")
        return None


def init_langfuse() -> bool:
    """Initialize Langfuse client explicitly.
    
    Call this at application startup to eagerly initialize Langfuse.
    Returns True if initialization was successful.
    """
    client = get_langfuse()
    return client is not None


def create_langfuse_trace_id() -> Optional[str]:
    """Generate a new Langfuse-compatible trace_id (32-char hex).

    Use this in business code when you want multiple ``agent.run()`` /
    ``FastTaskAgent.run()`` calls (across ``await`` boundaries, e.g. main
    inspection agent + summary generator) to share the same Langfuse trace.

    Returns ``None`` on any failure (langfuse not installed, client error,
    etc.); callers should pass through ``None`` and downstream code will fall
    back to default behavior (one trace per ``CallbackHandler`` instance).
    """
    try:
        from langfuse import Langfuse
        return Langfuse.create_trace_id()
    except Exception as e:
        logger.debug("create_langfuse_trace_id failed: %s", e)
        return None


def trace_name_scope(name: Optional[str]) -> ContextManager[Any]:
    """Pin ``langfuse.trace.name`` to ``name`` for every span created within
    the scope.

    Why this exists: when multiple ``agent.run()`` calls share a single
    Langfuse ``trace_id`` (e.g. main inspection coordinator + ``FastTaskAgent``
    summary), Langfuse UI derives the trace name from the most recently
    created root-level observation, so the last ``agent.run()`` "wins" and
    the trace gets mislabeled. Entering this scope before the first
    ``agent.run()`` stamps a stable ``langfuse.trace.name`` on the OTel
    context, which every downstream span inherits.

    Becomes a no-op when Langfuse is disabled or not installed, so callers
    can use it unconditionally::

        with trace_name_scope("coordinator-agent"):
            await agent.run(...)
            await summary_agent.run(...)
    """
    if not name or not is_langfuse_enabled():
        return nullcontext()
    try:
        from langfuse import propagate_attributes
        return propagate_attributes(trace_name=name)
    except Exception as e:  # defensive: never break business flow on tracing setup
        logger.debug("trace_name_scope fell back to no-op: %s", e)
        return nullcontext()


def shutdown_langfuse() -> None:
    """Flush and shutdown Langfuse client.
    
    Call this at application shutdown to ensure all traces are sent.
    """
    global _langfuse_client, _langfuse_initialized
    
    if _langfuse_client is not None:
        try:
            _langfuse_client.flush()
            _langfuse_client.shutdown()
            logger.info("Langfuse shutdown complete")
        except Exception as e:
            logger.error(f"Failed to shutdown Langfuse: {e}")
        finally:
            _langfuse_client = None
            _langfuse_initialized = False


def observe_async(
    name: Optional[str] = None,
    metadata: Optional[dict] = None,
    tags: Optional[list[str]] = None,
) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Decorator for tracing async functions with Langfuse.
    
    If Langfuse is not enabled, the function runs without tracing.
    
    Args:
        name: Name for the span (defaults to function name)
        metadata: Additional metadata to attach to the span
        tags: Tags to categorize the trace
        
    Example:
        @observe_async(name="vision_analysis", tags=["vision", "azure"])
        async def analyze_image(image_bytes: bytes) -> str:
            ...
    """
    def decorator(func: Callable[P, R]) -> Callable[P, R]:
        @wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            langfuse = get_langfuse()
            
            if langfuse is None:
                # Langfuse not enabled, run without tracing
                return await func(*args, **kwargs)
            
            span_name = name or func.__name__
            
            try:
                # Try to use langfuse decorators if available
                from langfuse.decorators import observe
                
                # Create an observed version of the function
                @observe(name=span_name)
                async def traced_func(*a, **kw):
                    return await func(*a, **kw)
                
                return await traced_func(*args, **kwargs)
                
            except ImportError:
                # Fallback to manual tracing
                trace = langfuse.trace(
                    name=span_name,
                    metadata=metadata or {},
                    tags=tags or [],
                )
                
                try:
                    result = await func(*args, **kwargs)
                    trace.update(status_message="success")
                    return result
                except Exception as e:
                    trace.update(
                        status_message="error",
                        metadata={"error": str(e)},
                    )
                    raise
        
        return wrapper
    return decorator


def create_generation(
    name: str,
    model: str,
    input_data: Any,
    output_data: Optional[str] = None,
    metadata: Optional[dict] = None,
    usage: Optional[dict] = None,
    trace_id: Optional[str] = None,
) -> Optional[Any]:
    """Create a generation span for LLM calls.
    
    This is useful for manually logging LLM generations with full details.
    
    Args:
        name: Name of the generation (e.g., "vision_analysis")
        model: Model name (e.g., "gpt-4o", "claude-3-sonnet")
        input_data: Input to the model (prompt, messages, etc.)
        output_data: Model output
        metadata: Additional metadata
        usage: Token usage dict with keys like "input", "output", "total"
        trace_id: Optional trace ID to attach to
        
    Returns:
        Generation object if Langfuse is enabled, None otherwise
    """
    langfuse = get_langfuse()
    if langfuse is None:
        return None
    
    try:
        # Langfuse 3.x API: use start_generation instead of generation
        generation = langfuse.start_generation(
            name=name,
            model=model,
            input=input_data,
            metadata=metadata or {},
        )
        
        # Update generation with output and usage if provided
        if output_data is not None:
            generation.update(output=output_data)
        
        if usage is not None:
            generation.update(usage=usage)
        
        # End the generation
        generation.end()
        
        return generation
    except Exception as e:
        logger.error(f"Failed to create Langfuse generation: {e}")
        return None


def _build_root_capturing_handler_cls():
    """Lazy subclass of Langfuse ``CallbackHandler`` that captures the id of the
    first root-level observation (parent_run_id is None) into an external dict.

    Returns None when langfuse is not installed.
    """
    try:
        from langfuse.langchain import CallbackHandler
    except ImportError:
        return None

    class _RootCapturingCallbackHandler(CallbackHandler):  # type: ignore[misc]
        def __init__(self, *args, _out: Optional[dict] = None, **kwargs):
            super().__init__(*args, **kwargs)
            self._root_out = _out

        def on_chain_start(self, serialized, inputs, *, run_id, parent_run_id=None, **kwargs):  # type: ignore[override]
            result = super().on_chain_start(
                serialized, inputs, run_id=run_id, parent_run_id=parent_run_id, **kwargs
            )
            out = self._root_out
            if out is not None and parent_run_id is None and "root_span_id" not in out:
                try:
                    obs = self._runs.get(run_id)
                    if obs is not None:
                        span_id = getattr(obs, "id", None)
                        trace_id = getattr(obs, "trace_id", None)
                        if span_id:
                            out["root_span_id"] = span_id
                        if trace_id and "trace_id" not in out:
                            out["trace_id"] = trace_id
                except Exception as e:
                    logger.debug("Failed to capture root span id: %s", e)
            return result

    return _RootCapturingCallbackHandler


def get_langfuse_callback(
    trace_name: Optional[str] = None,
    user_id: Optional[str] = None,
    session_id: Optional[str] = None,
    metadata: Optional[dict] = None,
    tags: Optional[list[str]] = None,
    langfuse_trace_id: Optional[str] = None,
    parent_span_id: Optional[str] = None,
    out: Optional[dict] = None,
    **kwargs,
) -> Optional[Any]:
    """Get a LangChain callback handler for Langfuse tracing.
    
    This is the recommended way to integrate Langfuse with LangChain agents.
    Returns None if Langfuse is not enabled, allowing graceful degradation.
    
    Args:
        trace_name: Name for the trace (e.g., "coordinator", "custom_analysis")
        user_id: User ID for the trace (for user-level analytics). This value
            MUST already be anonymized / non-PII by callers.
        session_id: Session ID to group related traces
        metadata: Additional metadata to attach to the trace
        tags: Tags to categorize the trace
        langfuse_trace_id: Optional Langfuse-format trace id (32-char hex,
            obtained via ``create_langfuse_trace_id()``). When provided, the
            callback will append observations to this existing trace instead
            of starting a new one. Use this to stitch multiple ``agent.run()``
            calls into a single Langfuse trace across ``await`` boundaries.
        parent_span_id: Optional Langfuse parent span id; only meaningful when
            ``langfuse_trace_id`` is also given.
        out: Optional mutable dict that will be populated after the first root
            observation is created. Keys written: ``root_span_id`` and
            ``trace_id``. Use this to chain subsequent ``agent.run()`` calls
            under the first run's root observation (UI shows proper parent/child).
        **kwargs: Additional arguments passed to CallbackHandler

    Returns:
        CallbackHandler if Langfuse is enabled, None otherwise
        
    Example:
        callback = get_langfuse_callback(
            trace_name="coordinator",
            user_id="user123",
            session_id="session456",
            tags=["production"],
        )
        
        # Use with LangChain/LangGraph
        config = {"callbacks": [callback]} if callback else {}
        result = await agent.ainvoke(input, config=config)
    """
    if not is_langfuse_enabled():
        return None
    
    try:
        langfuse_client = get_langfuse()
        if langfuse_client is None:
            return None
        
        from langfuse.langchain import CallbackHandler

        trace_context: Optional[dict[str, str]] = None
        if langfuse_trace_id:
            trace_context = {"trace_id": langfuse_trace_id}
            if parent_span_id:
                trace_context["parent_span_id"] = parent_span_id

        if out is not None:
            capturing_cls = _build_root_capturing_handler_cls()
            if capturing_cls is not None:
                if trace_context is not None:
                    return capturing_cls(trace_context=trace_context, _out=out)
                return capturing_cls(_out=out)

        if trace_context is not None:
            return CallbackHandler(trace_context=trace_context)
        return CallbackHandler()

    except ImportError:
        logger.debug("langfuse.langchain not available")
        return None
    except Exception as e:
        logger.error(f"Failed to create Langfuse callback: {e}")
        return None


def get_langfuse_config(
    trace_name: Optional[str] = None,
    user_id: Optional[str] = None,
    session_id: Optional[str] = None,
    metadata: Optional[dict] = None,
    tags: Optional[list[str]] = None,
    langfuse_trace_id: Optional[str] = None,
    parent_span_id: Optional[str] = None,
    out: Optional[dict] = None,
) -> dict:
    """Get a LangChain config dict with Langfuse callback if enabled.
    
    This is a convenience function that returns a ready-to-use config dict.
    If Langfuse is disabled, returns an empty dict.
    
    Args:
        trace_name: Name for the trace
        user_id: User ID for the trace (raw identifier; will be anonymized
            before sending to Langfuse)
        session_id: Session ID to group related traces
        metadata: Additional metadata
        tags: Tags to categorize the trace
        langfuse_trace_id: Optional Langfuse trace id to append to (see
            ``get_langfuse_callback`` for details).
        parent_span_id: Optional Langfuse parent span id.

    Returns:
        Config dict with callbacks, or empty dict if Langfuse is disabled
        
    Example:
        config = get_langfuse_config(trace_name="coordinator", user_id="user123")
        config["recursion_limit"] = 50  # Add other config options
        result = await agent.ainvoke(input, config=config)
    """
    anonymized_user_id = _anonymize_user_id(user_id)

    callback = get_langfuse_callback(
        trace_name=trace_name,
        user_id=anonymized_user_id,
        session_id=session_id,
        metadata=metadata,
        tags=tags,
        langfuse_trace_id=langfuse_trace_id,
        parent_span_id=parent_span_id,
        out=out,
    )
    
    if callback is None:
        return {}

    # Langfuse v3 CallbackHandler reads trace attributes from LangChain
    # config["metadata"] using the "langfuse_" prefix.
    langfuse_metadata: dict[str, Any] = {}
    if anonymized_user_id:
        langfuse_metadata["langfuse_user_id"] = anonymized_user_id
    if session_id:
        langfuse_metadata["langfuse_session_id"] = session_id
    if tags:
        langfuse_metadata["langfuse_tags"] = tags
    if metadata:
        langfuse_metadata["langfuse_metadata"] = json.dumps(metadata, default=str)

    config: dict[str, Any] = {"callbacks": [callback]}
    if langfuse_metadata:
        config["metadata"] = langfuse_metadata
    if trace_name:
        config["run_name"] = trace_name

    return config


class LangfuseCallbackHandler:
    """Callback handler for integrating with LangChain.
    
    DEPRECATED: Use get_langfuse_callback() instead.
    
    Usage with LangChain:
        from atticus.infra.observability import LangfuseCallbackHandler
        
        handler = LangfuseCallbackHandler.create()
        if handler:
            chain.invoke(input, config={"callbacks": [handler]})
    """
    
    @classmethod
    def create(cls, **kwargs) -> Optional[Any]:
        """Create a LangChain callback handler if Langfuse is enabled.
        
        DEPRECATED: Use get_langfuse_callback() instead.
        """
        return get_langfuse_callback(**kwargs)

