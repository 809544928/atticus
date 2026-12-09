"""Base agent: common run/stream logic (request_context, config, astream_events loop).

Subclasses implement _get_graph(); optionally override _get_trace_name, _get_trace_tags,
_stream_event_to_yields (e.g. coordinator adds subagent_start/end for task tool).
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import Any, AsyncIterator, Optional

from atticus.infra.observability import get_langfuse_config
from atticus.infra.request_context import (
    build_request_context,
    reset_request_context,
    set_request_context,
)

logger = logging.getLogger(__name__)


def _summarize_tool_input(tool_name: str, tool_input: dict) -> str:
    if not tool_input:
        return ""
    for v in tool_input.values():
        if isinstance(v, str) and v:
            return v[:100]
    return ""


_HEX_CHARS = frozenset("0123456789abcdef")


def _is_valid_langfuse_trace_id(trace_id: Optional[str]) -> bool:
    """Return True when ``trace_id`` satisfies the Langfuse / OTel TraceId
    contract (exactly 32 lowercase hex chars == 16 bytes).

    Used by ``_build_config`` to decide whether the business ``trace_id``
    can be reused as the Langfuse trace id. When False we leave
    ``langfuse_trace_id=None`` and let the CallbackHandler generate its
    own, preserving backwards-compat with any non-hex legacy identifiers.
    """
    if not trace_id or len(trace_id) != 32:
        return False
    return all(ch in _HEX_CHARS for ch in trace_id)


class BaseAgent(ABC):
    """Base for all agents: shared run/stream structure and event loop."""

    name: str = "base"
    description: str = ""
    endpoint_name: str | None = None

    def get_name(self) -> str:
        return self.name

    def get_endpoint_name(self) -> str:
        return self.endpoint_name

    @abstractmethod
    async def _get_graph(
        self,
        *,
        query: str,
        agent_name: Optional[str] = None,
        context: Optional[dict[str, Any]] = None,
        user_id: Optional[str] = None,
        session_id: Optional[str] = None,
        trace_id: Optional[str] = None,
        model_name: Optional[str] = None,
        pool_name: Optional[str] = None,
    ) -> Any:
        """Return the LangGraph graph for this request (invoke/stream)."""
        ...

    def _get_trace_name(self, for_stream: bool) -> str:
        """Langfuse trace name (override per agent)."""
        return f"{self.name}_stream" if for_stream else self.name

    def _get_trace_tags(self, for_stream: bool, agentName: Optional[str]) -> list[str]:
        """Langfuse tags (override per agent).

        Only genuinely distinguishing *business* dimensions go here:
        - ``agentName``: the business-configured agent name (e.g. ``default``)
        - ``source``: request entry point (injected later in ``_build_config``)
        - ``langfuse_extra_tags``: caller-supplied extras

        Intentionally excluded:
        - ``self.name`` — duplicates the trace *name* field
        - ``stream`` flag — already encoded in the trace name suffix
        """
        tags: list[str] = []
        if agentName:
            tags.append(agentName)
        return tags

    def _build_config(
        self,
        request_ctx: Any,
        *,
        user_id: Optional[str] = None,
        session_id: Optional[str] = None,
        trace_id: Optional[str] = None,
        agent_name: Optional[str] = None,
        for_stream: bool = False,
        langfuse_trace_id: Optional[str] = None,
        parent_span_id: Optional[str] = None,
        langfuse_out: Optional[dict] = None,
    ) -> dict[str, Any]:
        """Build LangGraph config (configurable, recursion_limit, Langfuse)."""
        metadata = {"agent_name": agent_name} if agent_name else {}
        if trace_id:
            metadata["trace_id"] = trace_id
        tags = self._get_trace_tags(for_stream, agent_name)
        ctx = getattr(request_ctx, "context", None) or {}
        source = ctx.get("source")
        if isinstance(source, str) and source and source not in tags:
            tags.append(source)
        extra_tags = ctx.get("langfuse_extra_tags")
        if isinstance(extra_tags, list):
            tags = tags + [t for t in extra_tags if t and t not in tags]
        # When the caller did not pre-bind a Langfuse trace id, try to reuse
        # the business ``trace_id`` as-is. Since ``generate_trace_id`` now
        # emits 32-char lowercase hex (Langfuse/OTel TraceId format), both
        # IDs line up 1:1 without any mapping table — keeping MongoDB,
        # InfluxDB ``langfuse_traces`` and the Langfuse UI on the same key.
        effective_lf_trace_id = langfuse_trace_id
        if not effective_lf_trace_id and _is_valid_langfuse_trace_id(trace_id):
            effective_lf_trace_id = trace_id
        config = get_langfuse_config(
            trace_name=self._get_trace_name(for_stream),
            user_id=user_id,
            session_id=session_id,
            metadata=metadata or None,
            tags=tags,
            langfuse_trace_id=effective_lf_trace_id,
            parent_span_id=parent_span_id,
            out=langfuse_out,
        )
        config.setdefault("configurable", {})
        config["configurable"].setdefault("atticus_context", request_ctx.context)
        if session_id:
            config["configurable"]["thread_id"] = session_id
        config["configurable"].setdefault("checkpoint_ns", "")
        config["recursion_limit"] = 100
        return config

    def _stream_event_to_yields(
        self, event: dict[str, Any], state: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """Map one astream_events event to zero or more yield dicts.

        Uses a two-layer filtering strategy to prevent subagent LLM tokens
        from leaking into the coordinator's ``content_delta`` stream:

        1. **Tool count tracking** (``_active_tool_count``): counts nested
           ``on_tool_start`` / ``on_tool_end`` pairs.  An LLM call that
           begins while count == 0 is classified as a coordinator call.
        2. **Run-id allowlist** (``_coordinator_llm_runs``): when an
           ``on_chat_model_start`` fires at count 0 its ``run_id`` is
           recorded.  Subsequent ``on_chat_model_stream`` events are only
           converted to ``content_delta`` when their ``run_id`` appears in
           the allowlist, giving an exact per-invocation guarantee that is
           independent of event ordering.
        """
        event_type = event.get("event")
        out: list[dict[str, Any]] = []

        # -- LLM lifecycle: classify at start, filter at stream, clean up at end --

        if event_type == "on_chat_model_start":
            if state.get("_active_tool_count", 0) == 0:
                run_id = str(event.get("run_id", ""))
                if run_id:
                    state.setdefault("_coordinator_llm_runs", set()).add(run_id)

        elif event_type == "on_chat_model_stream":
            run_id = str(event.get("run_id", ""))
            if run_id not in state.get("_coordinator_llm_runs", set()):
                state["_suppressed_tokens"] = state.get("_suppressed_tokens", 0) + 1
                return out
            chunk = event.get("data", {}).get("chunk")
            if chunk:
                raw = getattr(chunk, "content", "")
                if raw:
                    if isinstance(raw, list):
                        parts = []
                        for c in raw:
                            if isinstance(c, str):
                                parts.append(c)
                            elif isinstance(c, dict) and "text" in c:
                                parts.append(c["text"])
                        token_text = "".join(parts)
                    else:
                        token_text = raw
                    if token_text:
                        out.append({"type": "content_delta", "content": token_text})

        elif event_type == "on_chat_model_end":
            run_id = str(event.get("run_id", ""))
            coordinator_runs: set = state.get("_coordinator_llm_runs", set())
            if run_id in coordinator_runs:
                output = event.get("data", {}).get("output", None)
                if output is not None:
                    content = getattr(output, "content", None)
                    if isinstance(content, list):
                        parts = []
                        for c in content:
                            if isinstance(c, str):
                                parts.append(c)
                            elif isinstance(c, dict) and "text" in c:
                                parts.append(c["text"])
                        content = "".join(parts)
                    if content and isinstance(content, str):
                        state["_last_coordinator_content"] = content
                        out.append({"type": "message", "content": content})
            coordinator_runs.discard(run_id)

        # -- Tool lifecycle: maintain depth counter --

        elif event_type == "on_tool_start":
            state["_active_tool_count"] = state.get("_active_tool_count", 0) + 1
            tool_name = event.get("name", "unknown")
            run_id = str(event.get("run_id", ""))
            tool_input = event.get("data", {}).get("input", {})
            out.append(
                {
                    "type": "tool_start",
                    "tool": tool_name,
                    "input_summary": _summarize_tool_input(tool_name, tool_input),
                    "run_id": run_id,
                    "parent_id": "",
                }
            )

        elif event_type == "on_tool_end":
            count = state.get("_active_tool_count", 0)
            if count <= 0:
                logger.warning(
                    "Unmatched on_tool_end event (no active tool) for tool %s",
                    event.get("name", "unknown"),
                )
            else:
                state["_active_tool_count"] = count - 1
            tool_name = event.get("name", "unknown")
            run_id = str(event.get("run_id", ""))
            tool_output = event.get("data", {}).get("output", "")
            if count <= 1:
                suppressed = state.pop("_suppressed_tokens", 0)
                if suppressed:
                    logger.debug(
                        "Suppressed %d nested LLM token(s) during tool %s execution",
                        suppressed,
                        tool_name,
                    )
            out.append(
                {
                    "type": "tool_end",
                    "tool": tool_name,
                    "result_preview": str(tool_output)[:200] if tool_output else "",
                    "run_id": run_id,
                }
            )

        # -- Graph completion --

        elif event_type == "on_chain_end":
            chain_name = event.get("name", "")
            if chain_name == "LangGraph":
                output = event.get("data", {}).get("output", {})
                messages = output.get("messages", [])
                final_text = ""
                normalized: list[dict[str, Any]] = []
                tool_calls_out: Any = None
                if messages:
                    last_msg = messages[-1]
                    final_text = getattr(last_msg, "content", "") or ""
                    tool_calls_out = getattr(last_msg, "tool_calls", None)
                    normalized = [
                        {
                            "content": getattr(m, "content", None) or "",
                            "role": getattr(m, "type", "unknown"),
                        }
                        for m in messages
                    ]

                if not final_text:
                    final_text = state.pop("_last_coordinator_content", "") or ""

                if final_text or normalized:
                    out.append(
                        {
                            "type": "message",
                            "content": final_text,
                            "tool_calls": tool_calls_out,
                            "messages": normalized,
                        }
                    )

        return out

    @staticmethod
    def _extract_fallback_from_state(state: dict[str, Any], accumulated_deltas: str = "") -> str:
        """Best-effort answer from in-memory stream state.

        Checks two sources in priority order:

        1. ``_last_coordinator_content`` — written by ``on_chat_model_end``
           when the provider populates ``output.content`` (non-streaming or
           providers that backfill the field).
        2. ``accumulated_deltas`` — coordinator ``content_delta`` tokens
           accumulated during the stream.  In streaming mode most providers
           leave ``on_chat_model_end.output.content`` empty, so this is
           often the only source of truth.
        """
        return (state.get("_last_coordinator_content") or "").strip() or accumulated_deltas.strip()

    @staticmethod
    async def _extract_fallback_from_graph(graph: Any, config: dict[str, Any]) -> str:
        """Fallback: read the graph's final checkpoint and extract ``messages[-1]``.

        When all coordinator tokens are suppressed (e.g. ``_active_tool_count``
        was non-zero for every LLM turn), neither ``_last_coordinator_content``
        nor ``content_delta`` accumulates any text.  The only remaining source
        is the graph's persisted state — equivalent to what ``agent.run()``
        returns via ``ainvoke``.
        """
        try:
            snapshot = await graph.aget_state(config)
            messages = (snapshot.values or {}).get("messages") or []
            if not messages:
                return ""
            last = messages[-1]
            content = getattr(last, "content", None)
            if content is None and isinstance(last, dict):
                content = last.get("content", "")
            if isinstance(content, list):
                parts = []
                for c in content:
                    if isinstance(c, str):
                        parts.append(c)
                    elif isinstance(c, dict) and "text" in c:
                        parts.append(c["text"])
                return "".join(parts).strip()
            return (str(content) if content else "").strip()
        except Exception:
            logger.debug("_extract_fallback_from_graph failed", exc_info=True)
            return ""

    @staticmethod
    def _build_user_content(query: str, image_urls: list[str] | None) -> str | list:
        """Build user message content supporting text-only, image-only, and mixed modes.

        - text only: returns plain string (no change to existing behaviour)
        - image only: returns list with image_url blocks
        - text + images: returns list with text block followed by image_url blocks
        """
        urls = image_urls or []
        if not urls:
            return query
        content: list = []
        if query:
            content.append({"type": "text", "text": query})
        for url in urls:
            content.append({"type": "image_url", "image_url": {"url": url}})
        logger.info(
            "Multimodal user content built: %d text block(s), %d image(s), total image data size ~%d KB",
            1 if query else 0,
            len(urls),
            sum(len(u) for u in urls) // 1024,
        )
        return content

    async def run(
        self,
        query: str,
        agent_name: Optional[str] = None,
        context: Optional[dict[str, Any]] = None,
        user_id: Optional[str] = None,
        session_id: Optional[str] = None,
        trace_id: Optional[str] = None,
        image_urls: Optional[list[str]] = None,
        model_name: Optional[str] = None,
        pool_name: Optional[str] = None,
        langfuse_trace_id: Optional[str] = None,
        parent_span_id: Optional[str] = None,
        langfuse_out: Optional[dict] = None,
    ) -> dict[str, Any]:
        """Run agent: request_ctx, get graph, build config, ainvoke."""
        graph = await self._get_graph(
            query=query,
            agent_name=agent_name,
            context=context,
            user_id=user_id,
            session_id=session_id,
            trace_id=trace_id,
            model_name=model_name,
            pool_name=pool_name,
        )
        request_ctx = build_request_context(
            session_id=session_id,
            trace_id=trace_id,
            agent_name=agent_name,
            user_id=user_id,
            context=context,
        )
        token = set_request_context(request_ctx)
        try:
            safe_query = (query or "").strip()
            user_content = self._build_user_content(safe_query, image_urls)
            input_messages = {
                "messages": [{"role": "user", "content": user_content}],
                "context": request_ctx.context,
            }
            config = self._build_config(
                request_ctx,
                user_id=user_id,
                session_id=session_id,
                trace_id=trace_id,
                agent_name=agent_name,
                for_stream=False,
                langfuse_trace_id=langfuse_trace_id,
                parent_span_id=parent_span_id,
                langfuse_out=langfuse_out,
            )
            return await graph.ainvoke(input_messages, config=config)
        finally:
            reset_request_context(token)

    async def stream(
        self,
        query: str,
        agent_name: Optional[str] = None,
        context: Optional[dict[str, Any]] = None,
        user_id: Optional[str] = None,
        session_id: Optional[str] = None,
        trace_id: Optional[str] = None,
        image_urls: Optional[list[str]] = None,
        model_name: Optional[str] = None,
        langfuse_trace_id: Optional[str] = None,
        parent_span_id: Optional[str] = None,
        langfuse_out: Optional[dict] = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Stream agent: request_ctx, get graph, build config, astream_events -> _stream_event_to_yields."""
        graph = await self._get_graph(
            query=query,
            agent_name=agent_name,
            context=context,
            user_id=user_id,
            session_id=session_id,
            trace_id=trace_id,
            model_name=model_name,
        )
        request_ctx = build_request_context(
            session_id=session_id,
            trace_id=trace_id,
            agent_name=agent_name,
            user_id=user_id,
            context=context,
        )
        token = set_request_context(request_ctx)
        try:
            safe_query = (query or "").strip()
            user_content = self._build_user_content(safe_query, image_urls)
            input_messages = {
                "messages": [{"role": "user", "content": user_content}],
                "context": request_ctx.context,
            }
            config = self._build_config(
                request_ctx,
                user_id=user_id,
                session_id=session_id,
                trace_id=trace_id,
                agent_name=agent_name,
                for_stream=True,
                langfuse_trace_id=langfuse_trace_id,
                parent_span_id=parent_span_id,
                langfuse_out=langfuse_out,
            )
            state: dict[str, Any] = {}
            has_message = False
            accumulated_deltas = ""
            async for event in graph.astream_events(input_messages, config=config, version="v2"):
                for item in self._stream_event_to_yields(event, state):
                    if item.get("type") == "message" and item.get("content"):
                        has_message = True
                    elif item.get("type") == "content_delta":
                        accumulated_deltas += item.get("content", "")
                    yield item

            if not has_message:
                fallback = self._extract_fallback_from_state(state, accumulated_deltas)
                fallback_source = "stream_state"
                if not fallback:
                    fallback = await self._extract_fallback_from_graph(graph, config)
                    fallback_source = "graph_checkpoint"
                if fallback:
                    logger.warning(
                        "stream: no message event yielded, using fallback "
                        "(trace_id=%s, source=%s, len=%d)",
                        trace_id,
                        fallback_source,
                        len(fallback),
                    )
                    yield {"type": "message", "content": fallback}
        finally:
            reset_request_context(token)
