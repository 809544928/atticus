"""Request-scoped context for tracing/metadata propagation.

We intentionally keep session_id/trace_id OUT of the user-visible prompt text.
Instead, we propagate them via async-safe contextvars so tools can access them when needed.
"""

from __future__ import annotations

from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass(frozen=True)
class RequestContext:
    session_id: Optional[str] = None
    trace_id: Optional[str] = None
    agent_name: Optional[str] = None
    user_id: Optional[str] = None
    context: dict[str, Any] = field(default_factory=dict)


_REQUEST_CONTEXT: ContextVar[Optional[RequestContext]] = ContextVar(
    "atticus_request_context",
    default=None,
)


def get_request_context() -> Optional[RequestContext]:
    """Get the current request context (if any)."""
    return _REQUEST_CONTEXT.get()


def set_request_context(ctx: RequestContext) -> Token[Optional[RequestContext]]:
    """Set request context for current async task; returns token for reset."""
    return _REQUEST_CONTEXT.set(ctx)


def reset_request_context(token: Token[Optional[RequestContext]]) -> None:
    """Reset request context to previous value."""
    _REQUEST_CONTEXT.reset(token)


def build_request_context(
        *,
        session_id: Optional[str] = None,
        trace_id: Optional[str] = None,
        agent_name: Optional[str] = None,
        user_id: Optional[str] = None,
        context: Optional[dict[str, Any]] = None,
) -> RequestContext:
    """Build a RequestContext, also mirroring ids into context dict when present."""
    effective_context = dict(context or {})
    if session_id:
        effective_context.setdefault("session_id", session_id)
    if trace_id:
        effective_context.setdefault("trace_id", trace_id)
    if agent_name:
        effective_context.setdefault("agent_name", agent_name)
    if user_id:
        effective_context.setdefault("user_id", user_id)
    return RequestContext(
        session_id=session_id,
        trace_id=trace_id,
        agent_name=agent_name,
        user_id=user_id,
        context=effective_context,
    )


def get_effective_atticus_context() -> dict[str, Any]:
    """Get best-effort context for tools/middlewares.

    Priority:
    1) LangChain runnable config (configurable.atticus_context) if available
    2) Our request_context contextvar
    3) Merge: if (1) found atticus_context but it lacks ticket_id, overlay with (2)
    """
    atticus_ctx: dict[str, Any] | None = None

    # 1) Try to read from LangChain's runnable config contextvar (if present)
    try:
        from langchain_core.runnables.config import var_child_runnable_config  # type: ignore

        cfg = var_child_runnable_config.get() or {}
        configurable = cfg.get("configurable") or {}
        raw = configurable.get("atticus_context")
        if isinstance(raw, dict) and raw:
            atticus_ctx = dict(raw)
    except Exception:
        pass

    # 2) Fallback / supplement from our own request context
    ctx = get_request_context()
    req_ctx = dict(ctx.context) if ctx and isinstance(ctx.context, dict) else {}

    if atticus_ctx and atticus_ctx.get("ticket_id"):
        return atticus_ctx

    if req_ctx.get("ticket_id"):
        if atticus_ctx:
            merged = {**req_ctx, **atticus_ctx}
            return merged
        return req_ctx

    return atticus_ctx or req_ctx or {}
