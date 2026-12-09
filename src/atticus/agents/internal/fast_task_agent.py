"""FastTaskAgent: lightweight single-LLM-call agent.

Fills the architectural gap between full Coordinator agents and bare
``llm.ainvoke`` calls. Wraps a single LLM invocation as a minimal LangGraph
so it inherits the standard ``BaseAgent`` plumbing (Langfuse callback,
request_context, config). Use it for "one-shot text-in / text-out" tasks
such as summary generation or structured-field extraction.

This agent is intentionally NOT registered in any router. Import it
directly from server-side code:

    from atticus.agents.internal import FastTaskAgent

    summary = await FastTaskAgent().run(
        query=report_text,
        system_prompt=SUMMARY_SYSTEM_PROMPT,
        langfuse_trace_id=lf_trace_id,
        tags=["inspection", "summary"],
    )
"""

from __future__ import annotations

import logging
from typing import Any, Optional, Type, TypeVar

from langchain_core.messages import AIMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from pydantic import BaseModel
from typing_extensions import Annotated, TypedDict

from atticus.agents.core.base_agent import BaseAgent
from atticus.infra.llm import create_llm, create_subagent_llm, create_subagent_llm_by_name

logger = logging.getLogger(__name__)

TModel = TypeVar("TModel", bound=BaseModel)


class _FastTaskState(TypedDict):
    """Minimal LangGraph state: just a message list."""

    messages: Annotated[list, add_messages]


def extract_last_message_text(state: Any) -> str:
    """Extract plain text of the last assistant message from a LangGraph state.

    Accepts the dict returned by ``BaseAgent.run()`` (shape: ``{"messages": [...]}``)
    or any object exposing a ``messages`` attribute; handles string / dict /
    list-of-blocks content. Returns an empty string when the state has no
    messages or the content cannot be extracted.

    This is the single source of truth for "LangGraph state -> assistant text"
    extraction across the codebase (FastTaskAgent, inspection_handler, ...).
    """
    if isinstance(state, dict):
        messages = state.get("messages") or []
    else:
        messages = getattr(state, "messages", None) or []
    if not messages:
        return ""
    msg = messages[-1]
    content = getattr(msg, "content", None)
    if content is None and isinstance(msg, dict):
        content = msg.get("content", "")
    if isinstance(content, list):
        parts: list[str] = []
        for c in content:
            if isinstance(c, str):
                parts.append(c)
            elif isinstance(c, dict) and "text" in c:
                parts.append(str(c["text"]))
        return "".join(parts)
    return str(content or "")


def _build_fast_task_graph(
    llm: Any,
    system_prompt: str,
    *,
    schema: Optional[Type[BaseModel]] = None,
) -> Any:
    """Compile a minimal START -> llm_node -> END graph.

    When ``schema`` is provided, the LLM is wrapped with ``with_structured_output``
    and its parsed pydantic result is serialized to JSON and placed inside an
    ``AIMessage`` so the LangGraph ``messages`` reducer remains happy and
    downstream callers can re-parse via ``schema.model_validate_json()``.
    """
    runnable = llm.with_structured_output(schema) if schema is not None else llm

    async def llm_node(state: _FastTaskState) -> dict[str, Any]:
        prior = list(state.get("messages") or [])
        messages: list[Any] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.extend(prior)
        resp = await runnable.ainvoke(messages)
        if schema is not None:
            content = resp.model_dump_json() if isinstance(resp, BaseModel) else str(resp)
            return {"messages": [AIMessage(content=content)]}
        return {"messages": [resp]}

    builder = StateGraph(_FastTaskState)
    builder.add_node("llm", llm_node)
    builder.add_edge(START, "llm")
    builder.add_edge("llm", END)
    return builder.compile()


class FastTaskAgent(BaseAgent):
    """Single-LLM-call agent for lightweight text-in / text-out tasks."""

    name = "fast-task-agent"
    description = "Internal lightweight LLM task agent (not exposed via routing)"

    async def _get_graph(
            self,
            *,
            context: Optional[dict[str, Any]] = None,
            **_kwargs: Any,
    ) -> Any:
        # Reads ``__fast_task_system_prompt`` / ``__fast_task_schema`` /
        # ``__fast_task_model_name`` from context; other BaseAgent kwargs ignored.
        system_prompt = ""
        schema: Optional[Type[BaseModel]] = None
        model_name: Optional[str] = None
        if context:
            system_prompt = str(context.get("__fast_task_system_prompt", "") or "")
            raw_schema = context.get("__fast_task_schema")
            if isinstance(raw_schema, type) and issubclass(raw_schema, BaseModel):
                schema = raw_schema
            raw_model = context.get("__fast_task_model_name")
            if isinstance(raw_model, str) and raw_model:
                model_name = raw_model
        if model_name:
            llm = create_subagent_llm_by_name(model_name) or create_llm()
        else:
            llm = create_subagent_llm(fast=True) or create_llm()
        return _build_fast_task_graph(llm, system_prompt, schema=schema)

    async def run(  # type: ignore[override]
            self,
            query: str,
            *,
            system_prompt: str,
            session_id: Optional[str] = None,
            trace_id: Optional[str] = None,
            langfuse_trace_id: Optional[str] = None,
            parent_span_id: Optional[str] = None,
            tags: Optional[list[str]] = None,
            metadata: Optional[dict[str, Any]] = None,
            model_name: Optional[str] = None,
    ) -> str:
        """Run a single LLM call and return the assistant's text content.

        Args:
            query: User prompt / input text.
            system_prompt: System message guiding the LLM behavior.
            session_id: Optional Langfuse session id (groups related traces).
            trace_id: Optional business trace id (stored as metadata).
            langfuse_trace_id: Optional Langfuse-format trace id (32-char hex)
                to append observations to an existing trace. Use
                ``create_langfuse_trace_id()`` upstream to share a trace
                across multiple ``agent.run()`` calls.
            tags: Optional Langfuse tags appended to the trace.
            metadata: Optional extra metadata dict.
            model_name: Optional ``llm_model_config`` key to override the
                default fast model for this call; unknown keys fall back to
                ``llm_fast_model``.

        Returns:
            The assistant's text content. Returns "" on any failure (logged).
        """
        ctx: dict[str, Any] = {"__fast_task_system_prompt": system_prompt}
        if model_name and model_name.strip():
            ctx["__fast_task_model_name"] = model_name.strip()
        if tags:
            ctx["langfuse_extra_tags"] = list(tags)
        if metadata:
            for k, v in metadata.items():
                if k not in ctx:
                    ctx[k] = v

        try:
            result = await super().run(
                query=query,
                context=ctx,
                session_id=session_id,
                trace_id=trace_id,
                langfuse_trace_id=langfuse_trace_id,
                parent_span_id=parent_span_id,
            )
        except Exception as e:
            logger.warning("FastTaskAgent.run failed: %s", e)
            return ""

        return extract_last_message_text(result).strip()

    async def run_structured(  # type: ignore[override]
            self,
            query: str,
            *,
            system_prompt: str,
            schema: Type[TModel],
            session_id: Optional[str] = None,
            trace_id: Optional[str] = None,
            langfuse_trace_id: Optional[str] = None,
            parent_span_id: Optional[str] = None,
            tags: Optional[list[str]] = None,
            metadata: Optional[dict[str, Any]] = None,
            model_name: Optional[str] = None,
    ) -> Optional[TModel]:
        """Run a single LLM call with structured (pydantic schema) output.

        Behaves like :meth:`run` (including ``model_name`` override) but wraps
        the LLM with ``with_structured_output`` and returns a parsed pydantic
        instance. Returns ``None`` on any failure (LLM error, empty output,
        JSON parse failure) so callers can fall back.
        """
        ctx: dict[str, Any] = {
            "__fast_task_system_prompt": system_prompt,
            "__fast_task_schema": schema,
        }
        if model_name and model_name.strip():
            ctx["__fast_task_model_name"] = model_name.strip()
        if tags:
            ctx["langfuse_extra_tags"] = list(tags)
        if metadata:
            for k, v in metadata.items():
                if k not in ctx:
                    ctx[k] = v

        try:
            result = await super().run(
                query=query,
                context=ctx,
                session_id=session_id,
                trace_id=trace_id,
                langfuse_trace_id=langfuse_trace_id,
                parent_span_id=parent_span_id,
            )
        except Exception as e:
            logger.warning("FastTaskAgent.run_structured failed: %s", e)
            return None

        text = extract_last_message_text(result).strip()
        if not text:
            return None
        try:
            return schema.model_validate_json(text)
        except Exception as e:
            logger.warning(
                "FastTaskAgent.run_structured: failed to parse %s: %s",
                schema.__name__, e,
            )
            return None
