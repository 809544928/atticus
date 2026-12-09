"""Unit tests for ticket_agent_service helpers."""

from __future__ import annotations

import pytest

from atticus.services.ticket_agent_service import _strip_report_preamble


@pytest.mark.parametrize(
    "raw, expected_prefix",
    [
        # 过渡话术 + 一级标题正文：剥离掉过渡，保留正文
        (
            "数据已经非常充分。现在汇总所有证据，生成最终报告。\n\n"
            "# 工单分析报告：error 日志数过多\n"
            "## 1. 结论摘要\n内容…",
            "# 工单分析报告",
        ),
        # 多段过渡 + 二级标题正文
        (
            "好的，让我开始分析。\n\nthought: blah blah\n\n"
            "## 结论摘要\n正文",
            "## 结论摘要",
        ),
        # 已经是干净开头：保持不变
        (
            "# 工单分析报告\n正文",
            "# 工单分析报告",
        ),
    ],
)
def test_strip_report_preamble_removes_thought_before_heading(raw, expected_prefix):
    out = _strip_report_preamble(raw)
    assert out.startswith(expected_prefix)
    assert "数据已经非常充分" not in out
    assert "thought:" not in out
    assert "好的，让我开始分析" not in out


@pytest.mark.parametrize(
    "raw",
    [
        "",  # 空文本
        "整段都没有 Markdown 标题，应原样保留",  # 没有标题：避免误伤
        "# 行内 # 不是标题",  # 不在行首的 # 不被识别
    ],
)
def test_strip_report_preamble_no_op_when_unsafe(raw):
    assert _strip_report_preamble(raw) == raw


@pytest.mark.parametrize(
    "raw, kept_prefix, removed_phrase",
    [
        # 无 Markdown 标题 + 首段为"报告已输出完毕…"型铺垫语：剥掉首段
        (
            "报告已输出完毕。以上是对 `alert-api` 工单的完整根因分析。\n\n"
            "**核心结论**：告警前提成立，实测峰值 442 条/分钟。\n\n"
            "详见 Fix Plan 中的 7 条步骤。",
            "**核心结论**",
            "报告已输出完毕",
        ),
        # 无 Markdown 标题 + 首段"以上是…完整分析"：剥掉
        (
            "以上是对该工单的完整诊断。\n\n这是真正的报告正文，包含核心结论与修复方案。",
            "这是真正的报告正文",
            "以上是对该工单",
        ),
        # 无 Markdown 标题 + 首段"综上所述"：剥掉
        (
            "综上所述，问题原因如下：\n\n详细分析：...",
            "详细分析",
            "综上所述",
        ),
    ],
)
def test_strip_report_preamble_handles_no_heading_with_meta_lead(raw, kept_prefix, removed_phrase):
    out = _strip_report_preamble(raw)
    assert out.startswith(kept_prefix)
    assert removed_phrase not in out
