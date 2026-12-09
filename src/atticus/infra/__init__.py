"""Core module - Configuration and Observability."""

from atticus.infra.config import dynamic_settings
from atticus.infra.observability import (
    # Langfuse core
    get_langfuse,
    is_langfuse_enabled,
    init_langfuse,
    shutdown_langfuse,
    create_langfuse_trace_id,
    trace_name_scope,
    # LangChain integration (recommended)
    get_langfuse_callback,
    get_langfuse_config,
    # Decorators and manual logging
    observe_async,
    create_generation,
    # Legacy
    LangfuseCallbackHandler,
)

__all__ = [
    "dynamic_settings",
    # Langfuse core
    "get_langfuse",
    "is_langfuse_enabled",
    "init_langfuse",
    "shutdown_langfuse",
    "create_langfuse_trace_id",
    "trace_name_scope",
    # LangChain integration
    "get_langfuse_callback",
    "get_langfuse_config",
    # Decorators and manual logging
    "observe_async",
    "create_generation",
    "LangfuseCallbackHandler",
]
