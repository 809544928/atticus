"""Tests for StatsStore.aggregate_by_business_line（按业务线单维聚合 + 标签筛选 + 兜底行）。"""

from datetime import datetime, timezone

import pytest

from atticus.infra.stats_store import StatsStore


class _FakeCursor:
    def __init__(self, rows):
        self.rows = rows

    async def to_list(self, length=None):
        return self.rows


class _FakeCollection:
    def __init__(self, aggregate_results):
        self.aggregate_results = list(aggregate_results)

    def aggregate(self, pipeline, allowDiskUse=False):
        if not self.aggregate_results:
            raise AssertionError("Unexpected aggregate() call")
        return _FakeCursor(self.aggregate_results.pop(0))


class _FakeDB(dict):
    pass


def _build_db(
    *,
    alert_by_group,
    inspection_by_agent,
    conversation_by_agent,
    alert_fb_rows,
    inspection_fb_rows,
    alert_cost_by_group=None,
    alert_cost_by_agent=None,
):
    """组装 fake db，按 aggregate_by_business_line 内部调用顺序排列结果。

    request_logs: [group_alert, alert_cost_by_group, alert_cost_by_agent, inspection, conversation]
    reports:      [alert_feedback_by_group, inspection_feedback_by_agent]
    """
    return _FakeDB(
        {
            "request_logs": _FakeCollection(
                [
                    alert_by_group,
                    alert_cost_by_group or [],
                    alert_cost_by_agent or [],
                    inspection_by_agent,
                    conversation_by_agent,
                ]
            ),
            "reports": _FakeCollection([alert_fb_rows, inspection_fb_rows]),
        }
    )


_START = datetime(2026, 4, 1, tzinfo=timezone.utc)
_END = datetime(2026, 4, 2, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_single_line_no_copy_count_and_total_cost():
    """业务线单选：agent 只归一个业务线，无复制计数；total_cost 真实汇总。"""
    db = _build_db(
        alert_by_group=[],
        inspection_by_agent=[{"_id": "agent-a", "count": 10}],
        conversation_by_agent=[],
        alert_fb_rows=[],
        inspection_fb_rows=[],
    )
    store = StatsStore(db=db)
    result = await store.aggregate_by_business_line(
        _START,
        _END,
        agent_line_map={"agent-a": "风控"},
        group_line_map={},
        cost_by_agent={"agent-a": 100.0},
    )
    rows = {r["business_line"]: r for r in result["rows"]}
    assert rows["风控"]["inspection_count"] == 10
    assert rows["风控"]["agent_count"] == 1
    assert rows["风控"]["llm_cost"] == 100.0
    assert result["total_cost"] == 100.0
    # 单业务线下不会出现别的业务线行
    assert set(rows.keys()) == {"风控"}


@pytest.mark.asyncio
async def test_alert_cost_attributed_by_group_not_agent():
    """告警花费按【告警组】归属（与告警次数同口径），非告警花费仍按 agent。

    场景：告警组 g7 属"基础架构"，但执行告警的 agent-default 属"未填业务线"。
    告警花费应算到"基础架构"（跟着组），而非 agent-default 的业务线。
    """
    db = _build_db(
        alert_by_group=[{"_id": "7", "count": 32}],
        inspection_by_agent=[{"_id": "agent-io", "count": 200}],
        conversation_by_agent=[],
        alert_fb_rows=[],
        inspection_fb_rows=[],
        # g7 告警花费 51.29（按组）
        alert_cost_by_group=[{"_id": "7", "cost": 51.29}],
        # agent-default 的告警花费 25.56（从其 cost_by_agent 里剥离，不进它的业务线）
        alert_cost_by_agent=[{"_id": "agent-default", "cost": 25.56}],
    )
    store = StatsStore(db=db)
    result = await store.aggregate_by_business_line(
        _START,
        _END,
        agent_line_map={"agent-io": "基础架构", "agent-default": None},
        group_line_map={"7": "基础架构"},
        # 全 source 花费：agent-io 纯巡检 200、agent-default 纯告警 25.56
        cost_by_agent={"agent-io": 200.0, "agent-default": 25.56},
    )
    rows = {r["business_line"]: r for r in result["rows"]}
    # 基础架构 = 巡检200(agent-io非告警) + 告警51.29(g7按组) = 251.29
    assert rows["基础架构"]["llm_cost"] == 251.29
    assert rows["基础架构"]["alert_analysis_count"] == 32
    # agent-default 的告警花费被剥离，其"未填业务线"行不含这 25.56
    assert "(未填业务线)" not in rows or rows["(未填业务线)"]["llm_cost"] == 0.0
    # total_cost = 落到行里的花费之和 = 251.29（缺 groupId 的告警此处无，故守恒）
    assert result["total_cost"] == 251.29


@pytest.mark.asyncio
async def test_no_line_row_for_missing_business_line():
    """缺失 / 空业务线的 agent / group → 归入 (未填业务线) 兜底行。"""
    db = _build_db(
        alert_by_group=[{"_id": "999", "count": 3}],
        inspection_by_agent=[{"_id": "agent-x", "count": 5}],
        conversation_by_agent=[],
        alert_fb_rows=[],
        inspection_fb_rows=[],
    )
    store = StatsStore(db=db)
    result = await store.aggregate_by_business_line(
        _START,
        _END,
        agent_line_map={"agent-x": None},  # 未填业务线
        group_line_map={"999": ""},  # 空串也归兜底
        cost_by_agent={},
    )
    rows = {r["business_line"]: r for r in result["rows"]}
    assert StatsStore.NO_LINE_ROW in rows
    assert rows[StatsStore.NO_LINE_ROW]["alert_analysis_count"] == 3
    assert rows[StatsStore.NO_LINE_ROW]["inspection_count"] == 5


@pytest.mark.asyncio
async def test_tags_filter_excludes_unmatched():
    """tags_filter：仅统计 tags 含任一筛选值的 agent / group。"""
    db = _build_db(
        alert_by_group=[],
        inspection_by_agent=[
            {"_id": "agent-a", "count": 10},
            {"_id": "agent-b", "count": 20},
        ],
        conversation_by_agent=[],
        alert_fb_rows=[],
        inspection_fb_rows=[],
    )
    store = StatsStore(db=db)
    result = await store.aggregate_by_business_line(
        _START,
        _END,
        agent_line_map={"agent-a": "风控", "agent-b": "风控"},
        group_line_map={},
        cost_by_agent={"agent-a": 100.0, "agent-b": 200.0},
        agent_tag_map={"agent-a": ["印尼"], "agent-b": ["墨西哥"]},
        group_tag_map={},
        tags_filter=["印尼"],
    )
    rows = {r["business_line"]: r for r in result["rows"]}
    # 只有 agent-a（含「印尼」）计入
    assert rows["风控"]["inspection_count"] == 10
    assert rows["风控"]["agent_count"] == 1
    assert result["total_cost"] == 100.0


@pytest.mark.asyncio
async def test_feedback_rate_null_when_no_denominator():
    """分母为 0 → 反馈率 None。"""
    db = _build_db(
        alert_by_group=[],
        inspection_by_agent=[{"_id": "agent-a", "count": 1}],
        conversation_by_agent=[],
        alert_fb_rows=[],
        inspection_fb_rows=[],
    )
    store = StatsStore(db=db)
    result = await store.aggregate_by_business_line(
        _START,
        _END,
        agent_line_map={"agent-a": "风控"},
        group_line_map={},
        cost_by_agent={},
    )
    row = next(r for r in result["rows"] if r["business_line"] == "风控")
    assert row["alert_feedback_rate"] is None
    assert row["inspection_feedback_rate"] is None


@pytest.mark.asyncio
async def test_feedback_rate_computed():
    """巡检反馈率 = feedback / total。"""
    db = _build_db(
        alert_by_group=[],
        inspection_by_agent=[{"_id": "agent-a", "count": 4}],
        conversation_by_agent=[],
        alert_fb_rows=[],
        inspection_fb_rows=[{"_id": "agent-a", "total": 4, "feedback": 1}],
    )
    store = StatsStore(db=db)
    result = await store.aggregate_by_business_line(
        _START,
        _END,
        agent_line_map={"agent-a": "风控"},
        group_line_map={},
        cost_by_agent={},
    )
    row = next(r for r in result["rows"] if r["business_line"] == "风控")
    assert row["inspection_feedback_rate"] == 0.25


@pytest.mark.asyncio
async def test_no_line_row_pinned_to_bottom_regardless_of_sort():
    """(未填业务线) 始终在普通行之后，不受 sort 影响。"""
    db = _build_db(
        alert_by_group=[{"_id": "999", "count": 100}],  # 未填业务线
        inspection_by_agent=[{"_id": "agent-a", "count": 1}],
        conversation_by_agent=[],
        alert_fb_rows=[],
        inspection_fb_rows=[],
    )
    store = StatsStore(db=db)
    result = await store.aggregate_by_business_line(
        _START,
        _END,
        agent_line_map={"agent-a": "风控"},
        group_line_map={},  # group 999 未填业务线
        cost_by_agent={"agent-a": 50.0},
        sort_by="llm_cost",
        sort_order="desc",
    )
    lines = [r["business_line"] for r in result["rows"]]
    normal = [t for t in lines if t != StatsStore.NO_LINE_ROW]
    specials = [t for t in lines if t == StatsStore.NO_LINE_ROW]
    assert lines == normal + specials
    assert lines.index(StatsStore.NO_LINE_ROW) > lines.index("风控")
