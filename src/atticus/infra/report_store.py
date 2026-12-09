"""MongoDB store for analysis / inspection reports.

Each write creates a new document; readers fetch the latest by created_at.
When no document exists in the ``reports`` collection, queries automatically
fall back to ``request_logs`` for historical data compatibility.
"""

import logging
from datetime import datetime
from typing import Any, Optional

from atticus.infra.database import get_mongo_database
from atticus.infra.timezone import now_utc
from atticus.infra.trace_id_util import generate_uuid

logger = logging.getLogger(__name__)

COLLECTION_NAME = "reports"

_REPORT_TYPE_TO_SOURCE = {
    "alert_report": ["alert_analyze", "alert_analysis", "alert_reanalyze"],
    "inspection": ["inspection"],
    "quality_risk": ["quality_risk"],
}


def _generate_report_id() -> str:
    return generate_uuid(prefix="rpt")


def _request_log_to_report(doc: dict[str, Any]) -> dict[str, Any]:
    """Normalize a request_logs document to look like a reports document."""
    return {
        "ticket_id": doc.get("ticket_id", ""),
        "task_id": doc.get("metadata", {}).get("task_id", ""),
        "trace_id": doc.get("trace_id", ""),
        "report_type": "",
        "content": doc.get("answer", ""),
        "session_id": doc.get("session_id", ""),
        "agent_name": doc.get("agent_name", ""),
        "created_by": doc.get("user_id"),
        "metadata": doc.get("metadata", {}),
        "created_at": doc.get("timestamp"),
        "updated_at": doc.get("updated_at"),
        "_from_request_logs": True,
    }


class ReportStore:
    """CRUD operations on the reports collection."""

    def __init__(self) -> None:
        self.db = get_mongo_database()

    async def ensure_indexes(self) -> None:
        if self.db is None:
            return
        collection = self.db[COLLECTION_NAME]
        try:
            await collection.create_index("report_id", unique=True)
            await collection.create_index(
                [("ticket_id", 1), ("report_type", 1), ("created_at", -1)]
            )
            await collection.create_index([("task_id", 1), ("report_type", 1), ("created_at", -1)])
            await collection.create_index("trace_id")
            await collection.create_index(
                [("report_type", 1), ("report_feedback", 1), ("report_feedback_at", -1)],
                name="report_type_feedback",
                sparse=True,
            )
            logger.debug("ReportStore indexes ensured")
        except Exception as e:
            logger.warning("Failed to create report indexes: %s", e)

    async def create_report(
        self,
        ticket_id: str,
        trace_id: str,
        report_type: str,
        content: str,
        session_id: str,
        agent_name: str = "",
        task_id: Optional[str] = None,
        created_by: Optional[str] = None,
        metadata: Optional[dict[str, Any]] = None,
        created_at: Optional[datetime] = None,
        run_mode: Optional[str] = None,
    ) -> tuple[Optional[str], bool]:
        """Create or update a report (idempotent on trace_id + report_type).

        If a report with the same trace_id and report_type already exists,
        its content and updated_at are refreshed. Otherwise a new document
        is inserted.

        Returns ``(report_id, is_new)`` — *is_new* is True when a brand-new
        document was inserted (first write for this trace_id + report_type).
        ``created_at`` overrides the insert timestamp — useful for
        back-filling reports from historical request_logs.
        """
        if self.db is None:
            logger.warning("MongoDB not configured, report not created")
            return None, False

        collection = self.db[COLLECTION_NAME]
        now = now_utc()
        report_id = _generate_report_id()

        try:
            existing = await collection.find_one(
                {"trace_id": trace_id, "report_type": report_type},
                {"report_id": 1},
            )
            is_new = existing is None

            set_on_insert: dict[str, Any] = {
                "report_id": report_id,
                "ticket_id": ticket_id,
                "task_id": task_id or "",
                "report_type": report_type,
                "trace_id": trace_id,
                "agent_name": agent_name or "",
                "created_by": created_by,
                "metadata": metadata or {},
                "created_at": created_at or now,
            }
            if run_mode:
                # Only stored on insert — re-writing the same trace's report
                # keeps the original run_mode (the run cannot change mid-flight).
                set_on_insert["run_mode"] = run_mode

            result = await collection.find_one_and_update(
                {"trace_id": trace_id, "report_type": report_type},
                {
                    "$set": {
                        "content": content,
                        "session_id": session_id,
                        "updated_at": now,
                    },
                    "$setOnInsert": set_on_insert,
                },
                upsert=True,
                return_document=True,
            )
            actual_id = result.get("report_id", report_id) if result else report_id
            logger.info(
                "Report upserted: report_id=%s, ticket_id=%s, type=%s, is_new=%s",
                actual_id,
                ticket_id,
                report_type,
                is_new,
            )
            return actual_id, is_new
        except Exception as e:
            logger.error("Failed to create report: %s", e)
            return None, False

    async def _fallback_from_request_logs(
        self,
        ticket_id: str,
        report_type: Optional[list[str]] = None,
    ) -> Optional[dict[str, Any]]:
        """Fall back to request_logs for historical data."""
        if self.db is None:
            return None
        source_filter: list[str] = []
        for rt in report_type or []:
            source_filter.extend(_REPORT_TYPE_TO_SOURCE.get(rt, []))
        if not source_filter:
            return None
        collection = self.db["request_logs"]
        try:
            query: dict[str, Any] = {
                "ticket_id": ticket_id,
                "source": {"$in": source_filter},
            }
            doc = await collection.find_one(query, sort=[("updated_at", -1)])
            if doc:
                return _request_log_to_report(doc)
            return None
        except Exception as e:
            logger.warning("Fallback to request_logs failed for ticket %s: %s", ticket_id, e)
            return None

    async def get_latest_report(
        self,
        ticket_id: str,
        report_type: Optional[list[str]] = None,
    ) -> Optional[dict[str, Any]]:
        """Get the latest report for a ticket_id, optionally filtered by report_type.

        Falls back to request_logs for historical data when no report is found.
        """
        if self.db is None or not ticket_id:
            return None
        collection = self.db[COLLECTION_NAME]
        query: dict[str, Any] = {"ticket_id": ticket_id}
        if report_type:
            query["report_type"] = {"$in": report_type}
        try:
            doc = await collection.find_one(query, sort=[("created_at", -1)])
            if doc:
                return doc
        except Exception as e:
            logger.error("Failed to get latest report for ticket %s: %s", ticket_id, e)

        return await self._fallback_from_request_logs(ticket_id, report_type)

    async def get_latest_reports_by_ticket_ids(
        self,
        ticket_ids: list[str],
        report_type: Optional[list[str]] = None,
    ) -> dict[str, dict[str, Any]]:
        """Batch-get latest reports keyed by ticket_id."""
        if self.db is None or not ticket_ids:
            return {}
        collection = self.db[COLLECTION_NAME]
        query: dict[str, Any] = {"ticket_id": {"$in": ticket_ids}}
        if report_type:
            query["report_type"] = {"$in": report_type}
        pipeline = [
            {"$match": query},
            {"$sort": {"ticket_id": 1, "created_at": -1}},
            {"$group": {"_id": "$ticket_id", "doc": {"$first": "$$ROOT"}}},
        ]
        try:
            rows = await collection.aggregate(pipeline).to_list(length=max(len(ticket_ids), 1))
            latest = {row["_id"]: row["doc"] for row in rows if row.get("_id") and row.get("doc")}
        except Exception as e:
            logger.error(
                "Failed to batch-get latest reports for %d tickets: %s",
                len(ticket_ids),
                e,
                exc_info=True,
            )
            latest = {}

        if len(latest) == len(ticket_ids):
            return latest

        for ticket_id in ticket_ids:
            if ticket_id in latest:
                continue
            fallback = await self._fallback_from_request_logs(ticket_id, report_type)
            if fallback:
                latest[ticket_id] = fallback
        return latest

    async def get_latest_report_by_task(
        self,
        task_id: str,
        report_type: Optional[list[str]] = None,
    ) -> Optional[dict[str, Any]]:
        """Get the latest report for a task_id (inspection scenario)."""
        if self.db is None or not task_id:
            return None
        collection = self.db[COLLECTION_NAME]
        query: dict[str, Any] = {"task_id": task_id}
        if report_type:
            query["report_type"] = {"$in": report_type}
        try:
            return await collection.find_one(query, sort=[("created_at", -1)])
        except Exception as e:
            logger.error("Failed to get latest report for task %s: %s", task_id, e)
            return None

    async def update_report_content(self, trace_id: str, content: str) -> bool:
        """Update the content of the report matching trace_id.

        Used to fill in a placeholder report (content='') once the agent finishes.
        Returns True on success.
        """
        if self.db is None or not trace_id:
            return False
        collection = self.db[COLLECTION_NAME]
        try:
            doc = await collection.find_one_and_update(
                {"trace_id": trace_id},
                {"$set": {"content": content, "updated_at": now_utc()}},
                sort=[("created_at", -1)],
            )
            if doc:
                logger.info("Report content updated for trace_id=%s", trace_id)
                return True
            return False
        except Exception as e:
            logger.error("Failed to update report content for trace %s: %s", trace_id, e)
            return False

    async def list_versions(
        self,
        ticket_id: str,
        report_type: Optional[list[str]] = None,
    ) -> list[dict[str, Any]]:
        """List all report versions for a ticket, sorted by created_at ASC.

        Returns a list of dicts with keys:
        report_id, created_at, created_by, agent_name, trace_id, session_id.
        """
        if self.db is None or not ticket_id:
            return []
        collection = self.db[COLLECTION_NAME]
        query: dict[str, Any] = {"ticket_id": ticket_id}
        if report_type:
            query["report_type"] = {"$in": report_type}
        try:
            cursor = collection.find(
                query,
                {
                    "_id": 0,
                    "report_id": 1,
                    "created_at": 1,
                    "created_by": 1,
                    "agent_name": 1,
                    "trace_id": 1,
                    "session_id": 1,
                    "report_feedback": 1,
                },
            ).sort("created_at", 1)
            return await cursor.to_list(length=500)
        except Exception as e:
            logger.error("Failed to list versions for ticket %s: %s", ticket_id, e)
            return []

    async def count_reports(
        self,
        ticket_id: str,
        report_type: Optional[list[str]] = None,
    ) -> int:
        """Count the total number of reports for a ticket_id."""
        if self.db is None or not ticket_id:
            return 0
        collection = self.db[COLLECTION_NAME]
        query: dict[str, Any] = {"ticket_id": ticket_id}
        if report_type:
            query["report_type"] = {"$in": report_type}
        try:
            return await collection.count_documents(query)
        except Exception as e:
            logger.error("Failed to count reports for ticket %s: %s", ticket_id, e)
            return 0

    async def get_report_by_id(self, report_id: str) -> Optional[dict[str, Any]]:
        """Get a specific report by report_id."""
        if self.db is None or not report_id:
            return None
        collection = self.db[COLLECTION_NAME]
        try:
            return await collection.find_one({"report_id": report_id})
        except Exception as e:
            logger.error("Failed to get report %s: %s", report_id, e)
            return None

    async def get_report_by_trace(
        self,
        trace_id: str,
        report_type: Optional[list[str]] = None,
    ) -> Optional[dict[str, Any]]:
        """Get the latest report for a specific trace_id, optionally filtered by report_type."""
        if self.db is None or not trace_id:
            return None
        collection = self.db[COLLECTION_NAME]
        query: dict[str, Any] = {"trace_id": trace_id}
        if report_type:
            query["report_type"] = {"$in": report_type}
        try:
            return await collection.find_one(query, sort=[("created_at", -1)])
        except Exception as e:
            logger.error("Failed to get report by trace_id %s: %s", trace_id, e)
            return None

    async def count_inspection_feedback_stats(
        self,
        task_id: str,
        start_time: Optional[datetime] = None,
    ) -> tuple[int, int]:
        """统计某巡检任务在 start_time 之后的报告总数与已反馈数。

        Returns (total_reports, feedback_count).
        已反馈指 report_feedback 为 useful 或 not_useful。
        """
        if self.db is None:
            return 0, 0
        collection = self.db[COLLECTION_NAME]
        filt: dict[str, Any] = {
            "task_id": task_id,
            "report_type": "inspection",
        }
        if start_time:
            filt["created_at"] = {"$gte": start_time}
        try:
            pipeline = [
                {"$match": filt},
                {
                    "$group": {
                        "_id": None,
                        "total": {"$sum": 1},
                        "feedback_count": {
                            "$sum": {
                                "$cond": [
                                    {
                                        "$in": [
                                            "$report_feedback",
                                            ["useful", "not_useful"],
                                        ]
                                    },
                                    1,
                                    0,
                                ]
                            }
                        },
                    }
                },
            ]
            cursor = collection.aggregate(pipeline)
            results = await cursor.to_list(length=1)
            if results:
                return results[0]["total"], results[0]["feedback_count"]
            return 0, 0
        except Exception as e:
            logger.error("Failed to count_inspection_feedback_stats: %s", e)
            return 0, 0

    async def list_feedback_ticket_ids(
        self,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
        report_type: Optional[list[str]] = None,
        limit: int = 2000,
    ) -> list[str]:
        """列出在时间窗内有反馈的去重 ticket_id。

        已反馈指 ``report_feedback`` 为 ``useful`` 或 ``not_useful``。
        时间窗按报告 ``created_at`` 过滤；值班组收敛由上游 rhino 的 groupId
        交集完成（reports 集合不存 groupId）。``limit`` 为防御性上限，
        超出时只返回前 ``limit`` 个（正常业务量级远低于此）。
        """
        if self.db is None:
            return []
        collection = self.db[COLLECTION_NAME]
        match: dict[str, Any] = {
            "report_feedback": {"$in": ["useful", "not_useful"]},
            "ticket_id": {"$nin": [None, ""]},
        }
        if report_type:
            match["report_type"] = {"$in": report_type}
        created_at: dict[str, Any] = {}
        if start_time:
            created_at["$gte"] = start_time
        if end_time:
            created_at["$lte"] = end_time
        if created_at:
            match["created_at"] = created_at
        try:
            pipeline = [
                {"$match": match},
                {"$group": {"_id": "$ticket_id"}},
                {"$limit": max(limit, 1)},
            ]
            rows = await collection.aggregate(pipeline).to_list(length=max(limit, 1))
            return [row["_id"] for row in rows if row.get("_id")]
        except Exception as e:
            logger.error("Failed to list_feedback_ticket_ids: %s", e)
            return []

    async def list_analyzed_ticket_ids(
        self,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
        report_type: Optional[list[str]] = None,
        limit: int = 2000,
    ) -> list[str]:
        """列出时间窗内已产出非空报告的去重 ticket_id。"""
        if self.db is None:
            return []
        collection = self.db[COLLECTION_NAME]
        match: dict[str, Any] = {
            "ticket_id": {"$nin": [None, ""]},
            "content": {"$type": "string", "$regex": r"\S"},
        }
        if report_type:
            match["report_type"] = {"$in": report_type}
        created_at: dict[str, Any] = {}
        if start_time:
            created_at["$gte"] = start_time
        if end_time:
            created_at["$lte"] = end_time
        if created_at:
            match["created_at"] = created_at
        try:
            pipeline = [
                {"$match": match},
                {"$group": {"_id": "$ticket_id"}},
                {"$limit": max(limit, 1)},
            ]
            rows = await collection.aggregate(pipeline).to_list(length=max(limit, 1))
            return [str(row["_id"]) for row in rows if row.get("_id") not in (None, "")]
        except Exception as e:
            logger.error("Failed to list_analyzed_ticket_ids: %s", e)
            return []

    # ------------------------------------------------------------------
    # Feedback
    # ------------------------------------------------------------------

    async def feedback_report(
        self,
        report_id: str,
        feedback: str,
        feedback_by: str,
        adoption_source: Optional[str] = None,
    ) -> bool:
        """Set report feedback: ``useful`` / ``not_useful`` / ``none``.

        ``none`` clears feedback fields (including ``adoption_source``).
        ``adoption_source`` is optional metadata indicating how the feedback
        was produced — typical values: ``"auto"`` (system auto-adoption) or
        ``"manual"`` (user click). When omitted on ``useful`` / ``not_useful``
        feedback, ``adoption_source`` is left untouched (so existing values
        on re-feedback are preserved).
        """
        if self.db is None or not report_id:
            return False
        collection = self.db[COLLECTION_NAME]
        try:
            now = now_utc()
            if feedback in ("useful", "not_useful"):
                set_doc: dict[str, Any] = {
                    "report_feedback": feedback,
                    "report_feedback_at": now,
                    "report_feedback_by": feedback_by,
                }
                if adoption_source is not None:
                    set_doc["adoption_source"] = adoption_source
                update: dict[str, Any] = {"$set": set_doc}
            else:
                update = {
                    "$unset": {
                        "report_feedback": "",
                        "report_feedback_at": "",
                        "report_feedback_by": "",
                        "adoption_source": "",
                    },
                }
            result = await collection.update_one({"report_id": report_id}, update)
            return result.modified_count > 0 or result.matched_count > 0
        except Exception as e:
            logger.error("Failed to feedback report %s: %s", report_id, e, exc_info=True)
            return False

    # ------------------------------------------------------------------
    # Batch queries (for list pages — avoid N+1)
    # ------------------------------------------------------------------

    async def get_reports_by_ticket_ids(
        self,
        ticket_ids: list[str],
        report_type: Optional[list[str]] = None,
    ) -> list[dict[str, Any]]:
        """Return all reports matching any of the given ticket_ids.

        Results are sorted by (ticket_id, created_at) so callers can
        derive version numbers by iterating in order.
        """
        if self.db is None or not ticket_ids:
            return []
        collection = self.db[COLLECTION_NAME]
        query: dict[str, Any] = {"ticket_id": {"$in": ticket_ids}}
        if report_type:
            query["report_type"] = {"$in": report_type}
        try:
            cursor = collection.find(query).sort([("ticket_id", 1), ("created_at", 1)])
            return await cursor.to_list(length=5000)
        except Exception as e:
            logger.error(
                "Failed to batch-get reports for %d tickets: %s", len(ticket_ids), e, exc_info=True
            )
            return []

    # ------------------------------------------------------------------
    # Adoption reminder queries
    # ------------------------------------------------------------------

    async def find_auto_adoption_candidates(
        self,
        start: datetime,
        end: datetime,
        task_ids: Optional[list[str]] = None,
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        """Find inspection reports eligible for auto-adoption scanning.

        命中集合语义（与 sketch §2 对齐）：
        - ``report_type == "inspection"``
        - ``run_mode == "scheduled"``（仅正式数据参与 auto-adopt）
        - ``report_feedback`` 字段缺失/空（用户未反馈）
        - ``adoption_source`` 字段缺失（Job 未处理过，天然幂等）
        - ``content`` 非空，且不以 ``[Error]`` 开头（失败执行排除）
        - ``created_at`` ∈ [start, end)

        每条返回：``{report_id, trace_id, ticket_id, task_id, content,
        created_at, run_mode}``，供 Service 层 join request_logs / task 后处理。
        """
        if self.db is None:
            return []
        collection = self.db[COLLECTION_NAME]

        query: dict[str, Any] = {
            "report_type": "inspection",
            "run_mode": {"$in": ["scheduled", "burst"]},
            "created_at": {"$gte": start, "$lt": end},
            "content": {"$exists": True, "$ne": ""},
            "task_id": {"$exists": True, "$ne": ""},
            "$and": [
                {
                    "$or": [
                        {"report_feedback": {"$exists": False}},
                        {"report_feedback": None},
                        {"report_feedback": ""},
                    ]
                },
                {
                    "$or": [
                        {"adoption_source": {"$exists": False}},
                        {"adoption_source": None},
                    ]
                },
                # 排除 [Error] 开头的失败执行
                {"content": {"$not": {"$regex": r"^\[Error\]"}}},
            ],
        }
        if task_ids:
            query["task_id"] = {"$in": task_ids}

        projection = {
            "_id": 0,
            "report_id": 1,
            "trace_id": 1,
            "ticket_id": 1,
            "task_id": 1,
            "content": 1,
            "created_at": 1,
            "run_mode": 1,
        }
        try:
            cursor = collection.find(query, projection).sort("created_at", 1).limit(limit)
            return await cursor.to_list(length=limit)
        except Exception as e:
            logger.error("Failed to find auto-adoption candidates: %s", e, exc_info=True)
            return []

    async def find_unadopted_ticket_ids_for_reminder(
        self,
        start: datetime,
        end: datetime,
        task_ids: Optional[list[str]] = None,
        max_reminder_count: int = 3,
    ) -> list[dict[str, Any]]:
        """Find ticket_ids with unadopted inspection reports for reminder.

        Groups by ticket_id:
        - Excludes tickets where any report has non-empty ``report_feedback``
          (任意非空字符串即视为已反馈).
        - Excludes tickets that already reached max_reminder_count.
        - Only includes reports with non-empty content.

        Returns list of dicts:
            {ticket_id, task_id, earliest_created_at, reminder_count, last_sent_at}
        """
        if self.db is None:
            return []
        collection = self.db[COLLECTION_NAME]

        match_stage: dict[str, Any] = {
            "report_type": "inspection",
            "created_at": {"$gte": start, "$lt": end},
            "content": {"$exists": True, "$ne": ""},
            "task_id": {"$exists": True, "$ne": ""},
        }
        if task_ids:
            match_stage["task_id"] = {"$in": task_ids}

        pipeline = [
            {"$match": match_stage},
            {
                "$group": {
                    "_id": "$ticket_id",
                    "has_report_feedback": {
                        "$max": {
                            "$cond": [
                                {"$gt": [{"$strLenCP": {"$ifNull": ["$report_feedback", ""]}}, 0]},
                                1,
                                0,
                            ]
                        }
                    },
                    "task_id": {"$first": "$task_id"},
                    "earliest_created_at": {"$min": "$created_at"},
                    "reminder_count": {"$max": {"$ifNull": ["$adoption_reminder_count", 0]}},
                    "last_sent_at": {"$max": "$adoption_reminder_last_sent_at"},
                }
            },
            {
                "$match": {
                    "has_report_feedback": 0,
                    "reminder_count": {"$lt": max_reminder_count},
                }
            },
            {"$sort": {"earliest_created_at": 1}},
        ]

        try:
            results = await collection.aggregate(pipeline).to_list(length=5000)
            return [
                {
                    "ticket_id": r["_id"],
                    "task_id": r["task_id"],
                    "earliest_created_at": r["earliest_created_at"],
                    "reminder_count": r["reminder_count"],
                    "last_sent_at": r.get("last_sent_at"),
                }
                for r in results
            ]
        except Exception as e:
            logger.error("Failed to find unadopted tickets for reminder: %s", e, exc_info=True)
            return []

    async def update_adoption_reminder_sent(
        self,
        ticket_id: str,
        increment_count: bool = True,
    ) -> bool:
        """Update reminder tracking fields on the earliest report for a ticket_id.

        If ``increment_count`` is True (normal escalation), increments
        adoption_reminder_count and sets adoption_reminder_last_sent_at.
        If False (force resend), only updates adoption_reminder_last_sent_at.
        """
        if self.db is None or not ticket_id:
            return False
        collection = self.db[COLLECTION_NAME]
        try:
            filt = {
                "ticket_id": ticket_id,
                "report_type": "inspection",
            }
            update: dict[str, Any] = {
                "$set": {"adoption_reminder_last_sent_at": now_utc()},
            }
            if increment_count:
                update["$inc"] = {"adoption_reminder_count": 1}

            result = await collection.find_one_and_update(
                filt,
                update,
                sort=[("created_at", 1)],
            )
            return result is not None
        except Exception as e:
            logger.error(
                "Failed to update adoption reminder for ticket %s: %s", ticket_id, e, exc_info=True
            )
            return False
