"""Shared helpers for dry-run endpoints (agent + inspection).

Extracted so the inspection route no longer imports run_routes' private
helpers across modules. These operate purely on a LangGraph ainvoke() result
dict (state with "messages") and are used to build dry-run responses.
"""

from __future__ import annotations


def answer_from_run_result(result: dict) -> str:
    """Extract assistant answer text from graph.ainvoke() state (messages)."""
    messages = result.get("messages") or []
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
        return "".join(parts)
    return str(content) if content else ""


def extract_tool_calls(result: dict) -> list[dict]:
    """Pull the tool-call sequence from the run result messages (for verify)."""
    calls: list[dict] = []
    for msg in result.get("messages") or []:
        tool_calls = getattr(msg, "tool_calls", None)
        if not tool_calls and isinstance(msg, dict):
            tool_calls = msg.get("tool_calls")
        for tc in tool_calls or []:
            name = tc.get("name") if isinstance(tc, dict) else getattr(tc, "name", None)
            args = tc.get("args") if isinstance(tc, dict) else getattr(tc, "args", None)
            if name:
                calls.append({"name": name, "args": args or {}})
    return calls
