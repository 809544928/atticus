from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any, Mapping

from jinja2 import Environment, FileSystemLoader, select_autoescape

from atticus.agents.prompt_template.config import EndpointPromptConfig
from atticus.agents.prompt_template.env_resolver import get_prompt_env

_TEMPLATE_ENV: Environment | None = None


def _token_truncate(value: Any, max_length: int, head: float = 0.7, tail: float = 0.2) -> str:
    """Truncate long text while preserving both the beginning and the end.

    This is a lightweight approximation of "token" truncation, operating on
    characters so it does not depend on any tokenizer runtime.
    """
    text = "" if value is None else str(value)
    if max_length <= 0 or len(text) <= max_length:
        return text

    # Ensure head + tail does not exceed 1.0
    span = max_length
    head = max(head, 0.0)
    tail = max(tail, 0.0)
    if head + tail > 0:
        scale = span / (head + tail)
        head_len = int(head * scale)
        tail_len = span - head_len
    else:
        head_len = span
        tail_len = 0

    if head_len + tail_len >= len(text):
        return text[:max_length]

    head_part = text[:head_len]
    tail_part = text[-tail_len:] if tail_len > 0 else ""
    return f"{head_part}\n\n[... truncated ...]\n\n{tail_part}"


def _get_env() -> Environment:
    global _TEMPLATE_ENV
    if _TEMPLATE_ENV is None:
        template_dir = Path(__file__).parent / "templates"
        _TEMPLATE_ENV = Environment(
            loader=FileSystemLoader(str(template_dir)),
            autoescape=select_autoescape(enabled_extensions=()),
            trim_blocks=True,
            lstrip_blocks=True,
        )
        # Register custom filters used by templates
        _TEMPLATE_ENV.filters["token_truncate"] = _token_truncate
    return _TEMPLATE_ENV


def build_system_prompt(
    config: EndpointPromptConfig,
    *,
    extra_vars: Mapping[str, Any] | None = None,
) -> str:
    """Render the unified prompt template into a system prompt string.

    This is the single entry point all agents should use in future.
    Concrete agents can inject any additional dynamic variables via extra_vars.

    Section skipping:
        Agents may pass ``extra_vars["skip_sections"]`` as an iterable of
        Conversation-Policy heading names (e.g. ``["范围判定"]``). The value is
        forwarded verbatim into the Jinja context, and templates gate the
        relevant paragraphs with ``{% if "<name>" not in _skip %}`` (see
        ``chat_agent.jinja2``). Skipping therefore happens **at render time**
        inside the template — there is no post-render string surgery — so a
        section left out never has to be re-parsed out of the finished prompt.
    """
    env = _get_env()
    template_name = getattr(config, "template_name", None) or "template.jinja2"
    template = env.get_template(template_name)

    data: dict[str, Any] = asdict(config)
    # Section 2: Env (version, region, infra_stack, observability_stack, deployment_platform)
    data.update(get_prompt_env())

    # Optional: extra dynamic variables provided by agent implementations
    # (including ``skip_sections``, consumed by templates via ``_skip``).
    if extra_vars:
        data.update(extra_vars)

    rendered = template.render(**data)

    return rendered


def build_subagent_system_prompt(
    template_name: str,
    tools: list[Any] | None = None,
    **extra: Any,
) -> str:
    """Render a subagent Jinja2 template into a system prompt string.

    Args:
        template_name: Filename of the template (e.g. "explore_subagent.jinja2").
        tools: List of tool objects; each will be normalized to name/description for the template.
        **extra: Additional variables to pass to the template.
    """
    env = _get_env()
    template = env.get_template(template_name)
    tool_specs = []
    if tools:
        for t in tools:
            tool_specs.append(
                {
                    "name": getattr(t, "name", "unknown"),
                    "description": getattr(t, "description", None) or "",
                }
            )
    return template.render(tools=tool_specs, **extra)
