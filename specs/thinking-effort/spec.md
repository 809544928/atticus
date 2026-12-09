# Uniform Thinking/Reasoning Effort Configuration

## Context

**Problem**: Both Azure GPT-5.x and Claude models support configurable thinking/reasoning, but with different APIs:
- Azure: `reasoning_effort` parameter (hidden reasoning, returns token count only)
- Claude: `thinking` with `budget_tokens` (4.5) or `effort` parameter (4.6+)

**Goal**: Unified `thinking_effort` config field that maps to provider-specific parameters.

## Design

### Configuration

Add `thinking_effort` to LLM config JSON:

```json
{"provider": "azure", "model": "gpt-5.2", "thinking_effort": "low"}
{"provider": "anthropic", "model": "claude-opus-4-6", "thinking_effort": "medium"}
{"provider": "anthropic", "model": "claude-opus-4-5-20251101", "thinking_effort": "high"}
```

**Valid values**: `"off"` | `"low"` | `"medium"` | `"high"`

**Defaults**:
- GPT-5.x: `"low"`
- Claude 4.6+: `"medium"`
- Claude 4.5: none (must explicitly set)

### Provider Mapping

| thinking_effort | Azure GPT-5.x | Claude 4.6+ | Claude 4.5 |
|-----------------|---------------|-------------|------------|
| `"off"`/absent  | `reasoning_effort: "none"` | No params | No params |
| `"low"`         | `reasoning_effort: "low"` | `effort="low"` | `thinking={type: "enabled", budget_tokens: 4000}` |
| `"medium"`      | `reasoning_effort: "medium"` | `effort="medium"` | `thinking={type: "enabled", budget_tokens: 10000}` |
| `"high"`        | `reasoning_effort: "high"` | `effort="high"` | `thinking={type: "enabled", budget_tokens: 32000}` |

**Sources**:
- Azure: https://learn.microsoft.com/azure/foundry/openai/how-to/reasoning
- Anthropic: https://platform.claude.com/docs/en/build-with-claude/adaptive-thinking

### Model Detection

```python
def _is_gpt5_model(model: str) -> bool:
    model_lower = model.lower()
    return model_lower.startswith("gpt-5") or model_lower.startswith("gpt5")

def _is_claude_46_model(model: str) -> bool:
    model_lower = model.lower()
    return "4-6" in model_lower or "4.6" in model_lower or "mythos" in model_lower
```

## Implementation

**File**: `src/atticus/infra/llm.py`

### Constants (line ~173)

```python
CLAUDE_45_BUDGET_MAP = {
    "low": 4000,
    "medium": 10000,
    "high": 32000,
}
```

### Azure (`_create_azure_llm`)

```python
if _is_gpt5_model(model):
    thinking_effort = config.get("thinking_effort", "low")
    if thinking_effort and thinking_effort != "off":
        kwargs["model_kwargs"] = {"reasoning_effort": thinking_effort}
```

### Anthropic (`_create_anthropic_llm`)

```python
thinking_effort = config.get("thinking_effort")
if _is_claude_46_model(model):
    effort = thinking_effort if thinking_effort else "medium"  # default to medium
    if effort != "off":
        kwargs["effort"] = effort
elif thinking_effort and thinking_effort != "off":
    # Claude 4.5: no default
    budget = CLAUDE_45_BUDGET_MAP.get(thinking_effort, 10000)
    kwargs["thinking"] = {"type": "enabled", "budget_tokens": budget}
```

## Verification

1. **Azure GPT-5.x**: Check Langfuse trace for `reasoning_tokens` in response
2. **Claude 4.6+**: Verify `effort` parameter passed to API (pending Bedrock proxy support)
3. **Claude 4.5**: Verify `thinking.budget_tokens` in API request
4. **Unsupported models**: Verify no errors, param ignored silently

## Status

**Implemented** - Both Azure and Anthropic support added.

- Azure: Tested with GPT-5.2, `reasoning_tokens` confirmed in traces
- Anthropic: Code complete, pending Bedrock proxy support for testing
