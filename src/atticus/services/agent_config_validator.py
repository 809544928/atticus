"""Agent config pre-save validator: severe / warning / auto_fixed 三档。

auto_fixed 自带 ``patch``，前端合并到表单后再次确认。只做本地或低成本 RPC 检查，
网络探测都带短超时。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from atticus.infra.builtin_mcp import BUILTIN_MCP_REGISTRY, is_builtin_mcp_available
from atticus.models.schemas import AGENT_PROMPT_JSON_KEYS

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Output types
# ---------------------------------------------------------------------------

Severity = str  # "severe" | "warning" | "auto_fixed"


@dataclass
class ValidationIssue:
    severity: Severity
    field: str
    code: str
    message: str
    hint: str = ""
    patch: Optional[dict[str, Any]] = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "severity": self.severity,
            "field": self.field,
            "code": self.code,
            "message": self.message,
        }
        if self.hint:
            out["hint"] = self.hint
        if self.patch is not None:
            out["patch"] = self.patch
        return out


@dataclass
class ValidationResult:
    issues: list[ValidationIssue] = field(default_factory=list)

    def add(self, issue: ValidationIssue) -> None:
        self.issues.append(issue)

    def to_dict(self) -> dict[str, Any]:
        return {"issues": [i.to_dict() for i in self.issues]}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _parse_prompt(prompt: Optional[str]) -> dict[str, str]:
    """JSON 字符串 → 子字段 dict。缺失键填空字符串，不抛异常。"""
    out = {k: "" for k in AGENT_PROMPT_JSON_KEYS}
    if not prompt or not isinstance(prompt, str):
        return out
    try:
        data = json.loads(prompt)
    except json.JSONDecodeError:
        return out
    if not isinstance(data, dict):
        return out
    for key in AGENT_PROMPT_JSON_KEYS:
        v = data.get(key)
        if isinstance(v, str):
            out[key] = v
    return out


def _is_feishu_wiki_url(s: Any) -> bool:
    return isinstance(s, str) and "feishu.cn/wiki/" in s


def _builtin_mcp_lookup() -> dict[str, dict[str, Any]]:
    """name -> {description, url_base_path, enabled}。"""
    out: dict[str, dict[str, Any]] = {}
    for defn in BUILTIN_MCP_REGISTRY:
        out[defn.name] = {
            "name": defn.name,
            "description": defn.description,
            "url_base_path": defn.url_base_path,
            "enabled": is_builtin_mcp_available(defn),
        }
    return out


# ---------------------------------------------------------------------------
# Core checks
# ---------------------------------------------------------------------------


async def _check_mcp_references(
    *,
    payload_dict: dict[str, Any],
    analysis_guidelines: str,
    result: ValidationResult,
) -> None:
    """内置 MCP 已被 BIZ_BASED_TOOL_SOURCES 自动注入，写到 mcp_servers 是冗余。

    - mcp_servers 含内置项 → auto_fixed 移除
    - guidelines 引用未启用的内置 MCP → severe（运行期找不到工具）
    """
    builtin = _builtin_mcp_lookup()
    if not builtin:
        return

    # 1) 按 name 清理 mcp_servers 中的内置项（URL 匹配由运行期 filter 兜底）。
    raw_mcp_servers = payload_dict.get("mcp_servers") or []
    if isinstance(raw_mcp_servers, list):
        cleaned: list[Any] = []
        removed: list[str] = []
        for item in raw_mcp_servers:
            if (
                isinstance(item, dict)
                and isinstance(item.get("name"), str)
                and item["name"] in builtin
            ):
                removed.append(item["name"])
                continue
            cleaned.append(item)
        if removed:
            result.add(
                ValidationIssue(
                    severity="auto_fixed",
                    field="mcp_servers",
                    code="builtin_mcp_should_not_be_listed",
                    message=(
                        f"以下内置 MCP 已经被平台自动启用，无需写入 mcp_servers，"
                        f"已自动从配置中移除：{removed}。"
                    ),
                    hint=(
                        "mcp_servers 字段只用于配置「用户授权的远端 MCP」（如 ai-hub 上注册的私有 MCP）；"
                        "内置 MCP 写到这里会被运行期 filter_builtin_mcp_configs 静默移除，纯属冗余。"
                    ),
                    patch={"mcp_servers": cleaned},
                )
            )

    # 2) guidelines 引用未启用的内置 MCP → severe。
    if not analysis_guidelines:
        return
    for name, defn in builtin.items():
        if defn["enabled"]:
            continue
        if re.search(rf"\b{re.escape(name)}\b", analysis_guidelines):
            result.add(
                ValidationIssue(
                    severity="severe",
                    field="analysis_guidelines",
                    code="mcp_referenced_but_unavailable",
                    message=(
                        f"分析指引引用了内置 MCP `{name}`，但平台未配置该 MCP，"
                        "agent 跑起来会找不到对应工具。请联系平台管理员开通后再保存。"
                    ),
                    hint="检查 dynamic_settings 是否配置了对应的 *_mcp_url",
                )
            )


async def _check_feishu_links(
    *,
    payload_dict: dict[str, Any],
    domain_knowledge: str,
    result: ValidationResult,
) -> None:
    """校验 feishu_root_link 和 domain_knowledge 中的飞书 URL。"""
    feishu_root_link = payload_dict.get("feishu_root_link") or ""

    async def _check_url(url: str, *, field_name: str, severity_on_fail: str) -> None:
        try:
            from atticus.tools.feishu_mcp.tools import _node_token_from_wiki_link, get_client
        except Exception as e:
            logger.warning("feishu module not available during validation: %s", e)
            return

        node_token = _node_token_from_wiki_link(url)
        if not node_token:
            result.add(
                ValidationIssue(
                    severity=severity_on_fail,
                    field=field_name,
                    code="feishu_link_invalid",
                    message=f"飞书链接无效或不是 wiki 节点：{url}",
                )
            )
            return
        client = get_client()
        try:
            info = await asyncio.wait_for(
                client.get_wiki_node_info(node_token), timeout=8.0
            )
        except asyncio.TimeoutError:
            result.add(
                ValidationIssue(
                    severity="warning",
                    field=field_name,
                    code="feishu_link_timeout",
                    message=f"飞书链接校验超时（>{8}s）：{url}",
                    hint="网络抖动可能导致超时；保存后可在编辑页再次验证。",
                )
            )
            return
        except Exception as e:
            result.add(
                ValidationIssue(
                    severity=severity_on_fail,
                    field=field_name,
                    code="feishu_link_unreachable",
                    message=f"飞书链接不可达：{url}（{e}）",
                )
            )
            return
        if not info:
            result.add(
                ValidationIssue(
                    severity=severity_on_fail,
                    field=field_name,
                    code="feishu_link_no_permission",
                    message=f"飞书链接无访问权限或不存在：{url}",
                    hint="请确认机器人有 wiki 节点的读权限。",
                )
            )

    tasks: list[Any] = []
    if feishu_root_link:
        tasks.append(
            _check_url(feishu_root_link, field_name="feishu_root_link", severity_on_fail="severe")
        )
    if _is_feishu_wiki_url(domain_knowledge):
        tasks.append(
            _check_url(domain_knowledge, field_name="domain_knowledge", severity_on_fail="severe")
        )
    if tasks:
        await asyncio.gather(*tasks)


# ---------------------------------------------------------------------------
# External skills (C1 / C2 / C5 ─ 设计 §9.2)
# ---------------------------------------------------------------------------


# 设计 §9.2 C5
_EXTERNAL_SKILL_HARD_LIMIT = 10
_EXTERNAL_SKILL_SOFT_LIMIT = 6


async def _check_external_skills(
    *,
    payload_dict: dict[str, Any],
    result: ValidationResult,
) -> None:
    """save 前同步校验：C1 重名 → severe；C5 数量 >10 severe / >6 warning。

    契约检查（C2）已下沉到 external_skill_verify_service 的异步 LLM 流程。
    """
    raw_skills = payload_dict.get("external_skills") or []
    if not isinstance(raw_skills, list):
        return

    skills: list[dict[str, Any]] = [s for s in raw_skills if isinstance(s, dict)]

    # C1 重名
    names: list[str] = [str(s.get("name") or "").strip() for s in skills]
    dup_set = {n for n in names if n and names.count(n) > 1}
    for name in sorted(dup_set):
        result.add(
            ValidationIssue(
                severity="severe",
                field="external_skills",
                code="external_skill_name_duplicated",
                message=f"外部 skill 名 `{name}` 重复，请删除其中一个",
                hint=(
                    "Available Skills / External Skills 段在 system prompt 里按 name 寻址；"
                    "重名会让 LLM 无法判断该加载哪一份。"
                ),
            )
        )

    # C5 数量上限
    n = len(skills)
    if n > _EXTERNAL_SKILL_HARD_LIMIT:
        result.add(
            ValidationIssue(
                severity="severe",
                field="external_skills",
                code="external_skill_too_many_hard",
                message=(
                    f"外部 skill 不能超过 {_EXTERNAL_SKILL_HARD_LIMIT} 个，当前 {n} 个"
                ),
                hint="过多 skill 元数据会污染 system prompt，影响 LLM 选择质量。",
            )
        )
    elif n > _EXTERNAL_SKILL_SOFT_LIMIT:
        result.add(
            ValidationIssue(
                severity="warning",
                field="external_skills",
                code="external_skill_too_many_soft",
                message=(
                    "外部 skill 数量偏多，可能稀释 LLM 的选择注意力，建议精简到核心几个。"
                ),
            )
        )


# ---------------------------------------------------------------------------
# Public entry
# ---------------------------------------------------------------------------


async def validate_agent_config(payload_dict: dict[str, Any]) -> ValidationResult:
    """校验 AgentConfigCreate dict。只保留高确定性检查（内置 MCP 滥用 / 飞书链接可达）。

    字符串启发式 warning 已下线，内容质量靠 skill 文档里的白/黑名单约束 LLM 生成阶段规避。
    """
    result = ValidationResult()

    prompts = _parse_prompt(payload_dict.get("prompt"))
    analysis_guidelines = prompts["analysis_guidelines"]
    domain_knowledge = prompts["domain_knowledge"]

    # auto-fix capable checks
    await _check_mcp_references(
        payload_dict=payload_dict,
        analysis_guidelines=analysis_guidelines,
        result=result,
    )

    # severe-only checks
    await _check_feishu_links(
        payload_dict=payload_dict,
        domain_knowledge=domain_knowledge,
        result=result,
    )

    # 设计 §9.2 ─ External Skills 三档检查
    await _check_external_skills(
        payload_dict=payload_dict,
        result=result,
    )
    return result
