"""Tests for builtin_capability (两步式判定, Step 2 代码硬阈值 + FastTaskAgent 生成 reason)."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from atticus.infra.builtin_capability import (
    BUILTIN_CAPABILITIES,
    Classification,
    ToolInfo,
    classify_mcp_tools,
    judge_mcp_duplicate,
)


def test_builtin_capabilities_derived_from_tool_assembly():
    """内置能力清单是从 tool_assembly.BIZ_BASED_TOOL_SOURCES 动态派生，
    应当严格等于其中所有非 dynamic 的 source。"""
    from atticus.agents.prompt_template.tool_assembly import (
        BIZ_BASED_TOOL_SOURCES,
    )

    expected_keys = {src.key for src in BIZ_BASED_TOOL_SOURCES if not src.is_dynamic_per_biz}
    actual_keys = {c.key for c in BUILTIN_CAPABILITIES}
    assert actual_keys == expected_keys


def test_builtin_capabilities_excludes_dynamic_per_biz_sources():
    """`biz_metrics` / `biz_mcp` 是业务级动态 source，不应进入去重判定清单。"""
    keys = {c.key for c in BUILTIN_CAPABILITIES}
    assert "biz_metrics" not in keys
    assert "biz_mcp" not in keys


def test_builtin_capability_descriptions_are_substantial():
    """质量守门：避免新增能力时留空或占位描述（LLM 分类依赖 description）。

    阈值 50 个字符 / 字，是人为下限：一句中文短句即可达到。
    如果本断言失败，请到 tool_assembly.py 为对应 ToolSourceMeta 补全 description。
    """
    for cap in BUILTIN_CAPABILITIES:
        assert cap.key, "capability key must be non-empty"
        assert cap.display_name, f"{cap.key}: display_name must be non-empty"
        assert len(cap.description) >= 50, (
            f"{cap.key}: description too short ({len(cap.description)} chars); "
            "请在 tool_assembly.py 中补全。"
        )


def _make_agent(*, run=None):
    """Build a MagicMock FastTaskAgent instance with mocked async ``run`` method."""
    instance = MagicMock()
    instance.run = AsyncMock(return_value=run if run is not None else "")
    return instance


def _classifications_json(items: list[dict]) -> str:
    return json.dumps({"classifications": items}, ensure_ascii=False)


class TestClassifyMcpTools:

    @pytest.mark.asyncio
    async def test_empty_tools_returns_empty(self):
        assert await classify_mcp_tools([]) == []

    @pytest.mark.asyncio
    async def test_raises_when_agent_returns_empty(self):
        """FastTaskAgent.run 返回空字符串（LLM 不可用或 FastTaskAgent 内部吞了异常）→ RuntimeError."""
        agent = _make_agent(run="")
        with patch("atticus.agents.internal.FastTaskAgent", return_value=agent):
            with pytest.raises(RuntimeError):
                await classify_mcp_tools([ToolInfo(name="t", description="d")])

    @pytest.mark.asyncio
    async def test_raises_when_agent_returns_invalid_json(self):
        """模型返回非 JSON（例如 YAML / Markdown 列表）→ RuntimeError，避免污染调用方。"""
        agent = _make_agent(run="- name: t\n  capability: null")
        with patch("atticus.agents.internal.FastTaskAgent", return_value=agent):
            with pytest.raises(RuntimeError):
                await classify_mcp_tools([ToolInfo(name="t", description="d")])

    @pytest.mark.asyncio
    async def test_raises_when_agent_returns_schema_mismatch(self):
        """JSON 合法但顶层结构不匹配 _ClassificationList → RuntimeError."""
        agent = _make_agent(run=json.dumps({"items": []}))
        with patch("atticus.agents.internal.FastTaskAgent", return_value=agent):
            with pytest.raises(RuntimeError):
                await classify_mcp_tools([ToolInfo(name="t")])

    @pytest.mark.asyncio
    async def test_raises_when_agent_throws(self):
        """FastTaskAgent.run 抛异常（极少见，通常它会吞掉）→ 转成 RuntimeError."""
        agent = MagicMock()
        agent.run = AsyncMock(side_effect=RuntimeError("boom"))
        with patch("atticus.agents.internal.FastTaskAgent", return_value=agent):
            with pytest.raises(RuntimeError):
                await classify_mcp_tools([ToolInfo(name="t", description="d")])

    @pytest.mark.asyncio
    async def test_classify_happy_path(self):
        """Agent 返回 JSON 字符串 → 按名字匹配原 tool 返回."""
        payload = _classifications_json([
            {"name": "get_logs", "capability": "log", "reason": "log query"},
            {"name": "mystery", "capability": None, "reason": "unknown"},
        ])
        agent = _make_agent(run=payload)
        with patch("atticus.agents.internal.FastTaskAgent", return_value=agent):
            result = await classify_mcp_tools([
                ToolInfo(name="get_logs", description="query business logs"),
                ToolInfo(name="mystery", description=""),
            ])

        assert len(result) == 2
        assert result[0].capability == "log"
        assert result[1].capability is None
        agent.run.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_classify_handles_markdown_code_fence(self):
        """Agent 把 JSON 套在 ```json ... ``` 代码围栏中也能解析."""
        payload = (
            "```json\n"
            + _classifications_json([
                {"name": "t1", "capability": "log", "reason": "x"},
            ])
            + "\n```"
        )
        agent = _make_agent(run=payload)
        with patch("atticus.agents.internal.FastTaskAgent", return_value=agent):
            result = await classify_mcp_tools([ToolInfo(name="t1")])

        assert result[0].capability == "log"

    @pytest.mark.asyncio
    async def test_unknown_capability_key_is_nulled(self):
        """Agent 返回不在内置清单中的 capability → 视为 None."""
        payload = _classifications_json([
            {"name": "t1", "capability": "nonsense_key", "reason": "?"},
        ])
        agent = _make_agent(run=payload)
        with patch("atticus.agents.internal.FastTaskAgent", return_value=agent):
            result = await classify_mcp_tools([ToolInfo(name="t1")])

        assert result[0].capability is None

    @pytest.mark.asyncio
    async def test_missing_tool_in_agent_output_is_nulled(self):
        """Agent 漏报某个 tool → 补齐一条 capability=None."""
        payload = _classifications_json([
            {"name": "only_one", "capability": "log", "reason": "x"},
        ])
        agent = _make_agent(run=payload)
        with patch("atticus.agents.internal.FastTaskAgent", return_value=agent):
            result = await classify_mcp_tools([
                ToolInfo(name="only_one"),
                ToolInfo(name="forgotten"),
            ])

        assert [c.name for c in result] == ["only_one", "forgotten"]
        assert result[1].capability is None


class TestJudgeMcpDuplicate:
    """Step 2 采用"代码硬阈值 + FastTaskAgent 仅写 reason"的策略。"""

    @staticmethod
    def _cls(name: str, cap: str | None) -> Classification:
        return Classification(name=name, capability=cap, reason="")

    @staticmethod
    def _tool(name: str) -> ToolInfo:
        return ToolInfo(name=name, description="")

    @pytest.mark.asyncio
    async def test_empty_classifications_returns_not_duplicate(self):
        """无任何 tool → 不调 Agent，直接非 duplicate。"""
        with patch("atticus.agents.internal.FastTaskAgent") as M:
            result = await judge_mcp_duplicate("m", [], [])
        assert result.duplicate is False
        assert M.called is False

    @pytest.mark.asyncio
    async def test_all_null_classifications_returns_not_duplicate(self):
        """全部未命中任何内置能力 → 非 duplicate，不调 Agent。"""
        cls = [self._cls("t1", None), self._cls("t2", None)]
        tools = [self._tool("t1"), self._tool("t2")]
        with patch("atticus.agents.internal.FastTaskAgent") as M:
            result = await judge_mcp_duplicate("m", tools, cls)
        assert result.duplicate is False
        assert M.called is False

    @pytest.mark.asyncio
    async def test_hit_ratio_below_threshold_returns_not_duplicate(self):
        """命中比例 < 70% → 非 duplicate，不调 Agent。"""
        cls = [
            self._cls("t1", "log"),
            self._cls("t2", None),
            self._cls("t3", None),
            self._cls("t4", None),
        ]
        tools = [self._tool(c.name) for c in cls]
        with patch("atticus.agents.internal.FastTaskAgent") as M:
            result = await judge_mcp_duplicate("m", tools, cls)
        assert result.duplicate is False
        assert M.called is False
        assert "1/4" in result.reason

    @pytest.mark.asyncio
    async def test_hit_ratio_at_threshold_is_duplicate(self):
        """命中比例 == 70% → duplicate=true，调 Agent 写 reason。"""
        cls = [self._cls(f"t{i}", "log") for i in range(7)] + [
            self._cls("x1", None), self._cls("x2", None), self._cls("x3", None),
        ]
        tools = [self._tool(c.name) for c in cls]

        agent = _make_agent(run="核心已覆盖")
        with patch("atticus.agents.internal.FastTaskAgent", return_value=agent):
            result = await judge_mcp_duplicate("m", tools, cls)

        assert result.duplicate is True
        assert result.reason == "核心已覆盖"
        agent.run.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_hit_ratio_well_above_threshold_is_duplicate(self):
        """94% 命中 → duplicate=true。"""
        cls = [self._cls(f"t{i}", "topology") for i in range(17)] + [
            self._cls("odd", None),
        ]
        tools = [self._tool(c.name) for c in cls]

        agent = _make_agent(run="整体覆盖")
        with patch("atticus.agents.internal.FastTaskAgent", return_value=agent):
            result = await judge_mcp_duplicate("m", tools, cls)

        assert result.duplicate is True
        assert "整体覆盖" in result.reason

    @pytest.mark.asyncio
    async def test_duplicate_falls_back_to_template_on_empty_reason(self):
        """FastTaskAgent.run 返回空字符串（含 LLM 未配置 / 底层异常的情况）→ 模板兜底。"""
        cls = [self._cls(f"t{i}", "log") for i in range(8)]
        tools = [self._tool(c.name) for c in cls]

        agent = _make_agent(run="   ")
        with patch("atticus.agents.internal.FastTaskAgent", return_value=agent):
            result = await judge_mcp_duplicate("m", tools, cls)

        assert result.duplicate is True
        assert "8 个工具" in result.reason
        assert "核心功能已被平台工具覆盖" in result.reason

    @pytest.mark.asyncio
    async def test_duplicate_falls_back_to_template_when_agent_throws(self):
        """Agent.run 抛异常（极少见，通常 FastTaskAgent 自己会吞）→ 模板兜底。"""
        cls = [self._cls(f"t{i}", "log") for i in range(8)]
        tools = [self._tool(c.name) for c in cls]

        agent = MagicMock()
        agent.run = AsyncMock(side_effect=RuntimeError("boom"))
        with patch("atticus.agents.internal.FastTaskAgent", return_value=agent):
            result = await judge_mcp_duplicate("m", tools, cls)

        assert result.duplicate is True
        assert "8 个工具" in result.reason

    @pytest.mark.asyncio
    async def test_top_capability_picks_most_frequent(self):
        """多 capability 混合时，以命中最多的为主；统计传给 Agent 的也是该 capability。"""
        cls = (
            [self._cls(f"a{i}", "log") for i in range(8)]
            + [self._cls("b1", "apm"), self._cls("b2", "apm")]
        )
        tools = [self._tool(c.name) for c in cls]

        agent = _make_agent(run="日志重合")
        with patch("atticus.agents.internal.FastTaskAgent", return_value=agent):
            result = await judge_mcp_duplicate("m", tools, cls)

        assert result.duplicate is True
        assert "日志重合" in result.reason
        # 传给 Agent 的 user message 应体现 8/10 命中 log
        call_kwargs = agent.run.await_args.kwargs
        assert "log" in call_kwargs["query"]
        assert "8 个" in call_kwargs["query"]

    @pytest.mark.asyncio
    async def test_reason_truncated_to_128_chars(self):
        """Agent 返回超长文案 → 截断到 128 汉字。"""
        cls = [self._cls(f"t{i}", "log") for i in range(8)]
        tools = [self._tool(c.name) for c in cls]

        long_text = "重" * 300
        agent = _make_agent(run=long_text)
        with patch("atticus.agents.internal.FastTaskAgent", return_value=agent):
            result = await judge_mcp_duplicate("m", tools, cls)

        assert result.duplicate is True
        assert len(result.reason) == 128
