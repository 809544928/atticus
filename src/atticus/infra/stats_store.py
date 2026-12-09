"""Dashboard statistics store (MongoDB).

All queries run real-time aggregation pipelines directly on request_logs.
No pre-aggregated collections are needed at the current data scale.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Optional

from atticus.infra.database import (
    ALERT_SOURCES,
    CONVERSATION_SOURCES,
    INSPECTION_SOURCES,
    get_mongo_database,
)

logger = logging.getLogger(__name__)

SOURCE_LABEL_MAP: dict[str, str] = {
    "chat_send": "对话",
    "open_chat": "对话",
    "open_chat_mcp": "MCP对话",
    "alert_analysis": "告警分析",
    "alert_reanalyze": "告警分析",
    "alert_discuss": "告警讨论",
    "alert_dryrun": "告警试跑",
    "inspection": "巡检",
    "inspection_discuss": "巡检讨论",
    "inspection_dryrun": "巡检试跑",
    "sop_harness": "SOP优化",
    "inspection_harness": "巡检指令优化",
    "agent_harness": "Agent调试",
    "quality_risk": "质量分析",
    "quality_risk_discuss": "质量分析讨论",
    "trace_recovery": "Trace 恢复",
    "agent_run": "Agent 调用",
    "_unknown": "未知",
}

SOURCE_MERGE_MAP: dict[str, str] = {
    "alert_reanalyze": "alert_analysis",
    "alert_analyze": "alert_analysis",
    "open_chat": "chat_send",
}


def map_source_label(raw: str) -> str:
    """Return the Chinese display label for a raw source value."""
    if raw.startswith("mcp:"):
        return "MCP工具"
    return SOURCE_LABEL_MAP.get(raw, "未知")


def merge_source_key(raw: str) -> str:
    """Return the canonical source key after merging aliases."""
    return SOURCE_MERGE_MAP.get(raw, raw)


def _build_alert_match(
    start: datetime,
    end: datetime,
    *,
    sources: list[str] | None = None,
    group_id: Optional[str] = None,
    service_name: Optional[str] = None,
) -> dict[str, Any]:
    """Build a $match filter for alert-related queries.

    service_name matches both metadata.serviceName (new) and metadata.appName (legacy).
    """
    if sources is None:
        sources = ["alert_analysis", "alert_reanalyze", "alert_discuss"]
    match: dict[str, Any] = {
        "timestamp": {"$gte": start, "$lt": end},
        "source": {"$in": sources},
    }
    if group_id:
        match["metadata.groupId"] = group_id
    if service_name:
        match["$or"] = [
            {"metadata.serviceName": service_name},
            {"metadata.appName": service_name},
        ]
    return match


def _reports_alert_lookup_stages(
    *,
    group_id: Optional[str] = None,
    service_name: Optional[str] = None,
    rl_field: str = "_rl",
) -> list[dict[str, Any]]:
    """$lookup + $match stages to filter `reports` docs by request_logs metadata.

    Returns an empty list when neither filter is set so callers can splice the
    result directly into an aggregation pipeline without a conditional.

    ``rl_field`` is the alias used for the joined request_logs document; pass an
    existing alias (e.g. when the caller already performs the lookup) to reuse
    the join instead of running it twice.
    """
    if not group_id and not service_name:
        return []
    rl_match: dict[str, Any] = {}
    if group_id:
        rl_match[f"{rl_field}.metadata.groupId"] = group_id
    if service_name:
        rl_match["$or"] = [
            {f"{rl_field}.metadata.serviceName": service_name},
            {f"{rl_field}.metadata.appName": service_name},
        ]
    return [
        {
            "$lookup": {
                "from": "request_logs",
                "localField": "trace_id",
                "foreignField": "trace_id",
                "as": rl_field,
            }
        },
        {"$unwind": {"path": f"${rl_field}", "preserveNullAndEmptyArrays": False}},
        {"$match": rl_match},
    ]


class StatsStore:
    """Read-only dashboard statistics backed by MongoDB real-time aggregation."""

    REQUEST_LOGS_COLLECTION = "request_logs"

    def __init__(self, db=None) -> None:
        self.db = db if db is not None else get_mongo_database()

    # ------------------------------------------------------------------
    # Real-time aggregation from request_logs
    # ------------------------------------------------------------------

    async def realtime_request_counts(
        self,
        start: datetime,
        end: datetime,
        bucket_minutes: int = 60,
    ) -> list[dict[str, Any]]:
        """Aggregate request_logs on the fly, grouped by time bucket + source."""
        if self.db is None:
            return []
        collection = self.db[self.REQUEST_LOGS_COLLECTION]
        pipeline = [
            {"$match": {"timestamp": {"$gte": start, "$lt": end}}},
            {
                "$group": {
                    "_id": {
                        "bucket": {
                            "$dateTrunc": {
                                "date": "$timestamp",
                                "unit": "minute",
                                "binSize": bucket_minutes,
                                "timezone": "Asia/Shanghai",
                            }
                        },
                        "source": {"$ifNull": ["$source", "_unknown"]},
                    },
                    "request_count": {"$sum": 1},
                    "unique_users": {"$addToSet": "$user_id"},
                    "feedback_useful": {
                        "$sum": {"$cond": [{"$eq": ["$feedback", "useful"]}, 1, 0]}
                    },
                }
            },
            {
                "$project": {
                    "_id": 0,
                    "time_bucket": "$_id.bucket",
                    "source": "$_id.source",
                    "request_count": 1,
                    "unique_users": {"$size": "$unique_users"},
                    "feedback_useful": 1,
                }
            },
            {"$sort": {"time_bucket": 1}},
        ]
        try:
            import time as _time

            _t = _time.monotonic()
            result = await collection.aggregate(pipeline, allowDiskUse=True).to_list(length=5000)
            logger.info(
                "[stats] realtime_request_counts took %.0fms (rows=%d)",
                (_time.monotonic() - _t) * 1000,
                len(result),
            )
            return result
        except Exception as e:
            logger.error("Failed to run realtime_request_counts: %s", e)
            return []

    async def realtime_agent_ranking(
        self,
        start: datetime,
        end: datetime,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Top agents by request count within [start, end).

        Each row includes request_count, unique_users, avg_duration_ms
        (mean of updated_at - timestamp for docs that have an answer),
        and feedback_rate (useful / total).
        """
        if self.db is None:
            return []
        collection = self.db[self.REQUEST_LOGS_COLLECTION]
        pipeline = [
            {"$match": {"timestamp": {"$gte": start, "$lt": end}, "agent_name": {"$ne": None}}},
            {
                "$group": {
                    "_id": "$agent_name",
                    "request_count": {"$sum": 1},
                    "unique_users": {"$addToSet": "$user_id"},
                    "feedback_useful": {
                        "$sum": {"$cond": [{"$eq": ["$feedback", "useful"]}, 1, 0]}
                    },
                    "durations": {
                        "$push": {
                            "$cond": [
                                {
                                    "$and": [
                                        {"$ne": ["$answer", None]},
                                        {"$gt": ["$updated_at", "$timestamp"]},
                                    ]
                                },
                                {"$subtract": ["$updated_at", "$timestamp"]},
                                None,
                            ]
                        }
                    },
                }
            },
            {
                "$project": {
                    "_id": 0,
                    "agent_name": "$_id",
                    "request_count": 1,
                    "unique_users": {"$size": "$unique_users"},
                    "feedback_useful": 1,
                    "feedback_rate": {
                        "$cond": [
                            {"$gt": ["$request_count", 0]},
                            {"$round": [{"$divide": ["$feedback_useful", "$request_count"]}, 4]},
                            0,
                        ]
                    },
                    "avg_duration_ms": {
                        "$avg": {
                            "$filter": {
                                "input": "$durations",
                                "as": "d",
                                "cond": {"$ne": ["$$d", None]},
                            }
                        }
                    },
                }
            },
            {"$sort": {"request_count": -1}},
            {"$limit": limit},
        ]
        try:
            import time as _time

            _t = _time.monotonic()
            result = await collection.aggregate(pipeline, allowDiskUse=True).to_list(length=limit)
            logger.info(
                "[stats] realtime_agent_ranking took %.0fms", (_time.monotonic() - _t) * 1000
            )
            return result
        except Exception as e:
            logger.error("Failed to run realtime_agent_ranking: %s", e)
            return []

    async def realtime_user_ranking(
        self,
        start: datetime,
        end: datetime,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Top users by request count within [start, end)."""
        if self.db is None:
            return []
        collection = self.db[self.REQUEST_LOGS_COLLECTION]
        pipeline = [
            {"$match": {"timestamp": {"$gte": start, "$lt": end}, "user_id": {"$ne": None}}},
            {
                "$group": {
                    "_id": "$user_id",
                    "request_count": {"$sum": 1},
                }
            },
            {"$sort": {"request_count": -1}},
            {"$limit": limit},
            {
                "$project": {
                    "_id": 0,
                    "user_id": "$_id",
                    "request_count": 1,
                }
            },
        ]
        try:
            import time as _time

            _t = _time.monotonic()
            result = await collection.aggregate(pipeline).to_list(length=limit)
            logger.info(
                "[stats] realtime_user_ranking took %.0fms", (_time.monotonic() - _t) * 1000
            )
            return result
        except Exception as e:
            logger.error("Failed to run realtime_user_ranking: %s", e)
            return []

    async def realtime_source_distribution(
        self,
        start: datetime,
        end: datetime,
    ) -> list[dict[str, Any]]:
        """Request count grouped by source within [start, end)."""
        if self.db is None:
            return []
        collection = self.db[self.REQUEST_LOGS_COLLECTION]
        pipeline = [
            {"$match": {"timestamp": {"$gte": start, "$lt": end}}},
            {
                "$group": {
                    "_id": {"$ifNull": ["$source", "_unknown"]},
                    "count": {"$sum": 1},
                }
            },
            {"$project": {"_id": 0, "source": "$_id", "count": 1}},
            {"$sort": {"count": -1}},
        ]
        try:
            import time as _time

            _t = _time.monotonic()
            result = await collection.aggregate(pipeline).to_list(length=100)
            logger.info(
                "[stats] realtime_source_distribution took %.0fms", (_time.monotonic() - _t) * 1000
            )
            return result
        except Exception as e:
            logger.error("Failed to run realtime_source_distribution: %s", e)
            return []

    _index_checked = False

    async def realtime_overview(
        self,
        start: datetime,
        end: datetime,
    ) -> dict[str, Any]:
        """Quick summary numbers for [start, end): total requests, unique users, feedback counts.

        Uses three lightweight parallel queries instead of a single heavy
        ``$group`` + ``$addToSet`` pipeline which consumes excessive memory
        when the document count is large.
        """
        if self.db is None:
            return {}
        import asyncio as _aio
        import time as _time

        _t = _time.monotonic()
        collection = self.db[self.REQUEST_LOGS_COLLECTION]

        if not StatsStore._index_checked:
            StatsStore._index_checked = True
            try:
                indexes = await collection.index_information()
                idx_names = list(indexes.keys())
                has_ts_idx = any("timestamp" in str(indexes[n].get("key", "")) for n in idx_names)
                doc_count = await collection.estimated_document_count()
                logger.info(
                    "[stats] indexes=%s has_timestamp_index=%s est_docs=%d",
                    idx_names,
                    has_ts_idx,
                    doc_count,
                )
            except Exception:
                logger.warning("[stats] failed to check indexes", exc_info=True)

        time_filter = {"timestamp": {"$gte": start, "$lt": end}}

        async def _count() -> int:
            return await collection.count_documents(time_filter)

        async def _unique_users() -> int:
            """Stream-friendly: group by user_id then count groups."""
            pipeline = [
                {"$match": time_filter},
                {"$group": {"_id": "$user_id"}},
                {"$count": "n"},
            ]
            rows = await collection.aggregate(pipeline, allowDiskUse=True).to_list(length=1)
            return rows[0]["n"] if rows else 0

        async def _feedback() -> int:
            return await collection.count_documents({**time_filter, "feedback": "useful"})

        try:
            total, unique, useful = await _aio.gather(_count(), _unique_users(), _feedback())
            logger.info(
                "[stats] realtime_overview took %.0fms (docs=%d users=%d useful=%d)",
                (_time.monotonic() - _t) * 1000,
                total,
                unique,
                useful,
            )
            return {
                "total_requests": total,
                "unique_users": unique,
                "feedback_useful": useful,
            }
        except Exception as e:
            logger.error(
                "Failed to run realtime_overview after %.0fms: %s",
                (_time.monotonic() - _t) * 1000,
                e,
            )
            return {"total_requests": 0, "unique_users": 0, "feedback_useful": 0}

    async def realtime_alert_stats(
        self,
        start: datetime,
        end: datetime,
        *,
        group_id: Optional[str] = None,
        service_name: Optional[str] = None,
    ) -> dict[str, Any]:
        """Alert-analysis specific stats for [start, end), optionally filtered."""
        if self.db is None:
            return {}
        collection = self.db[self.REQUEST_LOGS_COLLECTION]
        match = _build_alert_match(start, end, group_id=group_id, service_name=service_name)

        pipeline = [
            {"$match": match},
            {
                "$group": {
                    "_id": None,
                    "total_analyses": {
                        "$sum": {
                            "$cond": [
                                {"$in": ["$source", ["alert_analysis", "alert_reanalyze"]]},
                                1,
                                0,
                            ]
                        }
                    },
                    "analyze_count": {
                        "$sum": {"$cond": [{"$eq": ["$source", "alert_analysis"]}, 1, 0]}
                    },
                    "reanalyze_count": {
                        "$sum": {"$cond": [{"$eq": ["$source", "alert_reanalyze"]}, 1, 0]}
                    },
                    "discuss_count": {
                        "$sum": {"$cond": [{"$eq": ["$source", "alert_discuss"]}, 1, 0]}
                    },
                    "unique_tickets": {"$addToSet": "$ticket_id"},
                    "reported_tickets": {
                        "$addToSet": {
                            "$cond": [
                                {"$in": ["$source", ["alert_analysis", "alert_reanalyze"]]},
                                "$ticket_id",
                                None,
                            ]
                        }
                    },
                    "durations": {
                        "$push": {
                            "$cond": [
                                {
                                    "$and": [
                                        {"$in": ["$source", ["alert_analysis", "alert_reanalyze"]]},
                                        {"$ne": ["$answer", None]},
                                        {"$gt": ["$updated_at", "$timestamp"]},
                                    ]
                                },
                                {"$subtract": ["$updated_at", "$timestamp"]},
                                None,
                            ]
                        }
                    },
                }
            },
            {
                "$project": {
                    "_id": 0,
                    "total_analyses": 1,
                    "analyze_count": 1,
                    "reanalyze_count": 1,
                    "discuss_count": 1,
                    "unique_tickets": {"$size": "$unique_tickets"},
                    "reported_tickets": {
                        "$size": {
                            "$filter": {
                                "input": "$reported_tickets",
                                "as": "t",
                                "cond": {"$ne": ["$$t", None]},
                            }
                        }
                    },
                    "avg_duration_ms": {
                        "$avg": {
                            "$filter": {
                                "input": "$durations",
                                "as": "d",
                                "cond": {"$ne": ["$$d", None]},
                            }
                        }
                    },
                }
            },
        ]
        try:
            results = await collection.aggregate(pipeline).to_list(length=1)
            if results:
                return results[0]
            return {
                "total_analyses": 0,
                "analyze_count": 0,
                "reanalyze_count": 0,
                "discuss_count": 0,
                "unique_tickets": 0,
                "reported_tickets": 0,
                "avg_duration_ms": None,
            }
        except Exception as e:
            logger.error("Failed to run realtime_alert_stats: %s", e)
            return {}

    def _alert_rule_base_match(
        self,
        start: datetime,
        end: datetime,
        *,
        group_id: Optional[str] = None,
        service_name: Optional[str] = None,
    ) -> dict[str, Any]:
        match = _build_alert_match(
            start,
            end,
            sources=["alert_analysis", "alert_reanalyze"],
            group_id=group_id,
            service_name=service_name,
        )
        match["metadata.configId"] = {"$exists": True, "$ne": None}
        return match

    _ALERT_RULE_GROUP = {
        "_id": "$metadata.configId",
        "config_name": {"$last": "$metadata.configName"},
        "group_ids": {"$addToSet": "$metadata.groupId"},
        "app_names": {"$addToSet": "$metadata.appName"},
        "analyze_count": {"$sum": 1},
        "unique_tickets": {"$addToSet": "$ticket_id"},
        "durations": {
            "$push": {
                "$cond": [
                    {
                        "$and": [
                            {"$ne": ["$answer", None]},
                            {"$gt": ["$updated_at", "$timestamp"]},
                        ]
                    },
                    {"$subtract": ["$updated_at", "$timestamp"]},
                    None,
                ]
            }
        },
    }

    _ALERT_RULE_PROJECT = {
        "_id": 0,
        "config_id": "$_id",
        "config_name": 1,
        "group_id": {
            "$arrayElemAt": [
                {"$filter": {"input": "$group_ids", "as": "g", "cond": {"$ne": ["$$g", None]}}},
                0,
            ]
        },
        "app_name": {
            "$arrayElemAt": [
                {"$filter": {"input": "$app_names", "as": "a", "cond": {"$ne": ["$$a", None]}}},
                0,
            ]
        },
        "analyze_count": 1,
        "unique_tickets": {"$size": "$unique_tickets"},
        "avg_duration_ms": {
            "$avg": {"$filter": {"input": "$durations", "as": "d", "cond": {"$ne": ["$$d", None]}}}
        },
    }

    async def alert_rule_top(
        self,
        start: datetime,
        end: datetime,
        *,
        sort_by: str = "analyze_count",
        sort_order: int = -1,
        limit: int = 10,
        group_id: Optional[str] = None,
        service_name: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Top N rules sorted by a MongoDB-native field."""
        if self.db is None:
            return []
        collection = self.db[self.REQUEST_LOGS_COLLECTION]
        match = self._alert_rule_base_match(
            start, end, group_id=group_id, service_name=service_name
        )
        pipeline = [
            {"$match": match},
            {"$group": self._ALERT_RULE_GROUP},
            {"$project": self._ALERT_RULE_PROJECT},
            {"$sort": {sort_by: sort_order}},
            {"$limit": limit},
        ]
        try:
            return await collection.aggregate(pipeline).to_list(length=limit)
        except Exception as e:
            logger.error("Failed to run alert_rule_top: %s", e)
            return []

    async def alert_rule_all(
        self,
        start: datetime,
        end: datetime,
        *,
        group_id: Optional[str] = None,
        service_name: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Fetch all rule stats without sorting or limiting (for enrichment-based sorting)."""
        if self.db is None:
            return []
        collection = self.db[self.REQUEST_LOGS_COLLECTION]
        match = self._alert_rule_base_match(
            start, end, group_id=group_id, service_name=service_name
        )
        pipeline = [
            {"$match": match},
            {"$group": self._ALERT_RULE_GROUP},
            {"$project": self._ALERT_RULE_PROJECT},
        ]
        try:
            return await collection.aggregate(pipeline).to_list(length=2000)
        except Exception as e:
            logger.error("Failed to run alert_rule_all: %s", e)
            return []

    async def alert_rule_by_ids(
        self,
        start: datetime,
        end: datetime,
        config_ids: list[str],
        *,
        group_id: Optional[str] = None,
        service_name: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Fetch rule stats for a specific set of configIds."""
        if self.db is None or not config_ids:
            return []
        collection = self.db[self.REQUEST_LOGS_COLLECTION]
        match = self._alert_rule_base_match(
            start, end, group_id=group_id, service_name=service_name
        )
        mixed_ids: list = []
        for cid in config_ids:
            mixed_ids.append(cid)
            try:
                mixed_ids.append(int(cid))
            except (ValueError, TypeError):
                pass
        match["metadata.configId"] = {"$in": mixed_ids}
        pipeline = [
            {"$match": match},
            {"$group": self._ALERT_RULE_GROUP},
            {"$project": self._ALERT_RULE_PROJECT},
        ]
        try:
            return await collection.aggregate(pipeline).to_list(length=len(config_ids))
        except Exception as e:
            logger.error("Failed to run alert_rule_by_ids: %s", e)
            return []

    async def alert_rule_ticket_counts(
        self,
        start: datetime,
        end: datetime,
        *,
        group_id: Optional[str] = None,
        service_name: Optional[str] = None,
    ) -> dict[str, int]:
        """Lightweight: configId -> distinct ticket count (denominator for adoption rate)."""
        if self.db is None:
            return {}
        collection = self.db[self.REQUEST_LOGS_COLLECTION]
        match = self._alert_rule_base_match(
            start, end, group_id=group_id, service_name=service_name
        )
        pipeline = [
            {"$match": match},
            {"$group": {"_id": "$metadata.configId", "tickets": {"$addToSet": "$ticket_id"}}},
            {"$project": {"_id": 0, "config_id": "$_id", "ticket_count": {"$size": "$tickets"}}},
        ]
        try:
            rows = await collection.aggregate(pipeline).to_list(length=None)
            return {str(r["config_id"]): r["ticket_count"] for r in rows}
        except Exception as e:
            logger.error("Failed to run alert_rule_ticket_counts: %s", e)
            return {}

    async def realtime_alert_trend(
        self,
        start: datetime,
        end: datetime,
        bucket_minutes: int = 60,
        *,
        group_id: Optional[str] = None,
        service_name: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Alert analysis count trend grouped by time bucket."""
        if self.db is None:
            return []
        collection = self.db[self.REQUEST_LOGS_COLLECTION]
        match = _build_alert_match(start, end, group_id=group_id, service_name=service_name)

        pipeline = [
            {"$match": match},
            {
                "$group": {
                    "_id": {
                        "$dateTrunc": {
                            "date": "$timestamp",
                            "unit": "minute",
                            "binSize": bucket_minutes,
                            "timezone": "Asia/Shanghai",
                        }
                    },
                    "analyze_count": {
                        "$sum": {"$cond": [{"$eq": ["$source", "alert_analysis"]}, 1, 0]}
                    },
                    "reanalyze_count": {
                        "$sum": {"$cond": [{"$eq": ["$source", "alert_reanalyze"]}, 1, 0]}
                    },
                    "discuss_count": {
                        "$sum": {"$cond": [{"$eq": ["$source", "alert_discuss"]}, 1, 0]}
                    },
                }
            },
            {
                "$project": {
                    "_id": 0,
                    "time_bucket": "$_id",
                    "analyze_count": 1,
                    "reanalyze_count": 1,
                    "discuss_count": 1,
                }
            },
            {"$sort": {"time_bucket": 1}},
        ]
        try:
            return await collection.aggregate(pipeline).to_list(length=5000)
        except Exception as e:
            logger.error("Failed to run realtime_alert_trend: %s", e)
            return []

    async def realtime_alert_agent_ranking(
        self,
        start: datetime,
        end: datetime,
        limit: int = 10,
        *,
        group_id: Optional[str] = None,
        service_name: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Top agents for alert analysis by count within [start, end)."""
        if self.db is None:
            return []
        collection = self.db[self.REQUEST_LOGS_COLLECTION]
        match = _build_alert_match(
            start,
            end,
            sources=["alert_analysis", "alert_reanalyze"],
            group_id=group_id,
            service_name=service_name,
        )
        match["agent_name"] = {"$ne": None}

        pipeline = [
            {"$match": match},
            {
                "$group": {
                    "_id": "$agent_name",
                    "analyze_count": {"$sum": 1},
                    "durations": {
                        "$push": {
                            "$cond": [
                                {
                                    "$and": [
                                        {"$ne": ["$answer", None]},
                                        {"$gt": ["$updated_at", "$timestamp"]},
                                    ]
                                },
                                {"$subtract": ["$updated_at", "$timestamp"]},
                                None,
                            ]
                        }
                    },
                }
            },
            {
                "$project": {
                    "_id": 0,
                    "agent_name": "$_id",
                    "analyze_count": 1,
                    "avg_duration_ms": {
                        "$avg": {
                            "$filter": {
                                "input": "$durations",
                                "as": "d",
                                "cond": {"$ne": ["$$d", None]},
                            }
                        }
                    },
                }
            },
            {"$sort": {"analyze_count": -1}},
            {"$limit": limit},
        ]
        try:
            return await collection.aggregate(pipeline).to_list(length=limit)
        except Exception as e:
            logger.error("Failed to run realtime_alert_agent_ranking: %s", e)
            return []

    async def alert_rule_feedback_by_config(
        self,
        start: datetime,
        end: datetime,
        config_ids: list[str] | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Per-configId feedback counts from reports + request_logs join.

        Returns {configId: {total, feedback, useful}} where:
        - total: number of reports for this config
        - feedback: reports with report_feedback in (useful, not_useful)
        - useful: reports with report_feedback = useful

        All three counters use ``$sum: 1`` so they inflate equally when
        ``$unwind`` fans out a report into multiple request_logs rows,
        keeping the ratio consistent.
        """
        if self.db is None:
            return {}
        reports_col = self.db["reports"]
        match: dict[str, Any] = {
            "report_type": "alert_report",
            "created_at": {"$gte": start, "$lt": end},
        }
        pipeline: list[dict[str, Any]] = [
            {"$match": match},
            {
                "$lookup": {
                    "from": self.REQUEST_LOGS_COLLECTION,
                    "localField": "trace_id",
                    "foreignField": "trace_id",
                    "as": "_rl",
                }
            },
            {"$unwind": {"path": "$_rl", "preserveNullAndEmptyArrays": False}},
            {"$match": {"_rl.metadata.configId": {"$exists": True, "$ne": None}}},
            {
                "$group": {
                    "_id": {"$toString": "$_rl.metadata.configId"},
                    "total": {"$sum": 1},
                    "feedback": {
                        "$sum": {
                            "$cond": [
                                {"$in": ["$report_feedback", ["useful", "not_useful"]]},
                                1,
                                0,
                            ]
                        }
                    },
                    "useful": {
                        "$sum": {
                            "$cond": [
                                {"$eq": ["$report_feedback", "useful"]},
                                1,
                                0,
                            ]
                        }
                    },
                }
            },
        ]
        if config_ids:
            pipeline.append({"$match": {"_id": {"$in": [str(c) for c in config_ids]}}})
        try:
            result: dict[str, dict[str, Any]] = {}
            async for doc in reports_col.aggregate(pipeline):
                cid = str(doc["_id"])
                result[cid] = {
                    "total": doc.get("total", 0),
                    "feedback": doc.get("feedback", 0),
                    "useful": doc.get("useful", 0),
                }
            return result
        except Exception as e:
            logger.error("Failed to run alert_rule_feedback_by_config: %s", e)
            return {}

    async def alert_rule_details_by_group(
        self,
        start: datetime,
        end: datetime,
        *,
        group_id: str,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """某告警组下按告警规则（configId）聚合的明细，供报告 L4 展开。

        每条规则一行：最后分析时间、规则名、最近分析 agent、分析次数、
        花费求和、平均时长（毫秒，渲染层转分钟）、有用 / 无用反馈计数。

        反馈口径取 ``reports.report_feedback``（本方法主表是 request_logs，故按 trace_id
        $lookup reports 反查），与 :meth:`alert_report_feedback_by_group`（实体反馈率头行）
        统一到同一数据源：告警反馈只写 reports.report_feedback、不回写 request_logs.feedback，
        若在此仍读 request_logs.feedback 会恒为 0、与头行反馈率自相矛盾。按次数倒序。
        """
        if self.db is None or not group_id:
            return []
        collection = self.db[self.REQUEST_LOGS_COLLECTION]
        match = self._alert_rule_base_match(start, end, group_id=group_id)
        pipeline = [
            {"$match": match},
            {"$sort": {"timestamp": 1}},
            # 反馈在 reports.report_feedback，按 trace_id join 回来（与 entity-feedback 同源）。
            # 一条 request_log 至多对一条 alert_report，取首个即可（与头行的 $unwind 语义一致）。
            {
                "$lookup": {
                    "from": "reports",
                    "localField": "trace_id",
                    "foreignField": "trace_id",
                    "as": "_rpt",
                }
            },
            {
                "$addFields": {
                    "_report_feedback": {
                        "$let": {
                            "vars": {"r": {"$arrayElemAt": ["$_rpt", 0]}},
                            "in": "$$r.report_feedback",
                        }
                    }
                }
            },
            {
                "$group": {
                    "_id": "$metadata.configId",
                    "config_name": {"$last": "$metadata.configName"},
                    "agent_name": {"$last": "$agent_name"},
                    "last_analyzed_at": {"$last": "$timestamp"},
                    "analyze_count": {"$sum": 1},
                    "cost": {"$sum": {"$ifNull": ["$llm_cost", 0.0]}},
                    "useful": {
                        "$sum": {
                            "$cond": [{"$eq": ["$_report_feedback", "useful"]}, 1, 0]
                        }
                    },
                    "not_useful": {
                        "$sum": {
                            "$cond": [
                                {"$eq": ["$_report_feedback", "not_useful"]}, 1, 0
                            ]
                        }
                    },
                    "durations": {
                        "$push": {
                            "$cond": [
                                {
                                    "$and": [
                                        {"$ne": ["$answer", None]},
                                        {"$gt": ["$updated_at", "$timestamp"]},
                                    ]
                                },
                                {"$subtract": ["$updated_at", "$timestamp"]},
                                None,
                            ]
                        }
                    },
                }
            },
            {
                "$project": {
                    "_id": 0,
                    "config_id": "$_id",
                    "config_name": 1,
                    "agent_name": 1,
                    "last_analyzed_at": 1,
                    "analyze_count": 1,
                    "cost": 1,
                    "useful": 1,
                    "not_useful": 1,
                    "avg_duration_ms": {
                        "$avg": {
                            "$filter": {
                                "input": "$durations",
                                "as": "d",
                                "cond": {"$ne": ["$$d", None]},
                            }
                        }
                    },
                }
            },
            {"$sort": {"analyze_count": -1}},
            {"$limit": max(1, int(limit))},
        ]
        try:
            # allowDiskUse：$lookup reports 后内存占用上升，与 alert_report_feedback_by_group 一致放开。
            return await collection.aggregate(pipeline, allowDiskUse=True).to_list(
                length=limit
            )
        except Exception as e:
            logger.error("Failed to run alert_rule_details_by_group: %s", e)
            return []

    async def alert_app_feedback_ranking(
        self,
        start: datetime,
        end: datetime,
        limit: int = 10,
        *,
        group_id: Optional[str] = None,
        service_name: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Per-app feedback ranking from reports + request_logs join.

        Returns [{app_name, total, feedback, useful, feedback_rate, useful_rate}]
        sorted by total desc.
        """
        if self.db is None:
            return []
        reports_col = self.db["reports"]
        metadata_match: dict[str, Any] = {}
        if group_id:
            metadata_match["_rl.metadata.groupId"] = group_id
        if service_name:
            metadata_match["$or"] = [
                {"_rl.metadata.serviceName": service_name},
                {"_rl.metadata.appName": service_name},
            ]
        pipeline: list[dict[str, Any]] = [
            {
                "$match": {
                    "report_type": "alert_report",
                    "created_at": {"$gte": start, "$lt": end},
                }
            },
            {
                "$lookup": {
                    "from": self.REQUEST_LOGS_COLLECTION,
                    "localField": "trace_id",
                    "foreignField": "trace_id",
                    "as": "_rl",
                }
            },
            {"$unwind": {"path": "$_rl", "preserveNullAndEmptyArrays": False}},
            *([{"$match": metadata_match}] if metadata_match else []),
            {
                "$addFields": {
                    "_app": {
                        "$ifNull": [
                            "$_rl.metadata.appName",
                            {"$ifNull": ["$_rl.metadata.serviceName", "unknown"]},
                        ]
                    },
                }
            },
            {
                "$group": {
                    "_id": "$_app",
                    "total": {"$sum": 1},
                    "feedback": {
                        "$sum": {
                            "$cond": [
                                {"$in": ["$report_feedback", ["useful", "not_useful"]]},
                                1,
                                0,
                            ]
                        }
                    },
                    "useful": {
                        "$sum": {
                            "$cond": [
                                {"$eq": ["$report_feedback", "useful"]},
                                1,
                                0,
                            ]
                        }
                    },
                }
            },
            {"$match": {"_id": {"$ne": "unknown"}}},
            {"$sort": {"feedback": -1, "total": -1, "_id": 1}},
            {"$limit": limit},
            {
                "$project": {
                    "_id": 0,
                    "app_name": "$_id",
                    "total": 1,
                    "feedback": 1,
                    "useful": 1,
                    "feedback_rate": {
                        "$cond": [
                            {"$gt": ["$total", 0]},
                            {"$round": [{"$divide": ["$feedback", "$total"]}, 4]},
                            0,
                        ]
                    },
                    "useful_rate": {
                        "$cond": [
                            {"$gt": ["$total", 0]},
                            {"$round": [{"$divide": ["$useful", "$total"]}, 4]},
                            0,
                        ]
                    },
                }
            },
        ]
        try:
            return await reports_col.aggregate(pipeline).to_list(length=limit)
        except Exception as e:
            logger.error("Failed to run alert_app_feedback_ranking: %s", e)
            return []

    async def realtime_alert_report_stats(
        self,
        start: datetime,
        end: datetime,
        *,
        group_id: Optional[str] = None,
        service_name: Optional[str] = None,
    ) -> dict[str, Any]:
        """Report-version stats: how many reports each ticket has.

        Uses request_logs (alert_analysis/alert_reanalyze) to find tickets,
        then counts distinct trace_ids per ticket as "report versions".
        Returns avg_reports_per_ticket and distribution buckets.
        """
        if self.db is None:
            return {"avg_reports": 0, "distribution": [], "total_tickets": 0}
        collection = self.db[self.REQUEST_LOGS_COLLECTION]
        match = _build_alert_match(
            start,
            end,
            sources=["alert_analysis", "alert_reanalyze"],
            group_id=group_id,
            service_name=service_name,
        )

        pipeline = [
            {"$match": match},
            {"$group": {"_id": "$ticket_id", "versions": {"$addToSet": "$trace_id"}}},
            {"$project": {"_id": 0, "ticket_id": "$_id", "version_count": {"$size": "$versions"}}},
            {
                "$group": {
                    "_id": None,
                    "total_tickets": {"$sum": 1},
                    "avg_reports": {"$avg": "$version_count"},
                    "max_reports": {"$max": "$version_count"},
                    "single": {"$sum": {"$cond": [{"$eq": ["$version_count", 1]}, 1, 0]}},
                    "two": {"$sum": {"$cond": [{"$eq": ["$version_count", 2]}, 1, 0]}},
                    "three_plus": {"$sum": {"$cond": [{"$gte": ["$version_count", 3]}, 1, 0]}},
                }
            },
        ]
        try:
            results = await collection.aggregate(pipeline).to_list(length=1)
            if results:
                r = results[0]
                avg = r.get("avg_reports", 0)
                return {
                    "total_tickets": r.get("total_tickets", 0),
                    "avg_reports": round(avg, 2) if avg else 0,
                    "max_reports": r.get("max_reports", 0),
                    "distribution": [
                        {"label": "1 次", "count": r.get("single", 0)},
                        {"label": "2 次", "count": r.get("two", 0)},
                        {"label": "3+ 次", "count": r.get("three_plus", 0)},
                    ],
                }
            return {"avg_reports": 0, "distribution": [], "total_tickets": 0, "max_reports": 0}
        except Exception as e:
            logger.error("Failed to run realtime_alert_report_stats: %s", e)
            return {"avg_reports": 0, "distribution": [], "total_tickets": 0, "max_reports": 0}

    async def alert_reported_ticket_ids(
        self,
        start: datetime,
        end: datetime,
        *,
        group_id: Optional[str] = None,
        service_name: Optional[str] = None,
    ) -> list[str]:
        """Return ticket ids that have at least one report from alert_analysis / alert_reanalyze."""
        if self.db is None:
            return []
        collection = self.db[self.REQUEST_LOGS_COLLECTION]
        match = _build_alert_match(
            start,
            end,
            sources=["alert_analysis", "alert_reanalyze"],
            group_id=group_id,
            service_name=service_name,
        )
        pipeline = [
            {"$match": match},
            {"$group": {"_id": "$ticket_id"}},
        ]
        try:
            ids: list[str] = []
            async for doc in collection.aggregate(pipeline, allowDiskUse=True):
                tid = doc.get("_id")
                if tid is None:
                    continue
                ids.append(str(tid))
            return ids
        except Exception as e:
            logger.error("Failed to run alert_reported_ticket_ids: %s", e)
            return []

    async def alert_discussed_ticket_details(
        self,
        start: datetime,
        end: datetime,
        *,
        ticket_ids: list[str],
        group_id: Optional[str] = None,
        service_name: Optional[str] = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """Return discussed ticket details from request_logs for given ticket ids."""
        if self.db is None or not ticket_ids:
            return []
        collection = self.db[self.REQUEST_LOGS_COLLECTION]

        ticket_values: list[Any] = list(ticket_ids)
        for tid in ticket_ids:
            if isinstance(tid, str) and tid.isdigit():
                ticket_values.append(int(tid))

        discuss_match = _build_alert_match(
            start,
            end,
            sources=["alert_discuss"],
            group_id=group_id,
            service_name=service_name,
        )
        discuss_match["ticket_id"] = {"$in": ticket_values}
        discuss_pipeline = [
            {"$match": discuss_match},
            {
                "$group": {
                    "_id": "$ticket_id",
                    "discuss_users": {"$addToSet": "$user_id"},
                    "discuss_count": {"$sum": 1},
                    "last_discuss_at": {"$max": "$timestamp"},
                    "app_name": {"$last": "$metadata.appName"},
                    "group_id": {"$last": "$metadata.groupId"},
                    "config_name": {"$last": "$metadata.configName"},
                }
            },
            {
                "$project": {
                    "_id": 0,
                    "ticket_id": "$_id",
                    "discuss_users": {
                        "$filter": {
                            "input": "$discuss_users",
                            "as": "u",
                            "cond": {"$and": [{"$ne": ["$$u", None]}, {"$ne": ["$$u", ""]}]},
                        },
                    },
                    "discuss_count": 1,
                    "last_discuss_at": 1,
                    "app_name": 1,
                    "group_id": 1,
                    "config_name": 1,
                }
            },
            {"$sort": {"discuss_count": -1, "last_discuss_at": -1}},
            {"$limit": limit},
        ]

        report_match = _build_alert_match(
            start,
            end,
            sources=["alert_analysis", "alert_reanalyze"],
            group_id=group_id,
            service_name=service_name,
        )
        report_match["ticket_id"] = {"$in": ticket_values}
        report_pipeline = [
            {"$match": report_match},
            {"$sort": {"timestamp": 1}},
            {
                "$group": {
                    "_id": "$ticket_id",
                    "report_trace_id": {"$last": "$trace_id"},
                    "report_config_name": {"$last": "$metadata.configName"},
                }
            },
        ]
        try:
            discuss_rows = await collection.aggregate(discuss_pipeline, allowDiskUse=True).to_list(
                length=limit
            )
            report_rows = await collection.aggregate(report_pipeline, allowDiskUse=True).to_list(
                length=5000
            )
            report_map: dict[str, dict[str, Any]] = {}
            for r in report_rows:
                tid = str(r.get("_id", ""))
                report_map[tid] = {
                    "report_trace_id": r.get("report_trace_id"),
                    "report_config_name": r.get("report_config_name"),
                }
            for row in discuss_rows:
                row["ticket_id"] = str(row.get("ticket_id", ""))
                extra = report_map.get(row["ticket_id"]) or {}
                row["report_trace_id"] = extra.get("report_trace_id")
                if not row.get("config_name") and extra.get("report_config_name"):
                    row["config_name"] = extra.get("report_config_name")
                row["discuss_users"] = [str(u) for u in (row.get("discuss_users") or [])]
            return discuss_rows
        except Exception as e:
            logger.error("Failed to run alert_discussed_ticket_details: %s", e)
            return []

    async def realtime_alert_report_feedback(
        self,
        start: datetime,
        end: datetime,
        *,
        group_id: Optional[str] = None,
        service_name: Optional[str] = None,
    ) -> dict[str, Any]:
        """Report-feedback adoption funnel for alert_report in [start, end).

        Queries the ``reports`` collection (report_type=alert_report) to compute:
        - total_reports / adopted_reports / adopted_ticket_count / adoption_rate
        - by_version distribution (version_number via $setWindowFields)

        Mirrors the inspection funnel logic.
        """
        if self.db is None:
            return {}
        reports_collection = self.db["reports"]
        _report_version_window = {
            "$setWindowFields": {
                "partitionBy": "$ticket_id",
                "sortBy": {"created_at": 1},
                "output": {"version_number": {"$rank": {}}},
            },
        }
        _is_useful = {"$eq": ["$report_feedback", "useful"]}
        _has_feedback = {"$in": ["$report_feedback", ["useful", "not_useful"]]}
        pipeline = [
            {"$match": {"report_type": "alert_report"}},
            _report_version_window,
            {"$match": {"created_at": {"$gte": start, "$lt": end}}},
            *_reports_alert_lookup_stages(group_id=group_id, service_name=service_name),
            {
                "$facet": {
                    "totals": [
                        {
                            "$group": {
                                "_id": None,
                                "total_reports": {"$sum": 1},
                                "feedback_reports": {"$sum": {"$cond": [_has_feedback, 1, 0]}},
                                "adopted_reports": {"$sum": {"$cond": [_is_useful, 1, 0]}},
                            }
                        },
                    ],
                    "adopted_tickets": [
                        {"$match": {"report_feedback": "useful"}},
                        {"$group": {"_id": None, "tids": {"$addToSet": "$ticket_id"}}},
                        {
                            "$project": {
                                "_id": 0,
                                "adopted_ticket_count": {"$size": {"$ifNull": ["$tids", []]}},
                            }
                        },
                    ],
                    "by_version": [
                        {"$match": {"report_feedback": "useful"}},
                        {"$group": {"_id": "$version_number", "count": {"$sum": 1}}},
                        {"$project": {"_id": 0, "version": "$_id", "count": 1}},
                        {"$sort": {"version": 1}},
                    ],
                }
            },
        ]
        try:
            results = await reports_collection.aggregate(pipeline).to_list(length=1)
            raw = results[0] if results else {}

            totals_row = (raw.get("totals") or [{}])[0] if raw.get("totals") else {}
            adopted_tickets_row = (
                (raw.get("adopted_tickets") or [{}])[0] if raw.get("adopted_tickets") else {}
            )
            total_reports = int(totals_row.get("total_reports", 0) or 0)
            feedback_reports = int(totals_row.get("feedback_reports", 0) or 0)
            adopted_reports = int(totals_row.get("adopted_reports", 0) or 0)
            adopted_ticket_count = int(adopted_tickets_row.get("adopted_ticket_count", 0) or 0)
            adoption_rate = round(adopted_reports / total_reports, 4) if total_reports > 0 else 0.0
            feedback_rate = round(feedback_reports / total_reports, 4) if total_reports > 0 else 0.0

            by_version: list[dict] = []
            for v in raw.get("by_version") or []:
                ver = int(v.get("version", 0) or 0)
                cnt = int(v.get("count", 0) or 0)
                by_version.append(
                    {
                        "version": ver,
                        "count": cnt,
                        "label": f"第 {ver} 版",
                        "adoption_rate": round(cnt / total_reports, 4)
                        if total_reports > 0
                        else 0.0,
                        "adopt_share": round(cnt / adopted_reports, 4)
                        if adopted_reports > 0
                        else 0.0,
                    }
                )

            return {
                "total_reports": total_reports,
                "feedback_reports": feedback_reports,
                "adopted_reports": adopted_reports,
                "adopted_ticket_count": adopted_ticket_count,
                "adoption_rate": adoption_rate,
                "feedback_rate": feedback_rate,
                "by_version": by_version,
            }
        except Exception as e:
            logger.error("Failed to run realtime_alert_report_feedback: %s", e)
            return {}

    async def alert_report_feedback_adopted_tickets(
        self,
        start: datetime,
        end: datetime,
        *,
        group_id: Optional[str] = None,
        service_name: Optional[str] = None,
    ) -> set[str]:
        """Return ticket_ids that have at least one useful report_feedback for alert_report.

        Used to replace InfluxDB get_adopted_ticket_ids() for the
        'discussed but not adopted' metric.
        """
        if self.db is None:
            return set()
        reports_collection = self.db["reports"]
        pipeline = [
            {
                "$match": {
                    "report_type": "alert_report",
                    "report_feedback": "useful",
                    "created_at": {"$gte": start, "$lt": end},
                }
            },
            *_reports_alert_lookup_stages(group_id=group_id, service_name=service_name),
            {"$group": {"_id": "$ticket_id"}},
        ]
        try:
            result: set[str] = set()
            async for doc in reports_collection.aggregate(pipeline):
                tid = doc.get("_id")
                if tid is not None:
                    result.add(str(tid))
            return result
        except Exception as e:
            logger.error("Failed to run alert_report_feedback_adopted_tickets: %s", e)
            return set()

    async def realtime_inspection_stats(
        self,
        start: datetime,
        end: datetime,
        bucket_minutes: int = 60,
    ) -> dict[str, Any]:
        """Inspection-specific stats for [start, end).

        Returns overview counters, per-task ranking, execution trend,
        discuss stats, model distribution (per task), and agent distribution.
        """
        if self.db is None:
            return {}
        collection = self.db[self.REQUEST_LOGS_COLLECTION]

        is_error_cond = {
            "$cond": [
                {"$regexMatch": {"input": {"$ifNull": ["$answer", ""]}, "regex": "^\\[Error\\]"}},
                1,
                0,
            ]
        }
        duration_expr = {
            "$cond": [
                {"$ne": [{"$ifNull": ["$metadata.duration_ms", None]}, None]},
                "$metadata.duration_ms",
                {
                    "$cond": [
                        {
                            "$and": [
                                {"$ne": ["$answer", None]},
                                {"$gt": ["$updated_at", "$timestamp"]},
                            ]
                        },
                        {"$subtract": ["$updated_at", "$timestamp"]},
                        None,
                    ]
                },
            ]
        }
        _is_scheduled_log_cond = {
            "$in": [
                {"$ifNull": ["$metadata.run_mode", "scheduled"]},
                ["scheduled", "burst"],
            ]
        }
        _is_manual_log_cond = {"$eq": ["$metadata.run_mode", "manual"]}

        # --- 1. Per-task ranking ---
        # Collect raw durations so Python can compute percentiles
        task_pipeline = [
            {"$match": {"timestamp": {"$gte": start, "$lt": end}, "source": "inspection"}},
            {
                "$group": {
                    "_id": "$metadata.task_id",
                    "run_count": {"$sum": 1},
                    "scheduled_run_count": {"$sum": {"$cond": [_is_scheduled_log_cond, 1, 0]}},
                    "manual_run_count": {"$sum": {"$cond": [_is_manual_log_cond, 1, 0]}},
                    "error_count": {"$sum": is_error_cond},
                    "agent_name": {"$last": "$agent_name"},
                    "durations": {"$push": duration_expr},
                    "scheduled_durations": {
                        "$push": {"$cond": [_is_scheduled_log_cond, duration_expr, None]}
                    },
                    "models": {"$push": {"$ifNull": ["$metadata.model", ""]}},
                    "last_run": {"$max": "$timestamp"},
                }
            },
            {
                "$project": {
                    "_id": 0,
                    "task_id": "$_id",
                    "run_count": 1,
                    "scheduled_run_count": 1,
                    "manual_run_count": 1,
                    "error_count": 1,
                    "success_count": {"$subtract": ["$run_count", "$error_count"]},
                    "success_rate": {
                        "$cond": [
                            {"$gt": ["$run_count", 0]},
                            {
                                "$round": [
                                    {
                                        "$divide": [
                                            {"$subtract": ["$run_count", "$error_count"]},
                                            "$run_count",
                                        ]
                                    },
                                    4,
                                ]
                            },
                            0,
                        ]
                    },
                    "agent_name": 1,
                    "last_run": 1,
                    "durations": {
                        "$filter": {
                            "input": "$durations",
                            "as": "d",
                            "cond": {"$ne": ["$$d", None]},
                        }
                    },
                    "avg_duration_ms": {
                        "$avg": {
                            "$filter": {
                                "input": "$durations",
                                "as": "d",
                                "cond": {"$ne": ["$$d", None]},
                            }
                        }
                    },
                    "scheduled_avg_duration_ms": {
                        "$avg": {
                            "$filter": {
                                "input": "$scheduled_durations",
                                "as": "d",
                                "cond": {"$ne": ["$$d", None]},
                            }
                        }
                    },
                }
            },
            {"$sort": {"run_count": -1}},
            {"$limit": 10},
        ]
        # Wider task list for adoption 排行（与 task_ranking 前 10 图表解耦）
        task_pipeline_extended = [dict(s) if isinstance(s, dict) else s for s in task_pipeline]
        task_pipeline_extended[-1] = {"$limit": 200}

        # --- 2. Overview totals ---
        overview_pipeline = [
            {"$match": {"timestamp": {"$gte": start, "$lt": end}, "source": "inspection"}},
            {
                "$group": {
                    "_id": None,
                    "total_runs": {"$sum": 1},
                    "scheduled_runs": {"$sum": {"$cond": [_is_scheduled_log_cond, 1, 0]}},
                    "manual_runs": {"$sum": {"$cond": [_is_manual_log_cond, 1, 0]}},
                    "error_count": {"$sum": is_error_cond},
                    "unique_tasks": {"$addToSet": "$metadata.task_id"},
                    "durations": {"$push": duration_expr},
                    "scheduled_durations": {
                        "$push": {"$cond": [_is_scheduled_log_cond, duration_expr, None]}
                    },
                }
            },
            {
                "$project": {
                    "_id": 0,
                    "total_runs": 1,
                    "scheduled_runs": 1,
                    "manual_runs": 1,
                    "error_count": 1,
                    "success_count": {"$subtract": ["$total_runs", "$error_count"]},
                    "unique_tasks": {"$size": "$unique_tasks"},
                    "avg_duration_ms": {
                        "$avg": {
                            "$filter": {
                                "input": "$durations",
                                "as": "d",
                                "cond": {"$ne": ["$$d", None]},
                            }
                        }
                    },
                    "scheduled_avg_duration_ms": {
                        "$avg": {
                            "$filter": {
                                "input": "$scheduled_durations",
                                "as": "d",
                                "cond": {"$ne": ["$$d", None]},
                            }
                        }
                    },
                }
            },
        ]

        # --- 3. Execution trend ---
        trend_pipeline = [
            {"$match": {"timestamp": {"$gte": start, "$lt": end}, "source": "inspection"}},
            {
                "$group": {
                    "_id": {
                        "$dateTrunc": {
                            "date": "$timestamp",
                            "unit": "minute",
                            "binSize": bucket_minutes,
                            "timezone": "Asia/Shanghai",
                        }
                    },
                    "run_count": {"$sum": 1},
                    "scheduled_run_count": {"$sum": {"$cond": [_is_scheduled_log_cond, 1, 0]}},
                    "manual_run_count": {"$sum": {"$cond": [_is_manual_log_cond, 1, 0]}},
                    "error_count": {"$sum": is_error_cond},
                }
            },
            {
                "$project": {
                    "_id": 0,
                    "time_bucket": "$_id",
                    "run_count": 1,
                    "scheduled_run_count": 1,
                    "manual_run_count": 1,
                    "error_count": 1,
                    "success_count": {"$subtract": ["$run_count", "$error_count"]},
                }
            },
            {"$sort": {"time_bucket": 1}},
        ]

        # --- 4. Discuss stats ---
        discuss_pipeline = [
            {"$match": {"timestamp": {"$gte": start, "$lt": end}, "source": "inspection_discuss"}},
            {
                "$group": {
                    "_id": None,
                    "total_discuss": {"$sum": 1},
                    "unique_users": {"$addToSet": "$user_id"},
                    "unique_reports": {"$addToSet": "$ticket_id"},
                }
            },
            {
                "$project": {
                    "_id": 0,
                    "total_discuss": 1,
                    "unique_users": {"$size": "$unique_users"},
                    "unique_reports": {"$size": "$unique_reports"},
                }
            },
        ]

        # --- 5. Model distribution (inspection only) ---
        model_pipeline = [
            {"$match": {"timestamp": {"$gte": start, "$lt": end}, "source": "inspection"}},
            {
                "$group": {
                    "_id": {"$ifNull": ["$metadata.model", "unknown"]},
                    "run_count": {"$sum": 1},
                    "unique_tasks": {"$addToSet": "$metadata.task_id"},
                }
            },
            {"$sort": {"run_count": -1}},
            {"$limit": 10},
            {
                "$project": {
                    "_id": 0,
                    "model": "$_id",
                    "run_count": 1,
                    "unique_tasks": {"$size": "$unique_tasks"},
                }
            },
        ]

        # --- 6. Agent distribution ---
        agent_pipeline = [
            {"$match": {"timestamp": {"$gte": start, "$lt": end}, "source": "inspection"}},
            {
                "$group": {
                    "_id": "$agent_name",
                    "run_count": {"$sum": 1},
                    "error_count": {"$sum": is_error_cond},
                }
            },
            {"$sort": {"run_count": -1}},
            {"$limit": 10},
            {
                "$project": {
                    "_id": 0,
                    "agent_name": "$_id",
                    "run_count": 1,
                    "error_count": 1,
                    "success_count": {"$subtract": ["$run_count", "$error_count"]},
                }
            },
        ]

        # --- 7. Adoption funnel + version distribution (reports collection) ---
        # Global version_number: rank by created_at within ticket_id over ALL inspection reports,
        # then restrict to [start,end) on created_at for funnel denominators.
        reports_collection = self.db["reports"]
        _report_version_window = {
            "$setWindowFields": {
                "partitionBy": "$ticket_id",
                "sortBy": {"created_at": 1},
                "output": {"version_number": {"$rank": {}}},
            },
        }
        _is_useful = {"$eq": ["$report_feedback", "useful"]}
        _has_feedback = {"$in": ["$report_feedback", ["useful", "not_useful"]]}
        _is_scheduled_report = {
            "$or": [
                {"run_mode": "scheduled"},
                {"run_mode": "burst"},
                {"run_mode": {"$exists": False}},
                {"run_mode": None},
            ]
        }
        inspection_funnel_pipeline = [
            {"$match": {"report_type": "inspection"}},
            _report_version_window,
            {"$match": {"created_at": {"$gte": start, "$lt": end}}},
            {"$match": _is_scheduled_report},
            {
                "$facet": {
                    "totals": [
                        {
                            "$group": {
                                "_id": None,
                                "total_reports": {"$sum": 1},
                                "adopted_reports": {"$sum": {"$cond": [_is_useful, 1, 0]}},
                                "feedback_reports": {"$sum": {"$cond": [_has_feedback, 1, 0]}},
                                "auto_feedback_reports": {
                                    "$sum": {
                                        "$cond": [
                                            {
                                                "$and": [
                                                    _has_feedback,
                                                    {"$eq": ["$adoption_source", "auto"]},
                                                ]
                                            },
                                            1,
                                            0,
                                        ]
                                    }
                                },
                            }
                        },
                    ],
                    "adopted_tickets": [
                        {"$match": {"report_feedback": "useful"}},
                        {"$group": {"_id": None, "tids": {"$addToSet": "$ticket_id"}}},
                        {
                            "$project": {
                                "_id": 0,
                                "adopted_ticket_count": {"$size": {"$ifNull": ["$tids", []]}},
                            }
                        },
                    ],
                    "avg_adopted_version": [
                        {"$match": {"report_feedback": "useful"}},
                        {"$group": {"_id": None, "avg_ver": {"$avg": "$version_number"}}},
                    ],
                    "by_version": [
                        {"$match": {"report_feedback": "useful"}},
                        {"$group": {"_id": "$version_number", "count": {"$sum": 1}}},
                        {"$project": {"_id": 0, "version": "$_id", "count": 1}},
                        {"$sort": {"version": 1}},
                    ],
                }
            },
        ]
        task_report_adoption_pipeline = [
            {"$match": {"report_type": "inspection"}},
            _report_version_window,
            {
                "$match": {
                    "created_at": {"$gte": start, "$lt": end},
                    "task_id": {"$exists": True, "$nin": [None, ""]},
                }
            },
            {"$match": _is_scheduled_report},
            {
                "$group": {
                    "_id": "$task_id",
                    "report_count": {"$sum": 1},
                    "adopted_report_count": {"$sum": {"$cond": [_is_useful, 1, 0]}},
                    "feedback_report_count": {"$sum": {"$cond": [_has_feedback, 1, 0]}},
                    "manual_feedback_count": {
                        "$sum": {
                            "$cond": [
                                {"$and": [_has_feedback, {"$ne": ["$adoption_source", "auto"]}]},
                                1,
                                0,
                            ]
                        }
                    },
                }
            },
        ]
        task_first_adoption_pipeline = [
            {
                "$match": {
                    "report_type": "inspection",
                    "created_at": {"$gte": start, "$lt": end},
                    "task_id": {"$exists": True, "$nin": [None, ""]},
                }
            },
            {"$match": _is_scheduled_report},
            {"$group": {"_id": {"tid": "$task_id", "tk": "$ticket_id"}}},
            {
                "$lookup": {
                    "from": "reports",
                    "let": {"tk": "$_id.tk"},
                    "pipeline": [
                        {
                            "$match": {
                                "$expr": {
                                    "$and": [
                                        {"$eq": ["$report_type", "inspection"]},
                                        {"$eq": ["$ticket_id", "$$tk"]},
                                    ]
                                },
                            }
                        },
                        {"$sort": {"created_at": 1}},
                        {"$limit": 1},
                        {"$project": {"_id": 0, "report_feedback": 1}},
                    ],
                    "as": "fr",
                }
            },
            {
                "$addFields": {
                    "first_adopted": {
                        "$cond": [
                            {
                                "$and": [
                                    {"$gt": [{"$size": "$fr"}, 0]},
                                    {
                                        "$eq": [
                                            {"$arrayElemAt": ["$fr.report_feedback", 0]},
                                            "useful",
                                        ]
                                    },
                                ]
                            },
                            1,
                            0,
                        ],
                    },
                }
            },
            {
                "$group": {
                    "_id": "$_id.tid",
                    "tickets_in_window": {"$sum": 1},
                    "first_adopted_tickets": {"$sum": "$first_adopted"},
                }
            },
        ]

        try:
            import asyncio

            (
                overview_res,
                task_res,
                task_ext_res,
                trend_res,
                discuss_res,
                model_res,
                agent_res,
                funnel_res,
                task_report_adoption_res,
                task_first_adoption_res,
            ) = await asyncio.gather(
                collection.aggregate(overview_pipeline).to_list(length=1),
                collection.aggregate(task_pipeline).to_list(length=30),
                collection.aggregate(task_pipeline_extended).to_list(length=250),
                collection.aggregate(trend_pipeline).to_list(length=5000),
                collection.aggregate(discuss_pipeline).to_list(length=1),
                collection.aggregate(model_pipeline).to_list(length=15),
                collection.aggregate(agent_pipeline).to_list(length=15),
                reports_collection.aggregate(inspection_funnel_pipeline).to_list(length=1),
                reports_collection.aggregate(task_report_adoption_pipeline).to_list(length=500),
                reports_collection.aggregate(task_first_adoption_pipeline).to_list(length=500),
            )

            overview = (
                overview_res[0]
                if overview_res
                else {
                    "total_runs": 0,
                    "scheduled_runs": 0,
                    "manual_runs": 0,
                    "error_count": 0,
                    "success_count": 0,
                    "unique_tasks": 0,
                    "avg_duration_ms": None,
                    "scheduled_avg_duration_ms": None,
                }
            )
            discuss = (
                discuss_res[0]
                if discuss_res
                else {
                    "total_discuss": 0,
                    "unique_users": 0,
                    "unique_reports": 0,
                }
            )

            funnel_raw = funnel_res[0] if funnel_res else {}
            totals_row = (funnel_raw.get("totals") or [{}])[0] if funnel_raw.get("totals") else {}
            adopted_tickets_row = (
                (funnel_raw.get("adopted_tickets") or [{}])[0]
                if funnel_raw.get("adopted_tickets")
                else {}
            )
            total_reports = int(totals_row.get("total_reports", 0) or 0)
            adopted_reports = int(totals_row.get("adopted_reports", 0) or 0)
            adopted_ticket_count = int(adopted_tickets_row.get("adopted_ticket_count", 0) or 0)
            adoption_rate = round(adopted_reports / total_reports, 4) if total_reports > 0 else 0.0
            feedback_reports = int(totals_row.get("feedback_reports", 0) or 0)
            auto_feedback_reports = int(totals_row.get("auto_feedback_reports", 0) or 0)
            manual_feedback_reports = feedback_reports - auto_feedback_reports
            unfeedback_reports = total_reports - feedback_reports
            feedback_rate = round(feedback_reports / total_reports, 4) if total_reports > 0 else 0.0
            avg_adopted_version_row = (
                (funnel_raw.get("avg_adopted_version") or [{}])[0]
                if funnel_raw.get("avg_adopted_version")
                else {}
            )
            avg_adopted_version_val = avg_adopted_version_row.get("avg_ver")
            avg_adopted_version = (
                round(avg_adopted_version_val, 2) if avg_adopted_version_val is not None else None
            )

            by_version_raw = funnel_raw.get("by_version") or []
            by_version: list[dict] = []
            for v in by_version_raw:
                ver = int(v.get("version", 0) or 0)
                cnt = int(v.get("count", 0) or 0)
                by_version.append(
                    {
                        "version": ver,
                        "count": cnt,
                        "label": f"第 {ver} 版",
                        "adoption_rate": round(cnt / total_reports, 4)
                        if total_reports > 0
                        else 0.0,
                        "adopt_share": round(cnt / adopted_reports, 4)
                        if adopted_reports > 0
                        else 0.0,
                    }
                )

            first_by_task = {
                str(r["_id"]): r for r in (task_first_adoption_res or []) if r.get("_id")
            }
            task_adoption: list[dict] = []
            for r in task_report_adoption_res or []:
                tid = r.get("_id")
                if not tid:
                    continue
                tid_s = str(tid)
                rc = int(r.get("report_count", 0) or 0)
                arc = int(r.get("adopted_report_count", 0) or 0)
                frc = int(r.get("feedback_report_count", 0) or 0)
                mfc = int(r.get("manual_feedback_count", 0) or 0)
                fr = first_by_task.get(tid_s, {})
                tiw = int(fr.get("tickets_in_window", 0) or 0)
                fat = int(fr.get("first_adopted_tickets", 0) or 0)
                task_adoption.append(
                    {
                        "task_id": tid_s,
                        "report_count": rc,
                        "scheduled_report_count": rc,
                        "adopted_report_count": arc,
                        "feedback_report_count": frc,
                        "manual_feedback_count": mfc,
                        "adoption_rate": round(arc / rc, 4) if rc > 0 else 0.0,
                        "first_adoption_rate": round(fat / tiw, 4) if tiw > 0 else 0.0,
                    }
                )

            return {
                **overview,
                "task_ranking": task_res,
                "task_ranking_extended": task_ext_res,
                "trend": trend_res,
                "discuss": discuss,
                "model_distribution": model_res,
                "agent_ranking": agent_res,
                "adoption": {
                    "total_reports": total_reports,
                    "adopted_reports": adopted_reports,
                    "adoption_count": adopted_reports,
                    "adopted_ticket_count": adopted_ticket_count,
                    "adoption_rate": adoption_rate,
                    "feedback_reports": feedback_reports,
                    "auto_feedback_reports": auto_feedback_reports,
                    "manual_feedback_reports": manual_feedback_reports,
                    "unfeedback_reports": unfeedback_reports,
                    "avg_adopted_version": avg_adopted_version,
                    "feedback_rate": feedback_rate,
                    "by_version": by_version,
                    "task_adoption": task_adoption,
                },
            }
        except Exception as e:
            logger.error("Failed to run realtime_inspection_stats: %s", e)
            return {}

    async def alert_report_feedback_by_group(
        self,
        start: datetime,
        end: datetime,
    ) -> list[dict[str, Any]]:
        """Per-groupId feedback stats from reports + request_logs join.

        Returns a list of dicts, each containing:
        - group_id: the alert group ID (from request_logs metadata.groupId)
        - total: number of alert reports for this group
        - feedback: reports with report_feedback in (useful, not_useful)
        - feedback_rate: feedback / total

        Only groups with at least one alert_report are included.
        """
        if self.db is None:
            return []
        reports_col = self.db["reports"]
        pipeline: list[dict[str, Any]] = [
            {
                "$match": {
                    "report_type": "alert_report",
                    "created_at": {"$gte": start, "$lt": end},
                }
            },
            {
                "$lookup": {
                    "from": self.REQUEST_LOGS_COLLECTION,
                    "localField": "trace_id",
                    "foreignField": "trace_id",
                    "as": "_rl",
                }
            },
            {"$unwind": {"path": "$_rl", "preserveNullAndEmptyArrays": False}},
            {"$match": {"_rl.metadata.groupId": {"$exists": True, "$ne": None}}},
            {
                "$group": {
                    "_id": {"$toString": "$_rl.metadata.groupId"},
                    "total": {"$sum": 1},
                    "feedback": {
                        "$sum": {
                            "$cond": [
                                {"$in": ["$report_feedback", ["useful", "not_useful"]]},
                                1,
                                0,
                            ]
                        }
                    },
                }
            },
            {
                "$project": {
                    "_id": 0,
                    "group_id": "$_id",
                    "total": 1,
                    "feedback": 1,
                    "feedback_rate": {
                        "$cond": [
                            {"$gt": ["$total", 0]},
                            {"$round": [{"$divide": ["$feedback", "$total"]}, 4]},
                            0,
                        ]
                    },
                }
            },
        ]
        try:
            return await reports_col.aggregate(pipeline, allowDiskUse=True).to_list(length=5000)
        except Exception as e:
            logger.error("Failed to run alert_report_feedback_by_group: %s", e)
            return []

    # ------------------------------------------------------------------
    # 按标签聚合统计（tag-stats）
    # ------------------------------------------------------------------

    # source 分类：复用 database 模块级唯一真源
    _ALERT_SOURCES = ALERT_SOURCES
    _INSPECTION_SOURCES = INSPECTION_SOURCES
    _CONVERSATION_SOURCES = CONVERSATION_SOURCES

    UNTAGGED_ROW = "(未打标签)"
    NO_LINE_ROW = "(未填业务线)"

    async def _count_by_agent_for_sources(
        self, start: datetime, end: datetime, sources: list[str]
    ) -> dict[str, int]:
        """``{agent_name: request_count}`` for request_logs in ``sources``."""
        if self.db is None:
            return {}
        collection = self.db[self.REQUEST_LOGS_COLLECTION]
        pipeline = [
            {
                "$match": {
                    "timestamp": {"$gte": start, "$lt": end},
                    "source": {"$in": sources},
                    "agent_name": {"$ne": None},
                }
            },
            {"$group": {"_id": "$agent_name", "count": {"$sum": 1}}},
        ]
        try:
            rows = await collection.aggregate(pipeline, allowDiskUse=True).to_list(length=None)
            return {str(r["_id"]): int(r.get("count", 0)) for r in rows if r.get("_id")}
        except Exception as e:
            logger.error("Failed to run _count_by_agent_for_sources: %s", e)
            return {}

    async def _count_by_group_for_sources(
        self, start: datetime, end: datetime, sources: list[str]
    ) -> dict[str, int]:
        """``{group_id: request_count}`` for alert request_logs in ``sources``."""
        if self.db is None:
            return {}
        collection = self.db[self.REQUEST_LOGS_COLLECTION]
        pipeline = [
            {
                "$match": {
                    "timestamp": {"$gte": start, "$lt": end},
                    "source": {"$in": sources},
                    "metadata.groupId": {"$exists": True, "$ne": None},
                }
            },
            {"$group": {"_id": {"$toString": "$metadata.groupId"}, "count": {"$sum": 1}}},
        ]
        try:
            rows = await collection.aggregate(pipeline, allowDiskUse=True).to_list(length=None)
            return {str(r["_id"]): int(r.get("count", 0)) for r in rows if r.get("_id")}
        except Exception as e:
            logger.error("Failed to run _count_by_group_for_sources: %s", e)
            return {}

    async def _alert_cost_by_group(
        self, start: datetime, end: datetime
    ) -> dict[str, float]:
        """``{group_id: 告警花费}``——按告警组聚合 alert 类 source 的 llm_cost。

        与告警**次数**（``_count_by_group_for_sources``）同口径（按 groupId 归属），
        使业务线聚合里告警的次数与花费落到同一业务线，避免"次数按组、花费按 agent"撕裂。
        """
        if self.db is None:
            return {}
        collection = self.db[self.REQUEST_LOGS_COLLECTION]
        pipeline = [
            {
                "$match": {
                    "timestamp": {"$gte": start, "$lt": end},
                    "source": {"$in": self._ALERT_SOURCES},
                    "metadata.groupId": {"$exists": True, "$ne": None},
                    "llm_cost": {"$gt": 0},
                }
            },
            {"$group": {"_id": {"$toString": "$metadata.groupId"}, "cost": {"$sum": "$llm_cost"}}},
        ]
        try:
            rows = await collection.aggregate(pipeline, allowDiskUse=True).to_list(length=None)
            return {str(r["_id"]): float(r.get("cost") or 0.0) for r in rows if r.get("_id")}
        except Exception as e:
            logger.error("Failed to run _alert_cost_by_group: %s", e)
            return {}

    async def _alert_cost_by_agent(
        self, start: datetime, end: datetime
    ) -> dict[str, float]:
        """``{agent_name: 告警花费}``——按 agent 聚合 alert 类 source 的 llm_cost。

        用于从 ``cost_by_agent``（全 source）里剥离告警部分：非告警花费仍按 agent 归属，
        告警花费改按组归属（见 :meth:`_alert_cost_by_group`）。
        """
        if self.db is None:
            return {}
        collection = self.db[self.REQUEST_LOGS_COLLECTION]
        pipeline = [
            {
                "$match": {
                    "timestamp": {"$gte": start, "$lt": end},
                    "source": {"$in": self._ALERT_SOURCES},
                    "agent_name": {"$ne": None},
                    "llm_cost": {"$gt": 0},
                }
            },
            {"$group": {"_id": "$agent_name", "cost": {"$sum": "$llm_cost"}}},
        ]
        try:
            rows = await collection.aggregate(pipeline, allowDiskUse=True).to_list(length=None)
            return {str(r["_id"]): float(r.get("cost") or 0.0) for r in rows if r.get("_id")}
        except Exception as e:
            logger.error("Failed to run _alert_cost_by_agent: %s", e)
            return {}

    async def inspection_feedback_by_agent(
        self, start: datetime, end: datetime
    ) -> dict[str, dict[str, int]]:
        """``{agent_name: {total, feedback}}`` from reports(inspection) join request_logs."""
        if self.db is None:
            return {}
        reports_col = self.db["reports"]
        pipeline: list[dict[str, Any]] = [
            {
                "$match": {
                    "report_type": "inspection",
                    "created_at": {"$gte": start, "$lt": end},
                }
            },
            {
                "$lookup": {
                    "from": self.REQUEST_LOGS_COLLECTION,
                    "localField": "trace_id",
                    "foreignField": "trace_id",
                    "as": "_rl",
                }
            },
            {"$unwind": {"path": "$_rl", "preserveNullAndEmptyArrays": False}},
            {"$match": {"_rl.agent_name": {"$ne": None}}},
            {
                "$group": {
                    "_id": "$_rl.agent_name",
                    "total": {"$sum": 1},
                    "feedback": {
                        "$sum": {
                            "$cond": [
                                {"$in": ["$report_feedback", ["useful", "not_useful"]]},
                                1,
                                0,
                            ]
                        }
                    },
                }
            },
        ]
        try:
            rows = await reports_col.aggregate(pipeline, allowDiskUse=True).to_list(length=None)
            return {
                str(r["_id"]): {
                    "total": int(r.get("total", 0)),
                    "feedback": int(r.get("feedback", 0)),
                }
                for r in rows
                if r.get("_id")
            }
        except Exception as e:
            logger.error("Failed to run inspection_feedback_by_agent: %s", e)
            return {}

    async def agent_total_feedback(
        self, start: datetime, end: datetime
    ) -> dict[str, dict[str, int]]:
        """``{agent_name: {total, feedback}}``——agent **全维度**反馈触达率（非仅巡检）。

        反馈存储按类型分裂，任何单一数据源都覆盖不全（实测确认）：
        - 告警：只写 ``reports.report_feedback``（``request_logs.feedback`` 恒空）
        - 对话：只写 ``request_logs.feedback``（对话不产出 report）
        - 巡检：两处都写（值一致）

        故这里以 request_logs 为主表（分母=该 agent 全部触发，含告警+对话+巡检+其他），
        $lookup reports 合并两个反馈源，**按 trace 去重**判定"是否获人工反馈"（巡检两处都有
        只计一次）。这才是 agent 真实的反馈触达率；只算巡检 report 的
        :meth:`inspection_feedback_by_agent` 会因分母只含巡检而虚高（如纯巡检 agent 恒 ~100%）。
        """
        if self.db is None:
            return {}
        collection = self.db[self.REQUEST_LOGS_COLLECTION]
        _has = ["useful", "not_useful"]
        pipeline = [
            {"$match": {"timestamp": {"$gte": start, "$lt": end}, "agent_name": {"$ne": None}}},
            {
                "$lookup": {
                    "from": "reports",
                    "localField": "trace_id",
                    "foreignField": "trace_id",
                    "as": "_rpt",
                }
            },
            {
                "$addFields": {
                    "_has_fb": {
                        "$or": [
                            {"$in": ["$feedback", _has]},
                            {
                                "$anyElementTrue": {
                                    "$map": {
                                        "input": "$_rpt",
                                        "as": "r",
                                        "in": {"$in": ["$$r.report_feedback", _has]},
                                    }
                                }
                            },
                        ]
                    }
                }
            },
            {
                "$group": {
                    "_id": "$agent_name",
                    "total": {"$sum": 1},
                    "feedback": {"$sum": {"$cond": ["$_has_fb", 1, 0]}},
                }
            },
        ]
        try:
            rows = await collection.aggregate(pipeline, allowDiskUse=True).to_list(length=None)
            return {
                str(r["_id"]): {
                    "total": int(r.get("total", 0)),
                    "feedback": int(r.get("feedback", 0)),
                }
                for r in rows
                if r.get("_id")
            }
        except Exception as e:
            logger.error("Failed to run agent_total_feedback: %s", e)
            return {}

    _SORTABLE_KEYS = frozenset(
        {
            "agent_count",
            "alert_analysis_count",
            "inspection_count",
            "conversation_count",
            "llm_cost",
        }
    )

    async def _aggregate_grouped(
        self,
        start: datetime,
        end: datetime,
        *,
        key_field: str,
        special_row: str,
        agent_line_map: dict[str, Optional[str]],
        cost_by_agent: dict[str, float],
        agent_kept,
        group_kept,
        agent_buckets,
        group_buckets,
        sort_by: str,
        sort_order: str,
    ) -> dict[str, Any]:
        """业务线/标签聚合的共用核心。

        两个维度只差在四个策略函数上：

        - ``agent_kept(name) / group_kept(gid)``：筛选谓词（业务线维按标签筛，
          标签维按业务线筛）。
        - ``agent_buckets(name) / group_buckets(gid)``：把一个对象映射到它归属的
          bucket key 列表。业务线维返回单元素（单归属，无复制）；标签维返回多元素
          （**重复计数**，一个对象每个标签各计一次）。
        - ``key_field``：结果行主键字段名（``business_line`` / ``tag``）。
        - ``special_row``：兜底行 key（``NO_LINE_ROW`` / ``UNTAGGED_ROW``），钉表尾。

        无论哪种维度，``total_cost`` 都按 agent **去重**汇总（不随标签重复放大）。
        """
        # 1. 各维度原始数据（agent / group 维，两种聚合同源）
        alert_by_group = await self._count_by_group_for_sources(start, end, self._ALERT_SOURCES)
        # 告警花费按组/按 agent 各聚合一份：花费改与告警"次数"同口径（按组归属），
        # 从 cost_by_agent 里剥离告警部分后，剩余非告警花费仍按 agent 归属。
        alert_cost_by_group = await self._alert_cost_by_group(start, end)
        alert_cost_by_agent = await self._alert_cost_by_agent(start, end)
        inspection_by_agent = await self._count_by_agent_for_sources(
            start, end, self._INSPECTION_SOURCES
        )
        conversation_by_agent = await self._count_by_agent_for_sources(
            start, end, self._CONVERSATION_SOURCES
        )
        alert_fb_rows = await self.alert_report_feedback_by_group(start, end)
        alert_fb_by_group = {str(r["group_id"]): r for r in alert_fb_rows}
        inspection_fb_by_agent = await self.inspection_feedback_by_agent(start, end)

        # 2. 累加器：bucket key -> 指标
        def _new_row() -> dict[str, Any]:
            return {
                "agent_count": 0,
                "alert_analysis_count": 0,
                "inspection_count": 0,
                "conversation_count": 0,
                "_alert_fb_total": 0,
                "_alert_fb": 0,
                "_insp_fb_total": 0,
                "_insp_fb": 0,
                "llm_cost": 0.0,
            }

        acc: dict[str, dict[str, Any]] = {}

        def _rows_for(keys) -> list[dict[str, Any]]:
            return [acc.setdefault(k, _new_row()) for k in keys]

        # 3. agent_count（agent 归属）
        for agent_name in agent_line_map:
            if not agent_kept(agent_name):
                continue
            for row in _rows_for(agent_buckets(agent_name)):
                row["agent_count"] += 1

        # 4. 告警分析次数（group 归属）
        for group_id, count in alert_by_group.items():
            if not group_kept(group_id):
                continue
            for row in _rows_for(group_buckets(group_id)):
                row["alert_analysis_count"] += count

        # 5. 巡检 / 对话次数（agent 归属）
        for agent_name, count in inspection_by_agent.items():
            if not agent_kept(agent_name):
                continue
            for row in _rows_for(agent_buckets(agent_name)):
                row["inspection_count"] += count
        for agent_name, count in conversation_by_agent.items():
            if not agent_kept(agent_name):
                continue
            for row in _rows_for(agent_buckets(agent_name)):
                row["conversation_count"] += count

        # 6. 告警反馈率（group 归属）
        for group_id, fb in alert_fb_by_group.items():
            if not group_kept(group_id):
                continue
            for row in _rows_for(group_buckets(group_id)):
                row["_alert_fb_total"] += int(fb.get("total", 0))
                row["_alert_fb"] += int(fb.get("feedback", 0))

        # 7. 巡检反馈率（agent 归属）
        for agent_name, fb in inspection_fb_by_agent.items():
            if not agent_kept(agent_name):
                continue
            for row in _rows_for(agent_buckets(agent_name)):
                row["_insp_fb_total"] += int(fb.get("total", 0))
                row["_insp_fb"] += int(fb.get("feedback", 0))

        # 8. LLM 花费：非告警部分按 agent 归属、告警部分按组归属（与告警次数同口径）。
        #    total_cost = 实际落到各行的花费之和（保证 total_cost == Σrows.llm_cost）。
        #    注意：缺 groupId 的告警花费不计入（与"缺 groupId 告警次数不计入"口径一致），
        #    因此 total_cost 可能略小于 cost_by_agent 全量——这是刻意的口径统一，非丢数。
        total_cost = 0.0
        # 8a. 非告警花费按 agent：cost_by_agent（全 source）减去该 agent 的告警花费。
        for agent_name, cost in cost_by_agent.items():
            if not agent_kept(agent_name):
                continue
            non_alert = float(cost or 0.0) - float(alert_cost_by_agent.get(agent_name, 0.0))
            if non_alert:
                total_cost += non_alert
                for row in _rows_for(agent_buckets(agent_name)):
                    row["llm_cost"] += non_alert
        # 8b. 告警花费按组：与 alert_analysis_count 落到同一 bucket（仅有 groupId 的）。
        for group_id, cost in alert_cost_by_group.items():
            if not group_kept(group_id):
                continue
            c = float(cost or 0.0)
            if c:
                total_cost += c
                for row in _rows_for(group_buckets(group_id)):
                    row["llm_cost"] += c

        # 9. 组装行 + 计算反馈率（分母 0 → None）
        def _rate(num: int, den: int) -> Optional[float]:
            if den <= 0:
                return None
            return round(num / den, 4)

        rows: list[dict[str, Any]] = [
            {
                key_field: key,
                "agent_count": r["agent_count"],
                "alert_analysis_count": r["alert_analysis_count"],
                "inspection_count": r["inspection_count"],
                "conversation_count": r["conversation_count"],
                "alert_feedback_rate": _rate(r["_alert_fb"], r["_alert_fb_total"]),
                "inspection_feedback_rate": _rate(r["_insp_fb"], r["_insp_fb_total"]),
                "llm_cost": round(r["llm_cost"], 2),
            }
            for key, r in acc.items()
        ]

        # 10. 排序：普通行按 sort_by 排，兜底行钉表尾
        sort_key = sort_by if sort_by in self._SORTABLE_KEYS else "llm_cost"
        reverse = sort_order != "asc"
        normal_rows = [r for r in rows if r[key_field] != special_row]
        special_rows = [r for r in rows if r[key_field] == special_row]
        normal_rows.sort(key=lambda r: (r.get(sort_key) or 0), reverse=reverse)

        return {
            "range": {"start": start, "end": end},
            "rows": normal_rows + special_rows,
            "total_cost": round(total_cost, 2),
        }

    def _line_of(self, mapping: dict[str, Optional[str]], key: str) -> str:
        line = (mapping.get(key) or "").strip()
        return line or self.NO_LINE_ROW

    async def aggregate_by_business_line(
        self,
        start: datetime,
        end: datetime,
        *,
        agent_line_map: dict[str, Optional[str]],
        group_line_map: dict[str, Optional[str]],
        cost_by_agent: dict[str, float],
        agent_tag_map: Optional[dict[str, list[str]]] = None,
        group_tag_map: Optional[dict[str, list[str]]] = None,
        tags_filter: Optional[list[str]] = None,
        sort_by: str = "llm_cost",
        sort_order: str = "desc",
    ) -> dict[str, Any]:
        """按业务线聚合统计。

        业务线单选：一条 agent/group 记录只归属一个业务线，无复制计数。
        缺失/空业务线归 ``(未填业务线)`` 兜底行（钉表尾、不参与排序）。

        ``tags_filter``：自由标签筛选。在展开前过滤 agent/group——其 ``tags``
        含任一筛选值才计入（兜底行不受影响，但只统计被保留的记录）。
        ``total_cost`` 按 agent 去重汇总（受标签筛选影响）。
        """
        agent_tag_map = agent_tag_map or {}
        group_tag_map = group_tag_map or {}
        wanted_tags = set(tags_filter) if tags_filter else None

        def _agent_kept(agent_name: str) -> bool:
            if wanted_tags is None:
                return True
            return bool(set(agent_tag_map.get(agent_name) or []) & wanted_tags)

        def _group_kept(group_id: str) -> bool:
            if wanted_tags is None:
                return True
            return bool(set(group_tag_map.get(group_id) or []) & wanted_tags)

        return await self._aggregate_grouped(
            start,
            end,
            key_field="business_line",
            special_row=self.NO_LINE_ROW,
            agent_line_map=agent_line_map,
            cost_by_agent=cost_by_agent,
            agent_kept=_agent_kept,
            group_kept=_group_kept,
            agent_buckets=lambda name: [self._line_of(agent_line_map, name)],
            group_buckets=lambda gid: [self._line_of(group_line_map, gid)],
            sort_by=sort_by,
            sort_order=sort_order,
        )

    async def aggregate_by_tag(
        self,
        start: datetime,
        end: datetime,
        *,
        agent_line_map: dict[str, Optional[str]],
        group_line_map: dict[str, Optional[str]],
        agent_tag_map: dict[str, list[str]],
        group_tag_map: dict[str, list[str]],
        cost_by_agent: dict[str, float],
        business_lines: Optional[list[str]] = None,
        sort_by: str = "llm_cost",
        sort_order: str = "desc",
    ) -> dict[str, Any]:
        """按自由标签聚合统计（与业务线正交的第二维度）。

        与 :meth:`aggregate_by_business_line` 复用同一批原始计数查询，区别仅在
        bucket 分配：一个 agent/group 可携带多个标签，每个标签行各全量计一次
        （**重复计数**）——故跨标签合计可能大于实际总量。无标签的对象归
        ``(未打标签)`` 兜底行。

        ``business_lines``：可选，先按业务线过滤对象再展开到标签行（用于"业务线内
        标签"视图；不传则为"全局"视图）。

        返回结构与业务线聚合一致，但行主键是 ``tag`` 而非 ``business_line``；
        ``total_cost`` 为去重后的实际花费（不随标签重复放大）。
        """
        agent_tag_map = agent_tag_map or {}
        group_tag_map = group_tag_map or {}
        wanted_lines = set(business_lines) if business_lines else None

        def _agent_kept(agent_name: str) -> bool:
            if wanted_lines is None:
                return True
            return self._line_of(agent_line_map, agent_name) in wanted_lines

        def _group_kept(group_id: str) -> bool:
            if wanted_lines is None:
                return True
            return self._line_of(group_line_map, group_id) in wanted_lines

        def _agent_tags(agent_name: str) -> list[str]:
            tags = [t for t in (agent_tag_map.get(agent_name) or []) if t]
            return tags or [self.UNTAGGED_ROW]

        def _group_tags(group_id: str) -> list[str]:
            tags = [t for t in (group_tag_map.get(group_id) or []) if t]
            return tags or [self.UNTAGGED_ROW]

        return await self._aggregate_grouped(
            start,
            end,
            key_field="tag",
            special_row=self.UNTAGGED_ROW,
            agent_line_map=agent_line_map,
            cost_by_agent=cost_by_agent,
            agent_kept=_agent_kept,
            group_kept=_group_kept,
            agent_buckets=_agent_tags,
            group_buckets=_group_tags,
            sort_by=sort_by,
            sort_order=sort_order,
        )

    async def list_request_logs(
        self,
        *,
        sources: list[str],
        group_id: Optional[str] = None,
        agent_name: Optional[str] = None,
        task_id: Optional[str] = None,
        start: Optional[datetime] = None,
        end: Optional[datetime] = None,
        skip: int = 0,
        limit: int = 50,
    ) -> tuple[list[dict[str, Any]], int]:
        """通用单条明细查询（L4 下钻用）。

        按 ``sources`` + 可选 ``group_id`` / ``agent_name`` / ``task_id`` + 时间区间
        过滤 request_logs，按 ``timestamp`` 倒序分页返回投影后的单条记录与总数。
        """
        if self.db is None:
            return [], 0
        collection = self.db[self.REQUEST_LOGS_COLLECTION]

        filt: dict[str, Any] = {"source": {"$in": sources}}
        if start is not None or end is not None:
            ts: dict[str, Any] = {}
            if start is not None:
                ts["$gte"] = start
            if end is not None:
                ts["$lt"] = end
            filt["timestamp"] = ts
        if group_id is not None:
            filt["metadata.groupId"] = group_id
        if agent_name is not None:
            filt["agent_name"] = agent_name
        if task_id is not None:
            filt["metadata.task_id"] = task_id

        projection = {
            "_id": 0,
            "trace_id": 1,
            "ticket_id": 1,
            "agent_name": 1,
            "source": 1,
            "query": 1,
            "feedback": 1,
            "timestamp": 1,
            "llm_cost": 1,
            "metadata.groupId": 1,
            "metadata.duration_ms": 1,
            "metadata.task_id": 1,
        }
        try:
            total = await collection.count_documents(filt)
            cursor = (
                collection.find(filt, projection)
                .sort("timestamp", -1)
                .skip(max(0, int(skip)))
                .limit(max(1, int(limit)))
            )
            docs = await cursor.to_list(length=limit)
            return docs, int(total)
        except Exception as e:
            logger.error("Failed to run list_request_logs: %s", e)
            return [], 0
