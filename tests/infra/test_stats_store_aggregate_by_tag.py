"""Tests for StatsStore.aggregate_by_tag（按标签聚合 + 重复计数 + 空标签兜底）。"""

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
    """按 aggregate_by_tag 内部调用顺序排列结果（与业务线聚合同源）。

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
async def test_multi_tag_duplicate_count():
    """一个 agent 有多个标签 → 每个标签行各全量计一次（重复计数）。"""
    db = _build_db(
        alert_by_group=[],
        inspection_by_agent=[{"_id": "agent-a", "count": 10}],
        conversation_by_agent=[],
        alert_fb_rows=[],
        inspection_fb_rows=[],
    )
    store = StatsStore(db=db)
    result = await store.aggregate_by_tag(
        _START,
        _END,
        agent_line_map={"agent-a": "风控"},
        group_line_map={},
        agent_tag_map={"agent-a": ["印尼", "墨西哥"]},
        group_tag_map={},
        cost_by_agent={"agent-a": 100.0},
    )
    rows = {r["tag"]: r for r in result["rows"]}
    # 两个标签行各计一次
    assert rows["印尼"]["inspection_count"] == 10
    assert rows["墨西哥"]["inspection_count"] == 10
    assert rows["印尼"]["agent_count"] == 1
    assert rows["墨西哥"]["agent_count"] == 1
    assert rows["印尼"]["llm_cost"] == 100.0
    assert rows["墨西哥"]["llm_cost"] == 100.0
    # total_cost 按 agent 去重，不随标签放大
    assert result["total_cost"] == 100.0


@pytest.mark.asyncio
async def test_untagged_row_for_empty_tags():
    """无标签的对象归入 (未打标签) 兜底行，并钉表尾。"""
    db = _build_db(
        alert_by_group=[],
        inspection_by_agent=[
            {"_id": "agent-a", "count": 5},
            {"_id": "agent-b", "count": 7},
        ],
        conversation_by_agent=[],
        alert_fb_rows=[],
        inspection_fb_rows=[],
    )
    store = StatsStore(db=db)
    result = await store.aggregate_by_tag(
        _START,
        _END,
        agent_line_map={"agent-a": "风控", "agent-b": "风控"},
        group_line_map={},
        agent_tag_map={"agent-a": ["印尼"], "agent-b": []},
        group_tag_map={},
        cost_by_agent={},
    )
    rows = {r["tag"]: r for r in result["rows"]}
    assert StatsStore.UNTAGGED_ROW in rows
    assert rows[StatsStore.UNTAGGED_ROW]["inspection_count"] == 7
    assert rows["印尼"]["inspection_count"] == 5
    # (未打标签) 钉表尾
    tags = [r["tag"] for r in result["rows"]]
    assert tags[-1] == StatsStore.UNTAGGED_ROW


@pytest.mark.asyncio
async def test_business_lines_filter_restricts_objects():
    """business_lines 过滤：仅展开属于这些业务线的对象到标签行。"""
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
    result = await store.aggregate_by_tag(
        _START,
        _END,
        agent_line_map={"agent-a": "风控", "agent-b": "基础架构"},
        group_line_map={},
        agent_tag_map={"agent-a": ["印尼"], "agent-b": ["印尼"]},
        group_tag_map={},
        cost_by_agent={},
        business_lines=["风控"],
    )
    rows = {r["tag"]: r for r in result["rows"]}
    # 只有 agent-a（风控）计入"印尼"标签
    assert rows["印尼"]["inspection_count"] == 10
    assert rows["印尼"]["agent_count"] == 1


@pytest.mark.asyncio
async def test_group_multi_tag_alert_count_duplicated():
    """值班组多标签 → 告警次数在各标签行重复计数。"""
    db = _build_db(
        alert_by_group=[{"_id": "g1", "count": 30}],
        inspection_by_agent=[],
        conversation_by_agent=[],
        alert_fb_rows=[],
        inspection_fb_rows=[],
    )
    store = StatsStore(db=db)
    result = await store.aggregate_by_tag(
        _START,
        _END,
        agent_line_map={},
        group_line_map={"g1": "运维"},
        agent_tag_map={},
        group_tag_map={"g1": ["核心链路", "印尼"]},
        cost_by_agent={},
    )
    rows = {r["tag"]: r for r in result["rows"]}
    assert rows["核心链路"]["alert_analysis_count"] == 30
    assert rows["印尼"]["alert_analysis_count"] == 30


# ─────────────────────────── list_request_logs ────────────────────────────


class _FakeFindCursor:
    def __init__(self, docs):
        self._docs = docs

    def sort(self, *a, **k):
        return self

    def skip(self, n):
        return self

    def limit(self, n):
        self._docs = self._docs[:n]
        return self

    async def to_list(self, length=None):
        return self._docs


class _FakeFindCollection:
    def __init__(self, docs):
        self.docs = docs
        self.last_filter = None
        self.last_projection = None

    def find(self, filt, projection=None):
        self.last_filter = filt
        self.last_projection = projection
        return _FakeFindCursor(list(self.docs))

    async def count_documents(self, filt):
        return len(self.docs)


@pytest.mark.asyncio
async def test_list_request_logs_filter_and_return():
    """list_request_logs：source/group/agent 进 filter，返回 (docs, total)。"""
    coll = _FakeFindCollection(
        [
            {"trace_id": "t1", "query": "q1", "timestamp": _START},
            {"trace_id": "t2", "query": "q2", "timestamp": _END},
        ]
    )
    db = _FakeDB({"request_logs": coll})
    store = StatsStore(db=db)
    docs, total = await store.list_request_logs(
        sources=["alert_analysis", "alert_reanalyze"],
        group_id="g1",
        start=_START,
        end=_END,
        limit=50,
    )
    assert total == 2
    assert len(docs) == 2
    assert coll.last_filter["source"] == {"$in": ["alert_analysis", "alert_reanalyze"]}
    assert coll.last_filter["metadata.groupId"] == "g1"
    assert coll.last_filter["timestamp"] == {"$gte": _START, "$lt": _END}


@pytest.mark.asyncio
async def test_list_request_logs_limit_applied():
    """limit 生效：只返回前 N 条，但 total 为全量计数。"""
    coll = _FakeFindCollection(
        [{"trace_id": f"t{i}", "timestamp": _START} for i in range(10)]
    )
    db = _FakeDB({"request_logs": coll})
    store = StatsStore(db=db)
    docs, total = await store.list_request_logs(
        sources=["inspection"], task_id="task-1", limit=3
    )
    assert total == 10
    assert len(docs) == 3
    assert coll.last_filter["metadata.task_id"] == "task-1"
