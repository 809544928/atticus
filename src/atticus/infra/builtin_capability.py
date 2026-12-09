"""Built-in capabilities catalog + 两步判定逻辑。

用途：判断用户自配的 MCP server 是否被平台内置工具整体覆盖而需要禁用。

两步法：
  Step 1 — ``classify_mcp_tools``：把 MCP 暴露的每个 tool 贴上内置能力 key（或 None），
           走 ``FastTaskAgent.run``（纯文本）+ prompt 内强约束 JSON schema，
           再在应用层 ``json.loads`` + ``_ClassificationList.model_validate`` 解析。
  Step 2 — ``judge_mcp_duplicate``：**代码按命中比例硬判** duplicate；仅在 duplicate=true 时
           走 ``FastTaskAgent.run`` 生成一段用户可读的 reason。

LLM 调用统一由 :class:`FastTaskAgent` 承载，以继承项目标准的 Langfuse 观察、
request_context 与 fallback chain；底层模型仍由 ``llm_fast_model`` 配置决定。

Step 1 历史上曾使用 ``FastTaskAgent.run_structured`` + ``with_structured_output``，
但在 DeepSeek / Qwen 等 OpenAI 兼容网关下 tool-calling 路径不可靠，模型常以
YAML / Markdown 列表回应导致 ``model_validate_json`` 失败。当前实现直接让 prompt
显式声明 JSON schema，并允许去掉 ```json 代码围栏后再解析。

内置能力清单（``BUILTIN_CAPABILITIES``）**从** :mod:`atticus.agents.prompt_template.tool_assembly`
的 ``BIZ_BASED_TOOL_SOURCES`` **动态派生**，自动排除 ``is_dynamic_per_biz=True`` 的业务
动态 source（``biz_metrics`` / ``biz_mcp``）。新增或修改内置能力的描述请直接在
``tool_assembly.py`` 中更新对应的 :class:`ToolSourceMeta`，本模块会自动同步。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Optional

from pydantic import BaseModel, Field, ValidationError

from atticus.agents.prompt_template.tool_assembly import (
    BIZ_BASED_TOOL_SOURCES,
    ToolSourceMeta,
)

logger = logging.getLogger(__name__)


# ── 内置能力清单：SSOT = tool_assembly.BIZ_BASED_TOOL_SOURCES ─────────────
# 保留 `BuiltinCapability` 别名以兼容旧引用；实际就是 ToolSourceMeta。
BuiltinCapability = ToolSourceMeta

BUILTIN_CAPABILITIES: tuple[ToolSourceMeta, ...] = tuple(
    src for src in BIZ_BASED_TOOL_SOURCES if not src.is_dynamic_per_biz
)

_CAPABILITY_KEYS: tuple[str, ...] = tuple(c.key for c in BUILTIN_CAPABILITIES)


def _capabilities_prompt_block() -> str:
    lines = []
    for c in BUILTIN_CAPABILITIES:
        lines.append(f"- {c.key} ({c.display_name}): {c.description}")
    return "\n".join(lines)


# ── 输入/输出 schema ────────────────────────────────────────────────────


@dataclass
class ToolInfo:
    """MCP 暴露的单个 tool 的基本信息（name + description）。"""

    name: str
    description: str = ""


class Classification(BaseModel):
    """Step 1 单条分类结果。"""

    name: str = Field(..., description="tool 名称（保持与输入一致）")
    capability: Optional[str] = Field(
        None,
        description=(
            f"命中的内置能力 key（取值范围：{list(_CAPABILITY_KEYS)}）；"
            "如果完全不属于任何内置能力，请填 null。"
        ),
    )
    reason: str = Field("", description="简短说明为什么归为该能力")


class _ClassificationList(BaseModel):
    classifications: list[Classification]


class JudgeResult(BaseModel):
    """Step 2 整体判定结果。"""

    duplicate: bool = Field(
        ...,
        description="true 表示该 MCP 的核心能力已被平台内置工具覆盖，应禁用。",
    )
    reason: str = Field(..., description="做出该判定的理由（供前端红色提示与审计日志）。")


# ── Step 1: tool 级分类 ─────────────────────────────────────────────────


def _build_step1_system_prompt() -> str:
    cap_keys = list(_CAPABILITY_KEYS)
    return f"""你是一个工具分类器。平台内置了以下能力：

{_capabilities_prompt_block()}

任务：为用户消息（JSON 格式）中列出的每个 tool 判断它是否命中某个内置能力。
- 仅当 tool 的核心功能与某个内置能力**实质重合**时才归入该 capability。
- 只是"周边相关"、"部分功能重叠"请填 null。
- 如果 tool 描述不足以判断，请填 null。

【输出格式 - 严格遵守】
- **必须**输出单个合法 JSON 对象（UTF-8）
- **禁止**输出任何 markdown 代码块标记、解释、前后缀、注释、YAML、自然语言段落
- 顶层结构固定为：{{"classifications": [...]}}
- 数组中每个元素结构固定为：
    {{"name": "<与输入完全一致的 tool 名>", "capability": "<key 或 null>", "reason": "<简短中文说明>"}}
- capability 取值必须是以下之一：{cap_keys}，或 JSON null（不要写字符串 "null"）
- 必须为输入中的**每一个** tool 输出一条结果，name 与输入完全一致

【示例】
输入：
{{"tools": [{{"name": "get_logs", "description": "查询业务日志"}}, {{"name": "draw_chart", "description": "画图"}}]}}
输出：
{{"classifications": [{{"name": "get_logs", "capability": "log", "reason": "日志查询命中内置 log 能力"}}, {{"name": "draw_chart", "capability": null, "reason": "与任何内置能力无实质重合"}}]}}
"""


def _build_step1_user_message(tools: list[ToolInfo]) -> str:
    payload = {
        "tools": [
            {"name": t.name, "description": t.description or ""} for t in tools
        ]
    }
    return json.dumps(payload, ensure_ascii=False)


_CODE_FENCE_RE = re.compile(
    r"^\s*```(?:json|JSON)?\s*\n?(?P<body>.*?)\n?```\s*$",
    re.DOTALL,
)


def _strip_code_fence(text: str) -> str:
    """剥掉 LLM 偶尔包裹的 ```json ... ``` markdown 代码围栏；无围栏则原样返回。"""
    if not text:
        return text
    m = _CODE_FENCE_RE.match(text)
    if m:
        return m.group("body").strip()
    return text


async def classify_mcp_tools(tools: list[ToolInfo]) -> list[Classification]:
    """Step 1: 为每个 tool 贴上内置能力标签（或 None）。

    通过 :class:`FastTaskAgent.run`（纯文本）调用，继承标准 Langfuse/trace 管道；
    JSON schema 仅靠 system prompt 约束，在应用层手动解析，以规避 DeepSeek / Qwen
    等 OpenAI 兼容网关下 ``with_structured_output`` 不稳定的问题。
    LLM 调用失败、空响应、JSON 解析失败均抛 RuntimeError，调用方应走 fail-open 路径。
    """
    if not tools:
        return []

    from atticus.agents.internal import FastTaskAgent

    agent = FastTaskAgent()
    try:
        raw = await agent.run(
            query=_build_step1_user_message(tools),
            system_prompt=_build_step1_system_prompt(),
            tags=["mcp-dedup", "classify"],
        )
    except Exception as e:  # pragma: no cover - defensive; FastTaskAgent.run 内部已吞异常
        logger.warning("classify_mcp_tools via FastTaskAgent failed: %s", e, exc_info=True)
        raise RuntimeError(f"classify_mcp_tools failed: {e}") from e

    text = _strip_code_fence((raw or "").strip())
    if not text:
        raise RuntimeError("classify_mcp_tools: FastTaskAgent returned empty output")

    try:
        data = json.loads(text)
        parsed = _ClassificationList.model_validate(data)
    except (json.JSONDecodeError, ValidationError, TypeError) as e:
        logger.warning(
            "classify_mcp_tools: failed to parse LLM output as JSON: %s; raw=%r",
            e,
            text[:500],
        )
        raise RuntimeError(f"classify_mcp_tools: failed to parse LLM output: {e}") from e

    by_name = {c.name: c for c in parsed.classifications}
    out: list[Classification] = []
    for t in tools:
        if t.name in by_name:
            c = by_name[t.name]
            if c.capability not in _CAPABILITY_KEYS:
                c = Classification(name=t.name, capability=None, reason=c.reason)
            out.append(c)
        else:
            out.append(
                Classification(name=t.name, capability=None, reason="missing from LLM output")
            )
    return out


# ── Step 2: server 级整体判定 ────────────────────────────────────────────

# 代码硬阈值：Step 1 命中同一内置能力的 tool 占比 ≥ 该值时，直接判定 duplicate=true，
# LLM 不再参与 duplicate 决策，仅负责生成用户可读的 reason 文案。
DUPLICATE_HIT_RATIO = 0.7


def _display_name_of(key: str) -> str:
    for cap in BUILTIN_CAPABILITIES:
        if cap.key == key:
            return cap.display_name
    return key


def _top_capability_hit(
    classifications: list[Classification],
) -> tuple[Optional[str], int, int]:
    """返回 (命中最多的内置能力 key, 该 key 命中数, 总 tool 数)。"""
    total = len(classifications)
    if total == 0:
        return None, 0, total
    counts: dict[str, int] = {}
    for c in classifications:
        if c.capability:
            counts[c.capability] = counts.get(c.capability, 0) + 1
    if not counts:
        return None, 0, total
    top_cap = max(counts.items(), key=lambda kv: kv[1])
    return top_cap[0], top_cap[1], total


_REASON_SYSTEM_PROMPT = """你是文案助手。用户消息中会给出一份**已由系统按命中比例硬性产出**的
去重判定结果，你**不需要重新判断是否重复**，只需撰写一段简短、准确的 reason 文案。

输出要求：
- 直接输出纯文本 reason，**不要**任何前缀、解释、markdown/编号/引号
- 面向终端用户，总长度**不超过 128 个汉字**
- 简短、直白的结论性总结，例如："该 MCP 的 N 个工具多数与内置 XX 能力重合，核心功能已被覆盖。"
- **不要**逐个列出 tool 名，**不要**列举参数细节
- **不要**包含"建议删除"之类的行动建议（由前端统一补充）
- **不要**否定或质疑上述判定结论
"""


def _build_reason_user_message(
    mcp_name: str,
    top_cap_key: str,
    top_count: int,
    total: int,
    tools: list[ToolInfo],
    classifications: list[Classification],
) -> str:
    display_name = _display_name_of(top_cap_key)
    cls_map = {c.name: c for c in classifications}
    tool_lines = []
    for t in tools:
        c = cls_map.get(t.name)
        cap = c.capability if (c and c.capability) else "未命中"
        tool_lines.append(f"- {t.name} → {cap}")
    tool_block = "\n".join(tool_lines)
    return (
        f"MCP 名称：{mcp_name}\n"
        f"判定结论（固定）：该 MCP 已被平台内置「{display_name}」能力整体覆盖\n"
        f"命中统计：{total} 个 tool 中有 {top_count} 个映射到内置「{display_name}」能力"
        f"（占比 {top_count / total:.0%}）\n\n"
        f"tool → capability 对应表（供参考，不要逐条列出）：\n{tool_block}"
    )


def _fallback_duplicate_reason(top_cap_key: str, top_count: int, total: int) -> str:
    display_name = _display_name_of(top_cap_key)
    return (
        f"该 MCP 的 {total} 个工具中有 {top_count} 个与内置「{display_name}」能力重合，"
        f"核心功能已被平台工具覆盖。"
    )


async def judge_mcp_duplicate(
    mcp_name: str,
    tools: list[ToolInfo],
    classifications: list[Classification],
) -> JudgeResult:
    """Step 2: 代码按命中比例硬判 duplicate，LLM 仅生成用户可读 reason。

    策略：
    - 若任一内置 capability 被命中的 tool 占比 ≥ DUPLICATE_HIT_RATIO → duplicate=true
    - 否则 duplicate=false
    - duplicate=true 时调用 LLM 生成 reason（失败降级到模板）
    - duplicate=false 时直接给一个简短中性的 reason，不调 LLM
    """
    top_cap, top_count, total = _top_capability_hit(classifications)

    if top_cap is None or total == 0:
        return JudgeResult(
            duplicate=False,
            reason="该 MCP 未命中任何平台内置能力。" if total > 0 else "该 MCP 未暴露任何 tool。",
        )

    ratio = top_count / total
    if ratio < DUPLICATE_HIT_RATIO:
        display_name = _display_name_of(top_cap)
        return JudgeResult(
            duplicate=False,
            reason=(
                f"该 MCP 与内置「{display_name}」能力仅有 {top_count}/{total} 个工具重合，"
                f"未达到整体重复标准。"
            ),
        )

    from atticus.agents.internal import FastTaskAgent

    agent = FastTaskAgent()
    reason = ""
    try:
        reason_text = await agent.run(
            query=_build_reason_user_message(
                mcp_name,
                top_cap,
                top_count,
                total,
                tools,
                classifications,
            ),
            system_prompt=_REASON_SYSTEM_PROMPT,
            tags=["mcp-dedup", "reason"],
        )
        reason = (reason_text or "").strip()
    except Exception as e:  # pragma: no cover - defensive; FastTaskAgent 本身不抛
        logger.warning(
            "judge_mcp_duplicate reason via FastTaskAgent failed: %s, using template",
            e,
            exc_info=True,
        )
        reason = ""

    if not reason:
        reason = _fallback_duplicate_reason(top_cap, top_count, total)
    else:
        if len(reason) > 128:
            reason = reason[:128]

    return JudgeResult(duplicate=True, reason=reason)
