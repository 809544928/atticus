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
    def __getitem__(self, key):
        return super().__getitem__(key)


@pytest.mark.asyncio
async def test_realtime_inspection_stats_preserves_feedback_report_count():
    start = datetime(2026, 4, 1, tzinfo=timezone.utc)
    end = datetime(2026, 4, 2, tzinfo=timezone.utc)

    fake_db = _FakeDB({
        "request_logs": _FakeCollection([
            [{"total_runs": 2, "error_count": 0, "success_count": 2, "unique_tasks": 1, "avg_duration_ms": 1000}],
            [],
            [],
            [],
            [{"total_discuss": 0, "unique_users": 0, "unique_reports": 0}],
            [],
            [],
        ]),
        "reports": _FakeCollection([
            [{
                "totals": [{"total_reports": 2, "adopted_reports": 2}],
                "adopted_tickets": [{"adopted_ticket_count": 1}],
                "by_version": [],
            }],
            [{"_id": "task-1", "report_count": 2, "adopted_report_count": 2, "feedback_report_count": 2}],
            [{"_id": "task-1", "tickets_in_window": 1, "first_adopted_tickets": 1}],
        ]),
    })

    store = StatsStore(db=fake_db)

    result = await store.realtime_inspection_stats(start, end)

    assert result["adoption"]["task_adoption"] == [
        {
            "task_id": "task-1",
            "report_count": 2,
            "scheduled_report_count": 2,
            "adopted_report_count": 2,
            "feedback_report_count": 2,
            "manual_feedback_count": 0,
            "adoption_rate": 1.0,
            "first_adoption_rate": 1.0,
        }
    ]
