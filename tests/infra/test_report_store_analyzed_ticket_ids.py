from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from atticus.infra.report_store import COLLECTION_NAME, ReportStore


class _Cursor:
    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows
        self.length: int | None = None

    async def to_list(self, length: int) -> list[dict]:
        self.length = length
        return self.rows


@pytest.mark.asyncio
async def test_list_analyzed_ticket_ids_filters_complete_reports_in_time_window() -> None:
    start = datetime(2026, 7, 9, tzinfo=timezone.utc)
    end = datetime(2026, 7, 10, tzinfo=timezone.utc)
    cursor = _Cursor([{"_id": 123}, {"_id": "456"}, {"_id": ""}, {"_id": None}])
    collection = MagicMock()
    collection.aggregate.return_value = cursor
    db = MagicMock()
    db.__getitem__.return_value = collection
    store = ReportStore.__new__(ReportStore)
    store.db = db

    result = await store.list_analyzed_ticket_ids(
        start_time=start,
        end_time=end,
        report_type=["alert_report"],
        limit=50,
    )

    assert result == ["123", "456"]
    db.__getitem__.assert_called_once_with(COLLECTION_NAME)
    pipeline = collection.aggregate.call_args.args[0]
    assert pipeline == [
        {
            "$match": {
                "ticket_id": {"$nin": [None, ""]},
                "content": {"$type": "string", "$regex": r"\S"},
                "report_type": {"$in": ["alert_report"]},
                "created_at": {"$gte": start, "$lte": end},
            }
        },
        {"$group": {"_id": "$ticket_id"}},
        {"$limit": 50},
    ]
    assert cursor.length == 50


@pytest.mark.asyncio
async def test_list_analyzed_ticket_ids_returns_empty_without_database() -> None:
    store = ReportStore.__new__(ReportStore)
    store.db = None

    result = await store.list_analyzed_ticket_ids(report_type=["alert_report"])

    assert result == []
