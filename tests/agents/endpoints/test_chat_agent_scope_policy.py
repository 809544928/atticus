"""Tests for ChatAgent 的 Conversation Policy scope-skip 支持。

覆盖：
- ``_build_prompt_variables`` 根据 ``context["source"]`` 决定是否把
  ``_SERVICE_CHAT_SKIP_SECTIONS`` 加进 ``skip_sections``。
- ``build_system_prompt`` 把 ``extra_vars["skip_sections"]`` 原样透传进 Jinja
  上下文；模板顶部 ``{% set _skip = skip_sections or [] %}`` 后，各段用
  ``{% if "<段名>" not in _skip %}`` 在**渲染期**直接决定是否输出。没有任何
  render 后正则截断，跳过与否完全由模板条件表达。

设计动机：rag 企微机器人经 ``/atticus/chat/service-send`` 进来的调用属于可信内部
业务系统，入口层已完成分流；再叠加 Atticus chat 助手的"三类范围判定"会把 /sop 等
合法诉求错杀成"这类问题不在我的范围"。因此 service_chat 场景把【范围判定】/
【拒答风格】/【业务方上下文】三段范围拒答驱动一并裁掉，再叠加极简 role，
彻底解除拒答闸门；其它入口（chidori 主站 /open-send）保留严格版全文。
"""

from __future__ import annotations

import pytest

from atticus.agents.endpoints import chat_agent as _chat_agent_mod
from atticus.agents.endpoints.chat_agent import ChatAgent
from atticus.agents.prompt_template.config import EndpointPromptConfig
from atticus.agents.prompt_template.renderer import build_system_prompt

# Bind private symbols via the module to sidestep editor auto-fix that would
# otherwise strip underscore-prefixed names from a ``from ... import`` list
# thinking they are unused.
_CHAT_AGENT_ROLE_DESCRIPTION = _chat_agent_mod._CHAT_AGENT_ROLE_DESCRIPTION
_CHAT_AGENT_ROLE_DESCRIPTION_SERVICE_CHAT = (
    _chat_agent_mod._CHAT_AGENT_ROLE_DESCRIPTION_SERVICE_CHAT
)
_SERVICE_CHAT_SKIP_SECTIONS = _chat_agent_mod._SERVICE_CHAT_SKIP_SECTIONS
_resolve_role_description = _chat_agent_mod._resolve_role_description

# Anchors chosen so they appear **only** inside 【范围判定】 (i.e. do NOT also
# appear in retained paragraphs like 【业务方上下文】 that reference the term
# "【范围判定】" in passing). This keeps substring assertions unambiguous.
_SCOPE_POLICY_ONLY_ANCHOR = "上下文延续判定"  # sub-header inside 【范围判定】
# 【拒答风格】+ 示例 must survive skipping — they still guide the soft refusal
# style the agent falls back to when there's genuinely nothing to answer.
_REFUSAL_STYLE_HEADING = "【拒答风格】"
_REFUSAL_EXAMPLE_MARKER = "这类问题不在我的范围"


def _make_config() -> EndpointPromptConfig:
    return EndpointPromptConfig(
        agent_name="chat-agent",
        endpoint_name="chat-agent",
        endpoint_description="主菜单对话 Agent",
        role_description="test role",
        mode="coordinator",
        template_name="chat_agent.jinja2",
    )


# ────────────────────────── _build_prompt_variables ──────────────────────────


class TestBuildPromptVariables:
    """确认 skip_sections 按 context.source 正确设置。"""

    @pytest.mark.parametrize(
        "source, expected_skip",
        [
            ("service_chat", _SERVICE_CHAT_SKIP_SECTIONS),
            ("open_chat", None),
            ("chat_send", None),
            ("inspection", None),
            (None, None),
            ("", None),
        ],
    )
    def test_source_maps_to_skip_sections(self, source, expected_skip):
        agent = ChatAgent()
        context = {"source": source} if source is not None else {}
        base_vars = agent._build_prompt_variables(context=context)
        assert base_vars is not None
        # For non-service_chat sources we intentionally omit the key (rather
        # than write ``[]``) so downstream code paths that treat "missing" and
        # "empty" identically both behave right.
        assert base_vars.get("skip_sections") == expected_skip

    def test_missing_context_defaults_to_no_skip(self):
        """None / 空 context 都应视作非 service-send（不注入 skip_sections）。"""
        agent = ChatAgent()
        base_vars = agent._build_prompt_variables(context={})
        assert "skip_sections" not in base_vars

    def test_skip_sections_coexists_with_investigation_context(self):
        """skip_sections 与 investigation_context 注入互不影响。"""

        class _StubPromptConfig:
            feishu_root_node = "https://x.feishu.cn/wiki/root"
            analysis_guidelines = ""
            domain_knowledge = ""

        agent = ChatAgent()
        context = {
            "source": "service_chat",
            "prompt_config": _StubPromptConfig(),
        }
        base_vars = agent._build_prompt_variables(context=context)
        assert base_vars["skip_sections"] == _SERVICE_CHAT_SKIP_SECTIONS
        assert base_vars["investigation_context"]["sop_link"] == ("https://x.feishu.cn/wiki/root")


# ────────────────────────── template render ──────────────────────────


class TestTemplateRender:
    """通过 build_system_prompt 端到端渲染 chat_agent.jinja2，
    验证 skip_sections 后处理的两种行为（不 mock jinja）。"""

    def test_no_skip_keeps_full_scope_policy(self):
        prompt = build_system_prompt(_make_config())
        assert _SCOPE_POLICY_ONLY_ANCHOR in prompt, (
            "非 service-send 入口必须保留【范围判定】原文，"
            "否则会影响 chidori 主站 /open-send 的产品定位"
        )
        assert _REFUSAL_STYLE_HEADING in prompt
        assert _REFUSAL_EXAMPLE_MARKER in prompt
        # 回归护栏：严格入口（不传 skip_sections）必须继续输出 Output Format 里那条
        # "落在【范围判定】之外…按【拒答风格】"，不能被 service_chat 的解闸改造带走。
        assert "落在【范围判定】之外" in prompt, (
            "严格 chat 入口必须保留 Output Format 里的范围拒答提醒，不能被误删"
        )

    def test_skip_single_middle_section_removes_only_that_paragraph(self):
        """机制级：只跳一个中间段（【范围判定】）时，仅该段被裁，
        后续 ``【…】`` 段与公共 markdown 段都保留。"""
        prompt = build_system_prompt(
            _make_config(),
            extra_vars={"skip_sections": ["范围判定"]},
        )
        # 【范围判定】那一段整段被裁
        assert _SCOPE_POLICY_ONLY_ANCHOR not in prompt
        # 后续段落必须保留：只点名一段时不应误伤其它段。
        assert _REFUSAL_STYLE_HEADING in prompt, "只跳过【范围判定】时【拒答风格】应保留"
        assert _REFUSAL_EXAMPLE_MARKER in prompt
        assert "【范围内工具使用】" in prompt
        assert "【输出风格】" in prompt

    def test_skip_refusal_style_keeps_following_markdown_sections(self):
        """跳过【拒答风格】（Conversation Policy 里最后一个 ``【…】`` 段）时，
        它后面的 ``## Output Format`` / ``## Safety Boundaries`` 等 markdown
        段必须完整保留——条件渲染只影响被 ``{% if %}`` 包住的那一段。"""
        prompt = build_system_prompt(
            _make_config(),
            extra_vars={"skip_sections": ["拒答风格"]},
        )
        # 用行首形式判定 heading 是否被跳：段标题 ``【拒答风格】`` 独占一行，
        # 而【范围判定】里"进入【拒答风格】"是行内引用（此处未跳【范围判定】，
        # 该引用会保留），不能用裸子串误判。
        assert "\n【拒答风格】" not in prompt, "【拒答风格】段应被条件渲染跳过"
        assert _REFUSAL_EXAMPLE_MARKER not in prompt, "【拒答风格】段正文（示例）应被跳过"
        # 后续 markdown 段不能被带走。
        assert "## Output Format" in prompt
        assert "## Safety Boundaries" in prompt

    def test_service_chat_skip_list_removes_all_refusal_drivers(self):
        """端到端：用 chat_agent 真实的 service_chat skip 列表渲染，
        三段范围拒答驱动（范围判定 / 拒答风格 / 业务方上下文）必须全部消失，
        且公共 markdown 段完整保留。"""
        prompt = build_system_prompt(
            _make_config(),
            extra_vars={"skip_sections": list(_SERVICE_CHAT_SKIP_SECTIONS)},
        )
        assert _SCOPE_POLICY_ONLY_ANCHOR not in prompt
        assert _REFUSAL_STYLE_HEADING not in prompt
        assert _REFUSAL_EXAMPLE_MARKER not in prompt
        assert "【业务方上下文" not in prompt
        # Output Format 里那条"落在【范围判定】之外…按【拒答风格】"由 ``{% if
        # "范围判定" not in _skip %}`` 门控：本 source 跳了【范围判定】，故不渲染，
        # 不留悬空拒答指令。
        assert "落在【范围判定】之外" not in prompt
        # 公共规范段保留。
        assert "## Output Format" in prompt
        assert "## Safety Boundaries" in prompt
        assert "【范围内工具使用】" in prompt
        assert "【输出风格】" in prompt

    def test_empty_skip_sections_keeps_full_scope_policy(self):
        """extra_vars 传了但 list 为空，应等价于'不裁'。避免忘传变量误关保护。"""
        prompt = build_system_prompt(
            _make_config(),
            extra_vars={"skip_sections": []},
        )
        assert _SCOPE_POLICY_ONLY_ANCHOR in prompt
        assert _REFUSAL_STYLE_HEADING in prompt

    def test_unknown_heading_is_silently_ignored(self):
        """未知段名不匹配任何 ``{% if %}`` 条件——既不报错也不影响其它内容
        （typo 时最坏情况只是"没跳成"，不会误删其它段）。"""
        prompt = build_system_prompt(
            _make_config(),
            extra_vars={"skip_sections": ["不存在的段落名"]},
        )
        assert _SCOPE_POLICY_ONLY_ANCHOR in prompt
        assert _REFUSAL_STYLE_HEADING in prompt


# ────────────────────────── _resolve_role_description ──────────────────────────


class TestResolveRoleDescription:
    """service_chat 场景需要用极简身份声明覆盖严格版 role_description。

    单跳 skip_sections=["范围判定"] 不够——Identity 段的 role_description
    本身就带"三类之外必须按【拒答风格】动态生成拒答文案，不要调用任何工具"
    这条硬指令，模型仍会拒答。本测试守住"两处一起解闸"的语义。
    """

    @pytest.mark.parametrize(
        "source, expected",
        [
            ("service_chat", _CHAT_AGENT_ROLE_DESCRIPTION_SERVICE_CHAT),
            ("open_chat", _CHAT_AGENT_ROLE_DESCRIPTION),
            ("chat_send", _CHAT_AGENT_ROLE_DESCRIPTION),
            ("inspection", _CHAT_AGENT_ROLE_DESCRIPTION),
            (None, _CHAT_AGENT_ROLE_DESCRIPTION),
            ("", _CHAT_AGENT_ROLE_DESCRIPTION),
        ],
    )
    def test_source_maps_to_role_description(self, source, expected):
        assert _resolve_role_description(source) == expected

    def test_service_chat_role_description_drops_refusal_hard_rule(self):
        """service_chat 版必须不再包含'必须按【拒答风格】''不要调用任何工具'
        这类硬指令，否则跳段就白跳了。"""
        loose = _CHAT_AGENT_ROLE_DESCRIPTION_SERVICE_CHAT
        assert "拒答风格" not in loose
        assert "不要调用任何工具" not in loose
        # 三类范围硬列举也一并去掉，让 rag 企微机器人等业务方入口可以自由
        # 拓宽话题；产品定位靠外层入口保证，不再叠加 Identity 硬闸门。
        assert "三类" not in loose

    def test_default_role_description_still_contains_hard_rule(self):
        """回归保护：/open-send（chidori 主站）走的严格版必须继续包含
        原有的三类范围 + 强制拒答硬指令，不能被本次改造带偏。"""
        strict = _CHAT_AGENT_ROLE_DESCRIPTION
        assert "三类" in strict
        assert "拒答风格" in strict
        assert "不要调用任何工具" in strict
