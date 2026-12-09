"""LLM factory module - centralized LLM instance creation.

Supports multiple providers via config "provider" field:
- azure (default): apiUrl, apiKey, model, version (optional)
- openai: OpenAI-compatible API, apiUrl (base URL), apiKey, model
- anthropic: model, apiKey (or ANTHROPIC_API_KEY), apiUrl optional (direct API or proxy)

Fallback chain: when llm_fallback_chain is configured and enabled, all LLM
instances are wrapped with automatic model fallback on rate-limit / quota errors.
Non-primary chain entries are built on first use (no eager instantiation).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time as _time
from typing import Any, Optional

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatResult

from atticus.infra import model_router
from atticus.infra.config import dynamic_settings
from atticus.infra.metrics import model_routing as _routing_metrics

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Rate-limit / quota error detection
# ---------------------------------------------------------------------------


def _is_rate_limit_error(exc: Exception) -> bool:
    """Check if an exception indicates a rate-limit or quota-exceeded error.

    Covers OpenAI SDK (openai.RateLimitError), Anthropic SDK
    (anthropic.RateLimitError), and generic HTTP 429 / status-based errors
    that LangChain may wrap.
    """
    cls_name = type(exc).__name__

    if cls_name == "RateLimitError":
        return True

    status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
    if status == 429:
        return True

    # openai.APIStatusError / anthropic.APIStatusError with 429
    response = getattr(exc, "response", None)
    if response is not None:
        resp_status = getattr(response, "status_code", None) or getattr(response, "status", None)
        if resp_status == 429:
            return True

    msg = str(exc).lower()
    if "rate limit" in msg or "rate_limit" in msg or "quota" in msg or "429" in msg:
        return True

    cause = exc.__cause__
    if cause is not None and cause is not exc:
        return _is_rate_limit_error(cause)

    return False


def _normalize_message_content(msg: BaseMessage) -> BaseMessage:
    """Ensure message content is not None (AIMessage validation requires str or list)."""
    content = getattr(msg, "content", None)
    if content is not None:
        return msg
    copy_fn = getattr(msg, "model_copy", None) or getattr(msg, "copy", None)
    if copy_fn is not None:
        return copy_fn(update={"content": ""})
    if isinstance(msg, AIMessage):
        return AIMessage(
            content="", additional_kwargs=getattr(msg, "additional_kwargs", None) or {}
        )
    return msg


def _normalize_chat_result(result: ChatResult) -> ChatResult:
    """Ensure ChatResult messages have non-None content for Pydantic/LangSmith."""
    if not result.generations:
        return result
    normalized = [
        gen.model_copy(update={"message": _normalize_message_content(gen.message)})
        for gen in result.generations
    ]
    return ChatResult(generations=normalized, llm_output=result.llm_output)


def _parse_llm_config(config_str: Optional[str]) -> Optional[dict[str, Any]]:
    """Parse LLM config JSON string.

    Azure (default): apiUrl, apiKey, model; optional version.
    OpenAI-compatible: provider=openai, apiUrl, apiKey, model.
    Anthropic: model; apiKey or ANTHROPIC_API_KEY; apiUrl optional (else ANTHROPIC_BASE_URL).
    """
    if not config_str:
        return None
    try:
        config = json.loads(config_str)
        if not isinstance(config, dict):
            return None
        provider = (config.get("provider") or "azure").lower()
        if provider == "anthropic":
            if not config.get("model"):
                logger.warning("LLM config (anthropic) missing model")
                return None
            api_key = (
                config.get("apiKey") or config.get("api_key") or os.environ.get("ANTHROPIC_API_KEY")
            )
            if not api_key:
                logger.warning("LLM config (anthropic) missing apiKey and ANTHROPIC_API_KEY")
                return None
            return {**config, "apiKey": api_key}
        if provider == "openai":
            if not config.get("apiUrl") or not config.get("apiKey") or not config.get("model"):
                logger.warning(
                    "LLM config (openai) missing required fields (apiUrl, apiKey, model)"
                )
                return None
            return config
        # azure (default)
        if not config.get("apiUrl") or not config.get("apiKey") or not config.get("model"):
            logger.warning("LLM config (azure) missing required fields (apiUrl, apiKey, model)")
            return None
        return config
    except (json.JSONDecodeError, TypeError) as e:
        logger.error("Failed to parse LLM config JSON: %s", e)
        return None


class _NormalizingBinding:
    """Wraps bind_tools() result: invoke/ainvoke normalize message content."""

    def __init__(self, bound: Any) -> None:
        self.bound = bound

    def invoke(self, input: Any, config: Optional[Any] = None, **kwargs: Any) -> BaseMessage:
        return _normalize_message_content(self.bound.invoke(input, config=config, **kwargs))

    async def ainvoke(self, input: Any, config: Optional[Any] = None, **kwargs: Any) -> BaseMessage:
        return _normalize_message_content(await self.bound.ainvoke(input, config=config, **kwargs))

    def __getattr__(self, name: str) -> Any:
        return getattr(self.bound, name)


class _LLMContentNormalizer:
    """Thin wrapper that normalizes content without subclassing BaseChatModel."""

    def __init__(self, inner: BaseChatModel) -> None:
        self.inner = inner

    def bind_tools(self, tools: Any, **kwargs: Any) -> _NormalizingBinding:
        return _NormalizingBinding(self.inner.bind_tools(tools, **kwargs))

    def invoke(self, input: Any, config: Optional[Any] = None, **kwargs: Any) -> BaseMessage:
        return _normalize_message_content(self.inner.invoke(input, config=config, **kwargs))

    async def ainvoke(self, input: Any, config: Optional[Any] = None, **kwargs: Any) -> BaseMessage:
        return _normalize_message_content(await self.inner.ainvoke(input, config=config, **kwargs))

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


def _create_llm_from_config(config: dict[str, Any]) -> BaseChatModel:
    """Create LLM instance from parsed config dict. Dispatches by provider."""
    provider = (config.get("provider") or "azure").lower()
    if provider == "anthropic":
        raw = _create_anthropic_llm(config)
    elif provider == "openai":
        raw = _create_openai_llm(config)
    else:
        raw = _create_azure_llm(config)
    return _LLMContentNormalizer(inner=raw)


# ---------------------------------------------------------------------------
# Thinking/Reasoning effort configuration
# ---------------------------------------------------------------------------

# Claude 4.5 (fixed budget) - maps effort level to budget_tokens
# Source: https://platform.claude.com/docs/en/build-with-claude/extended-thinking
CLAUDE_45_BUDGET_MAP = {
    "low": 4000,
    "medium": 10000,
    "high": 32000,
}


def _is_gpt5_model(model: str) -> bool:
    """Check if model is a GPT-5.x reasoning model that supports reasoning_effort."""
    model_lower = model.lower()
    return model_lower.startswith("gpt-5") or model_lower.startswith("gpt5")


def _is_claude_46_model(model: str) -> bool:
    """Check if model is Claude 4.6+ that supports adaptive thinking with effort parameter."""
    model_lower = model.lower()
    # Claude 4.6 models: claude-opus-4-6, claude-sonnet-4-6, claude-mythos-preview
    return "4-6" in model_lower or "4.6" in model_lower or "mythos" in model_lower


def _create_azure_llm(config: dict[str, Any]) -> BaseChatModel:
    from langchain_openai import AzureChatOpenAI

    api_url = config["apiUrl"]
    api_key = config["apiKey"]
    model = config["model"]
    version = config.get("version", "2025-03-01-preview")

    kwargs: dict[str, Any] = {
        "azure_deployment": model,
        "azure_endpoint": api_url,
        "api_key": api_key,
        "api_version": version,
        "max_retries": 3,
    }

    if _is_gpt5_model(model):
        thinking_effort = config.get("thinking_effort", "low")
        if thinking_effort and thinking_effort != "off":
            kwargs["model_kwargs"] = {"reasoning_effort": thinking_effort}
            logger.info(
                "Creating Azure OpenAI LLM (model: %s, endpoint: %s, thinking_effort: %s)",
                model,
                api_url,
                thinking_effort,
            )
        else:
            logger.info("Creating Azure OpenAI LLM (model: %s, endpoint: %s)", model, api_url)
    else:
        logger.info("Creating Azure OpenAI LLM (model: %s, endpoint: %s)", model, api_url)

    return AzureChatOpenAI(**kwargs)


def _is_deepseek_model(model: str) -> bool:
    """Check if the model name indicates a DeepSeek model."""
    return "deepseek" in model.lower()


def _create_openai_llm(config: dict[str, Any]) -> BaseChatModel:
    """Create an OpenAI-compatible LLM from a custom base URL.

    For DeepSeek models, streaming is disabled to work around a LangChain bug
    where SSE chunk fragmentation causes tool call names/args to be lost
    during streaming assembly (langchain-ai/langchain#35514).
    LangGraph's astream_events() still works — it falls back to ainvoke()
    internally and emits the complete response as a single event.
    """
    from langchain_openai import ChatOpenAI

    api_url = config["apiUrl"].rstrip("/")
    api_key = config["apiKey"]
    model = config["model"]

    disable_streaming = _is_deepseek_model(model)
    if disable_streaming:
        logger.info(
            "Creating OpenAI-compatible LLM (model: %s, base_url: %s, streaming=False — DeepSeek tool-call workaround)",
            model,
            api_url,
        )
    else:
        logger.info("Creating OpenAI-compatible LLM (model: %s, base_url: %s)", model, api_url)

    kwargs: dict[str, Any] = {
        "model": model,
        "api_key": api_key,
        "base_url": api_url,
        "max_retries": 3,
    }
    if disable_streaming:
        kwargs["streaming"] = False
        kwargs["disable_streaming"] = True

    if _is_gpt5_model(model):
        kwargs["use_responses_api"] = True
        thinking_effort = config.get("thinking_effort", "low")
        if thinking_effort and thinking_effort != "off":
            kwargs["reasoning"] = {"effort": thinking_effort}
        logger.info(
            "Creating OpenAI-compatible LLM (model: %s, base_url: %s, thinking_effort: %s, responses_api: true)",
            model,
            api_url,
            thinking_effort if thinking_effort and thinking_effort != "off" else "off",
        )

    return ChatOpenAI(**kwargs)


class _ContentNormalizingChatAnthropic:
    """Normalize ChatResult so AIMessage.content is never None."""

    def _generate(self, *args: Any, **kwargs: Any) -> ChatResult:
        result = super()._generate(*args, **kwargs)  # type: ignore[misc]
        return _normalize_chat_result(result)

    async def _agenerate(self, *args: Any, **kwargs: Any) -> ChatResult:
        result = await super()._agenerate(*args, **kwargs)  # type: ignore[misc]
        return _normalize_chat_result(result)


def _create_anthropic_llm(config: dict[str, Any]) -> BaseChatModel:
    """Create Anthropic LLM (direct API or via proxy base_url)."""
    from langchain_anthropic import ChatAnthropic

    model = config["model"]
    api_key = config.get("apiKey") or os.environ.get("ANTHROPIC_API_KEY")
    kwargs: dict[str, Any] = {"model": model, "api_key": api_key, "max_retries": 3}
    api_url = config.get("apiUrl") or config.get("api_url") or os.environ.get("ANTHROPIC_BASE_URL")
    if api_url:
        kwargs["base_url"] = api_url.rstrip("/")

    # Add thinking_effort support for Claude models
    # Source: https://platform.claude.com/docs/en/build-with-claude/adaptive-thinking
    # Default: "medium" for Claude 4.6+, no default for Claude 4.5
    thinking_effort = config.get("thinking_effort")
    if _is_claude_46_model(model):
        # Claude 4.6+: Use effort parameter (adaptive thinking)
        effort = thinking_effort if thinking_effort else "medium"  # default to medium
        if effort != "off":
            kwargs["effort"] = effort
            logger.info(
                "Creating Anthropic LLM (model: %s, effort: %s)",
                model,
                effort,
            )
        else:
            logger.info("Creating Anthropic LLM (model: %s)", model)
    elif thinking_effort and thinking_effort != "off":
        # Claude 4.5 and earlier: Use fixed budget_tokens (no default)
        budget = CLAUDE_45_BUDGET_MAP.get(thinking_effort, 10000)
        kwargs["thinking"] = {"type": "enabled", "budget_tokens": budget}
        logger.info(
            "Creating Anthropic LLM (model: %s, thinking_budget: %d)",
            model,
            budget,
        )
    else:
        logger.info("Creating Anthropic LLM (model: %s)", model)

    # Subclass so callbacks/LangSmith also see normalized messages.
    class _AnthropicWithNormalizedContent(_ContentNormalizingChatAnthropic, ChatAnthropic):
        pass

    return _AnthropicWithNormalizedContent(**kwargs)


def create_llm() -> BaseChatModel:
    """Create primary LLM instance from llm_config.

    Returns:
        Configured LLM instance (wrapped with fallback chain if enabled)

    Raises:
        ValueError: If llm_config is not configured or invalid
    """
    config_str = getattr(dynamic_settings, "llm_config", None)
    config = _parse_llm_config(config_str)

    if not config:
        raise ValueError(
            "llm_config not configured. Expected JSON: "
            '{"provider": "azure|openai|anthropic", "apiUrl": "...", '
            '"apiKey": "...", "model": "...", "version": "..."}'
        )

    llm = _create_llm_from_config(config)
    return _wrap_with_fallback(llm, primary_label=config.get("model", "llm_config"))


def create_llm_for_agent(agent_name: str) -> BaseChatModel:
    """Create LLM for a named agent.

    Lookup order:
    agent_model_routing[agent_name] -> agent_model_routing.default ->
    legacy agent_llm_config[agent_name] -> legacy agent_llm_config.default ->
    create_llm().

    Args:
        agent_name: Agent identifier, e.g. "sop-executor", "sop_executor", "coordinator".

    Returns:
        Configured LLM instance.
    """
    routed_model = _resolve_agent_model_name(agent_name)
    if routed_model:
        config = _get_llm_model_config_by_name(routed_model)
        if config:
            logger.debug(
                "Using agent_model_routing for agent %s (model key: %s)",
                agent_name,
                routed_model,
            )
            llm = _create_llm_from_config(config)
            return _wrap_with_fallback(llm, primary_label=routed_model)
        logger.warning(
            "agent_model_routing for agent %s points to unknown/invalid model '%s'; "
            "falling back to legacy config",
            agent_name,
            routed_model,
        )

    config_str = getattr(dynamic_settings, "agent_llm_config", None)
    if not config_str:
        return create_llm()
    try:
        mapping = json.loads(config_str)
        if not isinstance(mapping, dict):
            return create_llm()
        raw = mapping.get(agent_name) if isinstance(mapping.get(agent_name), dict) else None
        if raw is None and "default" in mapping and isinstance(mapping["default"], dict):
            raw = mapping["default"]
    except json.JSONDecodeError as e:
        logger.warning("agent_llm_config JSON parse error: %s, using default llm", e)
        return create_llm()
    config = _parse_llm_config(json.dumps(raw)) if raw else None
    if config:
        logger.debug(
            "Using agent_llm_config for agent %s (model: %s)", agent_name, config.get("model")
        )
        llm = _create_llm_from_config(config)
        return _wrap_with_fallback(llm, primary_label=config.get("model", agent_name))
    return create_llm()


def _resolve_agent_model_name(agent_name: str) -> Optional[str]:
    """Resolve agent name to an llm_model_config key from agent_model_routing."""
    config_str = getattr(dynamic_settings, "agent_model_routing", None)
    if not isinstance(config_str, str) or not config_str.strip():
        return None
    try:
        mapping = json.loads(config_str)
    except json.JSONDecodeError as e:
        logger.warning("agent_model_routing JSON parse error: %s, using legacy llm routing", e)
        return None
    if not isinstance(mapping, dict):
        return None

    raw = mapping.get(agent_name)
    if not isinstance(raw, str) or not raw.strip():
        raw = mapping.get("default")
    return raw.strip() if isinstance(raw, str) and raw.strip() else None


def _get_llm_model_config_by_name(model_name: str) -> Optional[dict[str, Any]]:
    """Load and validate a model config from llm_model_config by model key."""
    config_str = getattr(dynamic_settings, "llm_model_config", None)
    if not isinstance(config_str, str) or not config_str.strip():
        return None
    try:
        mapping = json.loads(config_str)
    except json.JSONDecodeError:
        logger.warning("llm_model_config JSON parse error")
        return None
    if not isinstance(mapping, dict) or model_name not in mapping:
        return None
    raw = mapping[model_name]
    if not isinstance(raw, dict):
        return None
    return _parse_llm_config(json.dumps(raw))


def create_llm_with_model(
    model_name: Optional[str],
    fallback_agent_name: str,
    *,
    pool_name: Optional[str] = None,
) -> BaseChatModel:
    """Create LLM by model name from llm_model_config, with fallback.

    Lookup order when model_name is provided:
    llm_model_config[model_name] -> raise ValueError if not found.

    When model_name is None/empty, falls back to create_llm_for_agent(fallback_agent_name).

    Args:
        model_name: Model name to look up in llm_model_config (e.g. "gpt-4o").
                    This is the already-decided primary model (alert: picked at
                    entry; inspection: chosen by the user). None means use the
                    default agent-based model selection.
        fallback_agent_name: Agent identifier for default model selection.
        pool_name: Name of a multi-vendor pool (``llm_model_pools``). The primary
                    is always ``model_name``; the pool is only consulted (lazily,
                    via ``model_router.pick``) when the primary call fails — so
                    whether ``model_name`` is itself in the pool is irrelevant.

    Returns:
        Configured LLM instance.

    Raises:
        ValueError: If model_name is given but not found in llm_model_config.
    """
    if not model_name:
        return create_llm_for_agent(fallback_agent_name)

    config_str = getattr(dynamic_settings, "llm_model_config", None)
    if not config_str:
        raise ValueError(f"model '{model_name}' requested but llm_model_config is not configured")
    try:
        mapping = json.loads(config_str)
    except json.JSONDecodeError as e:
        raise ValueError(f"llm_model_config JSON parse error: {e}") from e

    if not isinstance(mapping, dict) or model_name not in mapping:
        available = list(mapping.keys()) if isinstance(mapping, dict) else []
        raise ValueError(
            f"model '{model_name}' not found in llm_model_config. Available models: {available}"
        )

    raw = mapping[model_name]
    if not isinstance(raw, dict):
        raise ValueError(f"llm_model_config['{model_name}'] is not a valid config dict")

    config = _parse_llm_config(json.dumps(raw))
    if not config:
        raise ValueError(f"llm_model_config['{model_name}'] has invalid/incomplete config")

    logger.info(
        "Using llm_model_config model '%s' (provider model: %s)", model_name, config.get("model")
    )
    llm = _create_llm_from_config(config)
    return _wrap_with_fallback(llm, primary_label=model_name, pool_name=pool_name)


def create_subagent_llm(*, fast: bool = False) -> Optional[BaseChatModel]:
    """Create LLM for subagents.

    Args:
        fast: If True, use llm_fast_model for a faster/cheaper model.
              If False, return None to inherit coordinator's model.

    Returns:
        LLM instance or None (to inherit coordinator's model)
    """
    if not fast:
        return None

    model_name = getattr(dynamic_settings, "llm_fast_model", None)
    if not isinstance(model_name, str) or not model_name.strip():
        logger.warning("fast=True but llm_fast_model not configured, using default model")
        return None
    model_name = model_name.strip()

    config = _get_llm_model_config_by_name(model_name)
    if not config:
        logger.warning(
            "fast=True but llm_fast_model '%s' is not found or invalid in llm_model_config, "
            "using default model",
            model_name,
        )
        return None

    logger.info("Creating fast LLM for subagent (model key: %s)", model_name)
    llm = _create_llm_from_config(config)
    fast_chain = _get_fast_fallback_chain_config()
    return _wrap_with_fallback(llm, primary_label=model_name, fallback_chain_config=fast_chain)


def create_subagent_llm_by_name(model_name: Optional[str]) -> Optional[BaseChatModel]:
    """按 ``llm_model_config`` 中的 key 构造 subagent LLM；为空或找不到时回退到 ``llm_fast_model``。

    fallback chain 复用 ``llm_fast_fallback_chain``，与 ``create_subagent_llm`` 一致。
    """
    if isinstance(model_name, str) and model_name.strip():
        name = model_name.strip()
        config = _get_llm_model_config_by_name(name)
        if config:
            logger.info("Creating subagent LLM by name (model key: %s)", name)
            llm = _create_llm_from_config(config)
            return _wrap_with_fallback(
                llm,
                primary_label=name,
                fallback_chain_config=_get_fast_fallback_chain_config(),
            )
        logger.warning(
            "create_subagent_llm_by_name: model '%s' not in llm_model_config, "
            "fallback to llm_fast_model",
            name,
        )
    return create_subagent_llm(fast=True)


# ---------------------------------------------------------------------------
# Fallback chain: automatic model switching on rate-limit errors
# ---------------------------------------------------------------------------

# Process-level cooldown: model_label -> expiry time (monotonic seconds).
# When a model hits rate-limit, skip it for _COOLDOWN_SECONDS to avoid
# repeated 429 round-trips within the same or concurrent agent executions.
_model_cooldown: dict[str, float] = {}
_COOLDOWN_SECONDS = 60


def _is_cooled_down(label: str) -> bool:
    expiry = _model_cooldown.get(label)
    if expiry is None:
        return False
    if _time.monotonic() >= expiry:
        _model_cooldown.pop(label, None)
        return False
    return True


def _set_cooldown(label: str) -> None:
    _model_cooldown[label] = _time.monotonic() + _COOLDOWN_SECONDS
    logger.info("Cooldown: %s rate-limited, skipping for %ds", label, _COOLDOWN_SECONDS)


# ---------------------------------------------------------------------------
# Error classification + per-call accounting (shared by static chain & pool)
# ---------------------------------------------------------------------------


def _is_retryable_error(exc: Exception) -> bool:
    """Transient transport failure worth a vendor switch (5xx / timeout / conn).

    These surface only after the SDK's own ``max_retries`` exhausts. 429 is
    handled separately by ``_is_rate_limit_error`` and must be checked first;
    anything not recognized here is treated as non-retryable (auth/400/404…).
    """
    name = type(exc).__name__.lower()
    if "timeout" in name or "connect" in name:
        return True
    if any(k in name for k in ("internalservererror", "serviceunavailable", "apierror")):
        return True
    status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
    if isinstance(status, int) and status >= 500:
        return True
    response = getattr(exc, "response", None)
    if response is not None:
        rs = getattr(response, "status_code", None) or getattr(response, "status", None)
        if isinstance(rs, int) and rs >= 500:
            return True
    msg = str(exc).lower()
    if "timeout" in msg or "timed out" in msg or "connection error" in msg:
        return True
    cause = exc.__cause__
    if cause is not None and cause is not exc:
        return _is_retryable_error(cause)
    return False


def _classify_call_outcome(exc: Exception) -> str:
    """``reject`` (429) | ``retryable`` (5xx/timeout) | ``fatal`` (raise, don't record)."""
    if _is_rate_limit_error(exc):
        return "reject"
    if _is_retryable_error(exc):
        return "retryable"
    return "fatal"


async def _record_and_emit(label: str, exc: Optional[Exception], latency_ms: float) -> str:
    """Record one call's outcome to Redis + InfluxDB. Returns the outcome class.

    Applies to every call that reaches ``_LazyFallbackChatModel`` (not just pool
    routing): ``success`` lifts health; ``reject`` (429) freezes the group but
    does NOT lower health; ``retryable`` lowers health; ``fatal`` records
    nothing. Freezing is group-scoped — same capacity group rises/falls together
    regardless of which scenario triggered it. Never raises.
    """
    params = model_router.load_params()
    group = model_router.group_of(label)
    if exc is None:
        await model_router.record_success(label, params)
        try:
            health: Optional[float] = await model_router.health_of(label, params)
        except Exception:
            logger.debug("health_of %s failed", label, exc_info=True)
            health = None
        _routing_metrics.emit(
            model=label,
            capacity_group=group,
            outcome="success",
            latency_ms=latency_ms,
            health=health,
        )
        return "success"
    outcome = _classify_call_outcome(exc)
    if outcome == "reject":
        await model_router.record_reject(label, params)
        _routing_metrics.emit(
            model=label, capacity_group=group, outcome="reject", latency_ms=latency_ms
        )
    elif outcome == "retryable":
        await model_router.record_failure(label, params)
        _routing_metrics.emit(
            model=label, capacity_group=group, outcome="failure", latency_ms=latency_ms
        )
    return outcome


# ---------------------------------------------------------------------------
# Shared select/fallback loops (one per sync/async/pool; wrappers just pass
# label-resolver + call lambdas — no per-wrapper duplication)
# ---------------------------------------------------------------------------


def _run_fallback_sync(labels: list[str], get_target: Any, call_target: Any, empty_msg: str) -> Any:
    """Static 429-fallback loop (sync). Only rate-limit errors fall back.

    Sync cannot await Redis, so no accounting and no pool routing here — the
    pool is only consulted on the async path.
    """
    last_exc: Exception | None = None
    for pos, label in enumerate(labels):
        target = get_target(label)
        if target is None:
            continue
        try:
            return call_target(target)
        except Exception as e:
            if not _is_rate_limit_error(e):
                raise
            _set_cooldown(label)
            if pos == len(labels) - 1:
                raise
            last_exc = e
            logger.warning("Fallback: %s rate-limited, trying %s", label, labels[pos + 1])
    if last_exc is not None:
        raise last_exc
    raise RuntimeError(empty_msg)


async def _next_fallback_label(
    pool: Optional[list[str]],
    static_labels: list[str],
    tried: set[str],
    params: Any,
) -> Optional[str]:
    """Next fallback candidate: ``router.pick`` over the pool, else static order."""
    if pool is not None:
        return await model_router.pick(pool, tried, params)
    for lb in static_labels:
        if lb not in tried and not _is_cooled_down(lb):
            return lb
    return None


async def _primary_usable(primary_label: str, pool: Optional[list[str]], params: Any) -> bool:
    """Whether the primary should be tried first this call.

    ``False`` only when it is already known-limited — its capacity group is
    frozen (pool mode) or it is in process-local cooldown (static mode) — so we
    skip the doomed first attempt. Fail-open: any error → treat as usable.
    """
    try:
        if pool is not None:
            return not await model_router.is_frozen(model_router.group_of(primary_label), params)
        return not _is_cooled_down(primary_label)
    except Exception:
        return True


async def _arun_fallback(
    primary_label: str,
    static_labels: list[str],
    pool_name: Optional[str],
    get_target: Any,
    acall_target: Any,
    empty_msg: str,
) -> Any:
    """Async loop: try the primary, then fall back on 429/5xx/timeout.

    Every hop is recorded (health/freeze + metrics). ``fatal`` errors raise.
    The primary (``model_name``, already decided upstream) is tried first unless
    it is already known-limited (frozen group / cooldown), in which case it is
    skipped up-front and auto-resumed once it recovers; it may not be a pool
    member. Next-candidate selection: ``pool_name`` → ``model_router.pick``
    (skips frozen/unhealthy, excludes already-tried); otherwise the static chain
    order (process-local cooldown applied on 429).
    """
    params = model_router.load_params()
    pool = model_router.get_pool(pool_name) if pool_name else None
    tried: set[str] = set()
    last_exc: Exception | None = None
    # Prefer the decided primary, but skip it up-front when already frozen (pool)
    # / cooled-down (static): a known-limited model would just burn a guaranteed
    # 429 round-trip. It auto-returns once the freeze/cooldown expires.
    hops = 0
    max_hops = max(1, params.max_fallback_hops)
    if await _primary_usable(primary_label, pool, params):
        label: Optional[str] = primary_label
    else:
        tried.add(primary_label)
        label = await _next_fallback_label(pool, static_labels, tried, params)
    while label is not None:
        target = get_target(label)
        if target is None:
            tried.add(label)
            label = await _next_fallback_label(pool, static_labels, tried, params)
            continue
        hops += 1
        t0 = _time.monotonic()
        try:
            result = await acall_target(target)
        except Exception as e:
            outcome = await _record_and_emit(label, e, (_time.monotonic() - t0) * 1000.0)
            if outcome == "fatal":
                raise
            if pool is None and outcome == "reject":
                _set_cooldown(label)
            tried.add(label)
            last_exc = e
            if hops >= max_hops:
                break
            nxt = await _next_fallback_label(pool, static_labels, tried, params)
            if nxt is not None:
                logger.warning("Fallback: %s -> %s, trying %s", label, outcome, nxt)
            label = nxt
        else:
            await _record_and_emit(label, None, (_time.monotonic() - t0) * 1000.0)
            return result
    if last_exc is not None:
        raise last_exc
    raise RuntimeError(empty_msg)


class _LazyFallbackChatModel:
    """Primary is always ready; fallback tiers load on first use.

    The primary (``primary_label`` = the model decided upstream) is tried first
    unless already known-limited (frozen/cooled), in which case it is skipped and
    auto-resumed once it recovers. On the async path every call is recorded
    (health/freeze + metrics); on failure the fallback candidate comes from
    ``pool_name`` (``router.pick``, lazily resolved) when set, else the static
    ``fallback_names`` chain. Sync calls keep the static-chain-only behavior with
    no accounting.
    """

    def __init__(
        self,
        primary: Any,
        primary_label: str,
        fallback_names: list[str],
        pool_name: Optional[str] = None,
    ) -> None:
        self._primary = primary
        self._primary_label = primary_label
        self._fallback_names = fallback_names
        self._labels: list[str] = [primary_label] + fallback_names
        self._fallback_models: dict[str, Any] = {}
        self._lock = threading.Lock()
        self._pool_name = pool_name

    def _ordered_active_labels(self) -> list[str]:
        active = [lb for lb in self._labels if not _is_cooled_down(lb)]
        return active if active else [self._labels[-1]]

    def _get_model_for_label(self, label: str) -> Any | None:
        if label == self._primary_label:
            return self._primary
        with self._lock:
            if label in self._fallback_models:
                return self._fallback_models[label]
        built = _build_fallback_model_by_name(label)
        if built is None:
            logger.warning("Fallback model '%s' could not be built, skipping", label)
            return None
        with self._lock:
            if label in self._fallback_models:
                return self._fallback_models[label]
            self._fallback_models[label] = built
            return built

    def bind_tools(self, tools: Any, **kwargs: Any) -> "_LazyFallbackBinding":
        return _LazyFallbackBinding(self, tools, **kwargs)

    def with_structured_output(self, schema: Any, **kwargs: Any) -> "_LazyFallbackStructuredOutput":
        return _LazyFallbackStructuredOutput(self, schema, **kwargs)

    def invoke(self, input: Any, config: Optional[Any] = None, **kwargs: Any) -> BaseMessage:
        return _run_fallback_sync(
            self._ordered_active_labels(),
            self._get_model_for_label,
            lambda m: m.invoke(input, config=config, **kwargs),
            "Fallback chain: no model available to invoke",
        )

    async def ainvoke(self, input: Any, config: Optional[Any] = None, **kwargs: Any) -> BaseMessage:
        return await _arun_fallback(
            self._primary_label,
            self._labels,
            self._pool_name,
            self._get_model_for_label,
            lambda m: m.ainvoke(input, config=config, **kwargs),
            "Fallback chain: no model available to invoke",
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._primary, name)


class _LazyFallbackBinding:
    """bind_tools result: primary binding is immediate; fallbacks bind same tools on first use."""

    def __init__(self, parent: _LazyFallbackChatModel, tools: Any, **bind_kwargs: Any) -> None:
        self._parent = parent
        self._tools = tools
        self._bind_kwargs = bind_kwargs
        self._primary_label = parent._primary_label
        self._primary_bound = parent._primary.bind_tools(tools, **bind_kwargs)
        self._bound_by_label: dict[str, Any] = {}
        self._lock = threading.Lock()

    def _get_bound_for_label(self, label: str) -> Any | None:
        if label == self._primary_label:
            return self._primary_bound
        with self._lock:
            if label in self._bound_by_label:
                return self._bound_by_label[label]
        model = self._parent._get_model_for_label(label)
        if model is None:
            return None
        bound = model.bind_tools(self._tools, **self._bind_kwargs)
        with self._lock:
            if label in self._bound_by_label:
                return self._bound_by_label[label]
            self._bound_by_label[label] = bound
            return bound

    def invoke(self, input: Any, config: Optional[Any] = None, **kwargs: Any) -> BaseMessage:
        return _run_fallback_sync(
            self._parent._ordered_active_labels(),
            self._get_bound_for_label,
            lambda b: b.invoke(input, config=config, **kwargs),
            "Fallback chain: no bound model available to invoke",
        )

    async def ainvoke(self, input: Any, config: Optional[Any] = None, **kwargs: Any) -> BaseMessage:
        return await _arun_fallback(
            self._parent._primary_label,
            self._parent._labels,
            self._parent._pool_name,
            self._get_bound_for_label,
            lambda b: b.ainvoke(input, config=config, **kwargs),
            "Fallback chain: no bound model available to invoke",
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._primary_bound, name)


class _LazyFallbackStructuredOutput:
    """with_structured_output result with the same rate-limit fallback behavior."""

    def __init__(
        self,
        parent: _LazyFallbackChatModel,
        schema: Any,
        **structured_kwargs: Any,
    ) -> None:
        self._parent = parent
        self._schema = schema
        self._structured_kwargs = structured_kwargs
        self._primary_label = parent._primary_label
        self._primary_structured = parent._primary.with_structured_output(
            schema, **structured_kwargs
        )
        self._structured_by_label: dict[str, Any] = {}
        self._lock = threading.Lock()

    def _get_structured_for_label(self, label: str) -> Any | None:
        if label == self._primary_label:
            return self._primary_structured
        with self._lock:
            if label in self._structured_by_label:
                return self._structured_by_label[label]
        model = self._parent._get_model_for_label(label)
        if model is None:
            return None
        structured = model.with_structured_output(self._schema, **self._structured_kwargs)
        with self._lock:
            if label in self._structured_by_label:
                return self._structured_by_label[label]
            self._structured_by_label[label] = structured
            return structured

    def invoke(self, input: Any, config: Optional[Any] = None, **kwargs: Any) -> Any:
        return _run_fallback_sync(
            self._parent._ordered_active_labels(),
            self._get_structured_for_label,
            lambda s: s.invoke(input, config=config, **kwargs),
            "Fallback chain: no structured model available to invoke",
        )

    async def ainvoke(self, input: Any, config: Optional[Any] = None, **kwargs: Any) -> Any:
        return await _arun_fallback(
            self._parent._primary_label,
            self._parent._labels,
            self._parent._pool_name,
            self._get_structured_for_label,
            lambda s: s.ainvoke(input, config=config, **kwargs),
            "Fallback chain: no structured model available to invoke",
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._primary_structured, name)


def _parse_fallback_chain_setting(setting_key: str) -> Optional[dict[str, Any]]:
    """Parse a fallback chain JSON setting. Returns None if disabled/unconfigured."""
    config_str = getattr(dynamic_settings, setting_key, None)
    if not config_str:
        return None
    try:
        config = json.loads(config_str)
    except (json.JSONDecodeError, TypeError):
        logger.warning("%s JSON parse error, fallback disabled", setting_key)
        return None
    if not isinstance(config, dict) or not config.get("enabled"):
        return None
    models = config.get("models")
    if not isinstance(models, list) or len(models) < 2:
        return None
    return config


def _get_fallback_chain_config() -> Optional[dict[str, Any]]:
    """Parse llm_fallback_chain config. Returns None if disabled or not configured."""
    return _parse_fallback_chain_setting("llm_fallback_chain")


def _get_fast_fallback_chain_config() -> Optional[dict[str, Any]]:
    """Parse llm_fast_fallback_chain; falls back to llm_fallback_chain if not configured."""
    fast = _parse_fallback_chain_setting("llm_fast_fallback_chain")
    if fast is not None:
        return fast
    return _get_fallback_chain_config()


def _build_fallback_model_by_name(model_name: str) -> Optional[Any]:
    """Build a single LLM instance from llm_model_config by name. Returns None on failure."""
    config_str = getattr(dynamic_settings, "llm_model_config", None)
    if not config_str:
        return None
    try:
        mapping = json.loads(config_str)
    except json.JSONDecodeError:
        return None
    if not isinstance(mapping, dict) or model_name not in mapping:
        return None
    raw = mapping[model_name]
    if not isinstance(raw, dict):
        return None
    config = _parse_llm_config(json.dumps(raw))
    if not config:
        return None
    try:
        return _create_llm_from_config(config)
    except Exception as e:
        logger.warning("Failed to create fallback model '%s': %s", model_name, e)
        return None


def _wrap_with_fallback(
    primary: Any,
    primary_label: str = "primary",
    fallback_chain_config: Optional[dict[str, Any]] = None,
    pool_name: Optional[str] = None,
) -> Any:
    """Wrap an LLM with fallback (pool and/or static chain) when applicable.

    Args:
        primary: The primary LLM instance.
        primary_label: Label for the primary model (used to de-dup chain).
        fallback_chain_config: Pre-resolved chain config dict. When None
            the default llm_fallback_chain is read from dynamic settings.
        pool_name: Multi-vendor pool name consulted (lazily) on primary failure.

    Returns the primary model unchanged only when there is neither a pool nor a
    distinct static fallback tier (otherwise wraps to enable fallback +
    per-call health/freeze accounting on the async path).
    """
    chain_config = (
        fallback_chain_config if fallback_chain_config is not None else _get_fallback_chain_config()
    )
    fallback_names: list[str] = []
    if chain_config:
        for name in chain_config["models"]:
            if name == primary_label:
                continue
            fallback_names.append(name)

    if not fallback_names and not pool_name:
        return primary

    if fallback_names:
        logger.info("Fallback chain enabled: %s", " → ".join([primary_label] + fallback_names))
    if pool_name:
        logger.info("Pool routing enabled: primary=%s pool=%s", primary_label, pool_name)
    return _LazyFallbackChatModel(primary, primary_label, fallback_names, pool_name=pool_name)
