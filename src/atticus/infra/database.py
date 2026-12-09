"""MongoDB database client and utilities.

Provides database connection and collections for:
- Execution reports
- Request logs
- Operation history
"""

import asyncio
import logging
import threading
from datetime import datetime
from typing import Any, Optional

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase
from pymongo.errors import ConnectionFailure

from atticus.infra.config import dynamic_settings
from atticus.infra.timezone import now_utc

logger = logging.getLogger(__name__)

# Sources whose request_logs should carry a computed ``metadata.duration_ms``
# on completion (now - timestamp). Inspection 以及告警分析/重新分析共用同一口径。
DURATION_TRACKED_SOURCES = frozenset({"inspection", "alert_analysis", "alert_reanalyze"})

# 统计口径下的 source 三分类（唯一真源，供 database / stats_store 共用）：
#   告警 = analysis + reanalyze（不含 discuss——讨论不算告警）
#   巡检 = inspection（不含 inspection_discuss）
#   对话 = chat_send / open_chat / open_chat_mcp
ALERT_SOURCES = ["alert_analysis", "alert_reanalyze"]
INSPECTION_SOURCES = ["inspection"]
CONVERSATION_SOURCES = ["chat_send", "open_chat", "open_chat_mcp"]

_local = threading.local()


def _current_loop_id() -> Optional[int]:
    """Return id() of the running event loop, or None if there isn't one."""
    try:
        loop = asyncio.get_running_loop()
        return id(loop)
    except RuntimeError:
        return None


def get_mongo_client() -> Optional[AsyncIOMotorClient]:
    """Get a per-thread MongoDB client instance.

    Each thread gets its own Motor client so that worker threads
    (which run their own event loop via ``asyncio.run()``) never
    share a client with the main uvicorn loop.

    If the current event loop differs from the one the cached client
    was created on, the old client is discarded and a fresh one is
    created — this prevents "attached to a different loop" /
    "Event loop is closed" errors.
    """
    client: Optional[AsyncIOMotorClient] = getattr(_local, "mongo_client", None)
    loop_id = _current_loop_id()

    if client is not None:
        cached_loop_id = getattr(_local, "mongo_loop_id", None)
        if loop_id is not None and cached_loop_id != loop_id:
            logger.info(
                "Event loop changed (old=%s, new=%s), recreating MongoDB client",
                cached_loop_id,
                loop_id,
            )
            _local.mongo_client = None
            _local.mongo_db = None
            client = None

    if client is None:
        if not dynamic_settings.mongodb_url:
            logger.warning("MongoDB URL not configured")
            return None
        try:
            client = AsyncIOMotorClient(
                dynamic_settings.mongodb_url,
                serverSelectionTimeoutMS=5000,
            )
            _local.mongo_client = client
            _local.mongo_loop_id = loop_id
            logger.info(f"MongoDB client created: {dynamic_settings.mongodb_url}")
        except Exception as e:
            logger.error(f"Failed to create MongoDB client: {e}")
            return None
    return client


def reset_thread_mongo() -> None:
    """Discard the thread-local Motor client/db.

    Must be called before ``asyncio.run()`` in worker threads so that a
    fresh Motor client is created on the new event loop instead of reusing
    one bound to an already-closed loop.
    """
    _local.mongo_client = None
    _local.mongo_db = None
    _local.mongo_loop_id = None


def get_mongo_database() -> Optional[AsyncIOMotorDatabase]:
    """Get a per-thread MongoDB database instance."""
    db: Optional[AsyncIOMotorDatabase] = getattr(_local, "mongo_db", None)
    if db is not None:
        cached_loop_id = getattr(_local, "mongo_loop_id", None)
        loop_id = _current_loop_id()
        if loop_id is not None and cached_loop_id != loop_id:
            db = None
    if db is None:
        client = get_mongo_client()
        if client is None:
            return None
        db = client[dynamic_settings.mongodb_database]
        _local.mongo_db = db
        logger.info(f"MongoDB database selected: {dynamic_settings.mongodb_database}")
    return db


async def check_mongodb_connection() -> bool:
    """Check if MongoDB connection is healthy.

    Returns:
        True if connected, False otherwise
    """
    try:
        client = get_mongo_client()
        if client is None:
            return False

        # Ping the database
        await client.admin.command("ping")
        return True
    except ConnectionFailure:
        logger.error("MongoDB connection failed")
        return False
    except Exception as e:
        logger.error(f"MongoDB health check failed: {e}")
        return False


class ExecutionReportStore:
    """Store and retrieve execution reports."""

    def __init__(self):
        self.db = get_mongo_database()
        self.collection_name = "execution_reports"

    async def save_report(
        self,
        report_id: str,
        query: str,
        report_content: str,
        metadata: Optional[dict[str, Any]] = None,
    ) -> str:
        """Save an execution report to MongoDB.

        Args:
            report_id: Report identifier
            query: Original user query
            report_content: Generated report content
            metadata: Additional metadata

        Returns:
            Report document ID
        """
        if self.db is None:
            logger.warning("MongoDB not configured, report not saved")
            return ""

        collection = self.db[self.collection_name]

        document = {
            "report_id": report_id,
            "query": query,
            "report_content": report_content,
            "metadata": metadata or {},
            "created_at": now_utc(),
            "updated_at": now_utc(),
        }

        try:
            result = await collection.insert_one(document)
            doc_id = str(result.inserted_id)
            logger.info(f"Report saved: {doc_id} (report_id: {report_id})")
            return doc_id
        except Exception as e:
            logger.error(f"Failed to save report: {e}")
            return ""

    async def get_report(self, report_id: str) -> Optional[dict]:
        """Get a report by report_id.

        Args:
            report_id: Report identifier

        Returns:
            Report document or None
        """
        if self.db is None:
            return None

        collection = self.db[self.collection_name]

        try:
            report = await collection.find_one({"report_id": report_id})
            return report
        except Exception as e:
            logger.error(f"Failed to get report: {e}")
            return None

    async def list_recent_reports(self, limit: int = 10) -> list[dict]:
        """List recent reports.

        Args:
            limit: Maximum number of reports to return

        Returns:
            List of report documents
        """
        if self.db is None:
            return []

        collection = self.db[self.collection_name]

        try:
            cursor = collection.find().sort("created_at", -1).limit(limit)
            reports = await cursor.to_list(length=limit)
            return reports
        except Exception as e:
            logger.error(f"Failed to list reports: {e}")
            return []


class RequestLogStore:
    """Store and retrieve request logs."""

    def __init__(self, db=None):
        self.db = db if db is not None else get_mongo_database()
        self.collection_name = "request_logs"

    async def ensure_indexes(self) -> None:
        """Ensure required indexes exist."""
        if self.db is None:
            return

        collection = self.db[self.collection_name]
        try:
            await collection.create_index("trace_id", unique=True)
            await collection.create_index("session_id")
            await collection.create_index([("user_id", 1), ("timestamp", -1)])
            await collection.create_index([("ticket_id", 1), ("source", 1)])
            await collection.create_index(
                [("timestamp", -1), ("source", 1)],
                name="timestamp_source_dashboard",
            )
            await collection.create_index(
                [("timestamp", -1), ("user_id", 1)],
                name="timestamp_userid_dashboard",
            )
            await collection.create_index(
                [("timestamp", -1), ("feedback", 1)],
                name="timestamp_feedback_dashboard",
            )
            # 巡检 auto-adoption baseline 聚合：按 task + run_mode + 时间倒序扫描
            await collection.create_index(
                [("metadata.task_id", 1), ("metadata.run_mode", 1), ("timestamp", -1)],
                name="inspection_task_runmode_ts",
                sparse=True,
            )
            logger.debug("RequestLogStore indexes ensured")
        except Exception as e:
            logger.warning(f"Failed to create indexes: {e}")

    async def log_request(
        self,
        trace_id: str,
        query: str,
        agent_name: Optional[str] = None,
        user_id: Optional[str] = None,
        session_id: Optional[str] = None,
        ticket_id: Optional[str] = None,
        source: Optional[str] = None,
        metadata: Optional[dict[str, Any]] = None,
        answer: Optional[str] = None,
        image_urls: Optional[list[str]] = None,
    ) -> str:
        """Log a user request.

        Args:
            trace_id: Unique trace identifier
            query: User query
            agent_name: Agent name (e.g. default or custom agent)
            user_id: User identifier
            session_id: Session ID for conversation tracking
            ticket_id: Ticket ID for listing by ticket (optional)
            source: Request source, e.g. chat_send, alert_analyze, alert_reanalyze, agent_run
            metadata: Additional metadata (do not put source here; use top-level source)
            answer: Final answer (optional at insert)
            image_urls: List of uploaded image URLs attached to this message

        Returns:
            Log document ID
        """
        if self.db is None:
            logger.warning("MongoDB not configured, request not logged")
            return ""

        collection = self.db[self.collection_name]

        now = now_utc()
        document = {
            "trace_id": trace_id,
            "query": query,
            "agent_name": agent_name,
            "user_id": user_id,
            "session_id": session_id,
            "ticket_id": ticket_id,
            "source": source,
            "metadata": metadata or {},
            "answer": answer,
            "timestamp": now,
            "updated_at": now,
        }
        if image_urls:
            document["image_urls"] = image_urls

        try:
            result = await collection.insert_one(document)
            doc_id = str(result.inserted_id)
            logger.debug(f"Request logged: {doc_id} (trace_id: {trace_id})")
            return doc_id
        except Exception as e:
            logger.error(f"Failed to log request: {e}")
            return ""

    async def update_answer(self, trace_id: str, answer: str) -> bool:
        """Update final answer for a request log.

        For logs whose ``source`` is in :data:`DURATION_TRACKED_SOURCES`
        (inspection / alert analysis) with missing ``metadata.duration_ms``,
        this also computes and writes the duration (now - timestamp) in ms.
        Failures here do not block: computation issues are swallowed.
        """
        if self.db is None:
            logger.warning("MongoDB not configured, request not updated")
            return False

        collection = self.db[self.collection_name]
        try:
            now = now_utc()
            existing = await collection.find_one(
                {"trace_id": trace_id},
                {"timestamp": 1, "source": 1, "metadata.duration_ms": 1},
            )

            update: dict[str, Any] = {"answer": answer, "updated_at": now}
            if existing and existing.get("source") in DURATION_TRACKED_SOURCES:
                existing_duration = (existing.get("metadata") or {}).get("duration_ms")
                if existing_duration is None:
                    start_ts = existing.get("timestamp")
                    if start_ts is not None:
                        try:
                            if start_ts.tzinfo is None:
                                from datetime import timezone as _tz

                                start_ts = start_ts.replace(tzinfo=_tz.utc)
                            duration_ms = int((now - start_ts).total_seconds() * 1000)
                            if duration_ms >= 0:
                                update["metadata.duration_ms"] = duration_ms
                        except Exception:
                            logger.debug(
                                "update_answer: failed to compute duration_ms, trace_id=%s",
                                trace_id,
                                exc_info=True,
                            )

            result = await collection.update_one(
                {"trace_id": trace_id},
                {"$set": update},
            )
            return result.matched_count > 0
        except Exception as e:
            logger.error(f"Failed to update request answer: {e}")
            return False

    async def mark_latest_scheduled_log_cutoff(self, task_id: str) -> bool:
        """Seal the latest scheduled inspection log of a task as baseline cutoff.

        Called when ``auto_adoption_enabled`` transitions from ``false`` to ``true``.
        The baseline calculator stops scanning when it encounters a log with
        ``metadata.baseline_cutoff == True``, effectively discarding that log
        and all older same-hash samples.

        Returns True when a log was updated; False when no scheduled log exists
        for the task yet (no-op is correct — baseline simply starts fresh).
        """
        if self.db is None or not task_id:
            return False
        collection = self.db[self.collection_name]
        try:
            result = await collection.find_one_and_update(
                {
                    "source": "inspection",
                    "metadata.task_id": task_id,
                    "metadata.run_mode": {"$in": ["scheduled", "burst"]},
                },
                {"$set": {"metadata.baseline_cutoff": True}},
                sort=[("timestamp", -1)],
            )
            return result is not None
        except Exception as e:
            logger.error(
                "Failed to mark baseline_cutoff for task %s: %s", task_id, e, exc_info=True
            )
            return False

    async def list_baseline_logs(
        self,
        task_id: str,
        instruction_hash: str,
        *,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        """Return scheduled inspection logs for baseline calculation.

        按 ``timestamp`` 从新到旧排序，限定 ``task_id + instruction_hash + run_mode=scheduled``。
        返回字段仅保留 baseline 计算所需：``trace_id / answer / timestamp /
        metadata.duration_ms / metadata.baseline_cutoff``。

        ``limit`` 应略大于样本数 N（给 baseline_cutoff / 失败样本留余量），
        调用方再做进一步过滤。
        """
        if self.db is None or not task_id or not instruction_hash:
            return []
        collection = self.db[self.collection_name]
        try:
            cursor = (
                collection.find(
                    {
                        "source": "inspection",
                        "metadata.task_id": task_id,
                        "metadata.run_mode": {"$in": ["scheduled", "burst"]},
                        "metadata.instruction_hash": instruction_hash,
                    },
                    {
                        "_id": 0,
                        "trace_id": 1,
                        "answer": 1,
                        "timestamp": 1,
                        "metadata.duration_ms": 1,
                        "metadata.baseline_cutoff": 1,
                    },
                )
                .sort("timestamp", -1)
                .limit(limit)
            )
            return await cursor.to_list(length=limit)
        except Exception as e:
            logger.error(
                "Failed to list baseline logs: task_id=%s, hash=%s: %s",
                task_id,
                instruction_hash,
                e,
                exc_info=True,
            )
            return []

    async def update_feedback(self, trace_id: str, feedback: str) -> bool:
        """Record or clear user feedback for a request log.

        Accepts three states:
        - 'useful'     → set feedback='useful'
        - 'not_useful' → set feedback='not_useful'
        - 'none' / ''  → unset feedback (cancel previous feedback)

        其它取值视为非法，按"清除"语义处理（与历史行为兼容）。
        """
        if self.db is None:
            logger.warning("MongoDB not configured, feedback not saved")
            return False

        collection = self.db[self.collection_name]
        try:
            normalized = (feedback or "").strip().lower()
            if normalized == "useful":
                feedback_value = "useful"
            elif normalized == "not_useful":
                feedback_value = "not_useful"
            else:
                feedback_value = None  # clear

            is_clear = feedback_value is None
            if is_clear:
                result = await collection.update_one(
                    {"trace_id": trace_id},
                    {"$unset": {"feedback": "", "feedback_at": ""}},
                )
            else:
                result = await collection.update_one(
                    {"trace_id": trace_id},
                    {"$set": {"feedback": feedback_value, "feedback_at": now_utc()}},
                )
            if result.matched_count > 0:
                logger.info(
                    f"Feedback {'cleared' if is_clear else 'recorded'}: trace_id={trace_id}"
                )
                return True
            logger.warning(f"Request log not found for feedback: trace_id={trace_id}")
            return False
        except Exception as e:
            logger.error(f"Failed to update feedback: {e}")
            return False

    async def mark_degraded_adopted(self, trace_id: str) -> bool:
        """Mark a request log as degraded-but-adopted so it is excluded from baseline."""
        if self.db is None or not trace_id:
            return False
        collection = self.db[self.collection_name]
        try:
            result = await collection.update_one(
                {"trace_id": trace_id},
                {"$set": {"metadata.degraded_adopted": True}},
            )
            return result.matched_count > 0
        except Exception as e:
            logger.error("Failed to mark degraded_adopted for %s: %s", trace_id, e)
            return False

    async def list_inspection_logs(
        self,
        task_id: Optional[str] = None,
        start_time: Optional[Any] = None,
        end_time: Optional[Any] = None,
        skip: int = 0,
        limit: int = 20,
        run_mode: Optional[str] = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """List inspection execution logs, optionally filtered by task_id / run_mode.

        Returns (docs, total) sorted by timestamp desc.
        ``run_mode`` filter: when provided, only logs with matching
        ``metadata.run_mode`` are returned. Legacy logs lacking the field are
        treated as ``scheduled`` (uses ``$in`` with explicit null match).
        """
        if self.db is None:
            return [], 0

        collection = self.db[self.collection_name]
        filt: dict[str, Any] = {"source": "inspection"}
        if task_id:
            filt["metadata.task_id"] = task_id
        if run_mode:
            if run_mode == "scheduled":
                filt["$or"] = [
                    {"metadata.run_mode": "scheduled"},
                    {"metadata.run_mode": {"$exists": False}},
                ]
            elif run_mode == "burst":
                filt["metadata.run_mode"] = "burst"
            else:
                filt["metadata.run_mode"] = run_mode
        if start_time or end_time:
            ts_filter: dict[str, Any] = {}
            if start_time:
                ts_filter["$gte"] = start_time
            if end_time:
                ts_filter["$lte"] = end_time
            filt["timestamp"] = ts_filter

        try:
            total = await collection.count_documents(filt)
            cursor = collection.find(filt).sort("timestamp", -1).skip(skip).limit(limit)
            docs = await cursor.to_list(length=limit)
            return docs, total
        except Exception as e:
            logger.error(f"Failed to list inspection logs: {e}")
            return [], 0

    async def get_log_by_trace_id(self, trace_id: str) -> Optional[dict[str, Any]]:
        """Get a single request log by trace_id."""
        if self.db is None or not trace_id:
            return None
        collection = self.db[self.collection_name]
        try:
            return await collection.find_one({"trace_id": trace_id})
        except Exception as e:
            logger.error(f"Failed to get log by trace_id: {e}")
            return None

    async def get_feedbacks_by_trace_ids(self, trace_ids: list[str]) -> dict[str, str]:
        """Batch fetch feedback per trace_id → ``{trace_id: feedback}``.

        Only includes entries with non-empty feedback. Missing trace_ids are
        absent from the result (callers should default to ``None``).
        """
        if self.db is None or not trace_ids:
            return {}
        collection = self.db[self.collection_name]
        try:
            cursor = collection.find(
                {"trace_id": {"$in": trace_ids}, "feedback": {"$nin": [None, ""]}},
                {"trace_id": 1, "feedback": 1},
            )
            docs = await cursor.to_list(length=len(trace_ids))
            return {d["trace_id"]: d["feedback"] for d in docs if d.get("trace_id")}
        except Exception as e:
            logger.error(f"Failed to batch get feedback by trace_ids: {e}")
            return {}

    async def get_any_latest_by_ticket_id(self, ticket_id: str) -> Optional[dict[str, Any]]:
        """Get the most recent request log for a given ticket_id (any answer state)."""
        if self.db is None or not ticket_id:
            return None

        collection = self.db[self.collection_name]
        try:
            cursor = (
                collection.find(
                    {
                        "ticket_id": ticket_id,
                        "source": {"$in": ["alert_analysis", "alert_reanalyze"]},
                    }
                )
                .sort("updated_at", -1)
                .limit(1)
            )
            docs = await cursor.to_list(length=1)
            return docs[0] if docs else None
        except Exception as e:
            logger.error(f"Failed to get any latest log by ticket_id: {e}")
            return None

    async def bulk_set_llm_cost(
        self, pairs: list[tuple[str, float]]
    ) -> Optional[int]:
        """按 trace_id 批量回写 llm_cost；upsert=False，孤儿 trace 跳过。

        - ``None``：**未成功写入**——MongoDB 未配置（``self.db is None``）或
          ``bulk_write`` 抛异常。调用方应据此判定失败（脚本 return 非 0）。
        - ``0``：成功执行但未匹配到任何 trace（孤儿 / 已是相同值）或入参为空。
        - ``> 0``：实际修改的文档数。

        写入侧仅持久化 ``cost > 0`` 的 trace（与读侧 ``aggregate_cost_by_agent``
        ``$gt: 0`` 口径一致）。异常吞掉 warning、返回 ``None`` 不抛——这条路径是
        collector 旁路，不能影响 InfluxDB 主写；但用 ``None`` 与「成功但 0 变更」
        区分开，避免整批失败被误判为成功。
        """
        if self.db is None:
            return None
        if not pairs:
            return 0
        from pymongo import UpdateOne

        ops = [
            UpdateOne({"trace_id": tid}, {"$set": {"llm_cost": float(cost)}})
            for tid, cost in pairs
            if tid and cost is not None and float(cost) > 0
        ]
        if not ops:
            return 0
        collection = self.db[self.collection_name]
        try:
            res = await collection.bulk_write(ops, ordered=False)
            return int(getattr(res, "modified_count", 0) or 0)
        except Exception as e:
            logger.warning("bulk_set_llm_cost failed (ops=%d): %s", len(ops), e)
            return None

    async def aggregate_cost_by_agent(
        self, start: datetime, end: datetime
    ) -> dict[str, float]:
        """按 agent_name 聚合 ``[start, end)`` 区间的 llm_cost 总和。

        走 ``[timestamp -1, source 1]`` 索引前缀；只统计 ``llm_cost > 0`` 的文档。
        无 agent_name 的归到 empty key 并丢弃。失败返回 {}（永不抛）。
        """
        if self.db is None:
            return {}
        collection = self.db[self.collection_name]
        try:
            pipeline = [
                {
                    "$match": {
                        "timestamp": {"$gte": start, "$lt": end},
                        "llm_cost": {"$gt": 0},
                    }
                },
                {
                    "$group": {
                        "_id": "$agent_name",
                        "cost": {"$sum": "$llm_cost"},
                    }
                },
            ]
            docs = await collection.aggregate(pipeline).to_list(length=None)
        except Exception as e:
            logger.warning("aggregate_cost_by_agent failed: %s", e)
            return {}
        result: dict[str, float] = {}
        for d in docs:
            name = d.get("_id") or ""
            if not name:
                continue
            try:
                result[name] = round(float(d.get("cost") or 0.0), 6)
            except (TypeError, ValueError):
                continue
        return result

    # 花费下钻维度 source 口径：复用模块级唯一真源（见文件顶部 ALERT_SOURCES 等）
    ALERT_COST_SOURCES = ALERT_SOURCES
    INSPECTION_COST_SOURCES = INSPECTION_SOURCES
    CONVERSATION_COST_SOURCES = CONVERSATION_SOURCES
    # 缺失归因键（与 render 端展示文案对齐）
    UNKNOWN_GROUP_KEY = "__unknown__"

    async def aggregate_cost_by_alert_group(
        self, start: datetime, end: datetime, limit: int = 50
    ) -> list[dict[str, Any]]:
        """按告警值班组（``metadata.groupId``）聚合 ``[start, end)`` 的 llm_cost。

        口径：``source ∈ {alert_analysis, alert_reanalyze}``、``llm_cost > 0``。
        缺 groupId 的归到 ``UNKNOWN_GROUP_KEY`` 桶（诚实展示归因缺失）。
        返回按 cost 降序的 ``[{group_id, cost, trace_count}, ...]``（含未知桶）。
        失败返回 ``[]``（永不抛）。
        """
        if self.db is None:
            return []
        collection = self.db[self.collection_name]
        try:
            pipeline = [
                {
                    "$match": {
                        "timestamp": {"$gte": start, "$lt": end},
                        "source": {"$in": self.ALERT_COST_SOURCES},
                        "llm_cost": {"$gt": 0},
                    }
                },
                {
                    "$group": {
                        "_id": {
                            "$ifNull": ["$metadata.groupId", self.UNKNOWN_GROUP_KEY]
                        },
                        "cost": {"$sum": "$llm_cost"},
                        "trace_count": {"$sum": 1},
                    }
                },
                {"$sort": {"cost": -1}},
                {"$limit": int(limit)},
            ]
            docs = await collection.aggregate(pipeline).to_list(length=None)
        except Exception as e:
            logger.warning("aggregate_cost_by_alert_group failed: %s", e)
            return []
        out: list[dict[str, Any]] = []
        for d in docs:
            gid = d.get("_id")
            try:
                cost = round(float(d.get("cost") or 0.0), 6)
            except (TypeError, ValueError):
                continue
            out.append(
                {
                    "group_id": "" if gid == self.UNKNOWN_GROUP_KEY else str(gid),
                    "cost": cost,
                    "trace_count": int(d.get("trace_count") or 0),
                }
            )
        return out

    async def aggregate_cost_by_inspection_task(
        self, start: datetime, end: datetime, limit: int = 50
    ) -> list[dict[str, Any]]:
        """按巡检任务（``metadata.task_id``）聚合 ``[start, end)`` 的 llm_cost。

        口径：``source ∈ {inspection}``、``llm_cost > 0``。缺 task_id 的归未知桶。
        返回按 cost 降序的 ``[{task_id, cost, trace_count}, ...]``。失败返回 ``[]``。
        """
        if self.db is None:
            return []
        collection = self.db[self.collection_name]
        try:
            pipeline = [
                {
                    "$match": {
                        "timestamp": {"$gte": start, "$lt": end},
                        "source": {"$in": self.INSPECTION_COST_SOURCES},
                        "llm_cost": {"$gt": 0},
                    }
                },
                {
                    "$group": {
                        "_id": {
                            "$ifNull": ["$metadata.task_id", self.UNKNOWN_GROUP_KEY]
                        },
                        "cost": {"$sum": "$llm_cost"},
                        "trace_count": {"$sum": 1},
                    }
                },
                {"$sort": {"cost": -1}},
                {"$limit": int(limit)},
            ]
            docs = await collection.aggregate(pipeline).to_list(length=None)
        except Exception as e:
            logger.warning("aggregate_cost_by_inspection_task failed: %s", e)
            return []
        out: list[dict[str, Any]] = []
        for d in docs:
            tid = d.get("_id")
            try:
                cost = round(float(d.get("cost") or 0.0), 6)
            except (TypeError, ValueError):
                continue
            out.append(
                {
                    "task_id": "" if tid == self.UNKNOWN_GROUP_KEY else str(tid),
                    "cost": cost,
                    "trace_count": int(d.get("trace_count") or 0),
                }
            )
        return out

    async def aggregate_cost_by_source_category(
        self, start: datetime, end: datetime
    ) -> dict[str, float]:
        """按大类（告警 / 巡检 / 对话 / 其他）聚合 ``[start, end)`` 的 llm_cost。

        返回 ``{"alert": x, "inspection": y, "conversation": z, "other": w}``。
        失败返回全 0（永不抛）。
        """
        zero = {"alert": 0.0, "inspection": 0.0, "conversation": 0.0, "other": 0.0}
        if self.db is None:
            return dict(zero)
        collection = self.db[self.collection_name]
        try:
            pipeline = [
                {
                    "$match": {
                        "timestamp": {"$gte": start, "$lt": end},
                        "llm_cost": {"$gt": 0},
                    }
                },
                {"$group": {"_id": "$source", "cost": {"$sum": "$llm_cost"}}},
            ]
            docs = await collection.aggregate(pipeline).to_list(length=None)
        except Exception as e:
            logger.warning("aggregate_cost_by_source_category failed: %s", e)
            return dict(zero)
        alert_set = set(self.ALERT_COST_SOURCES)
        insp_set = set(self.INSPECTION_COST_SOURCES)
        conv_set = set(self.CONVERSATION_COST_SOURCES)
        out = dict(zero)
        for d in docs:
            src = d.get("_id") or ""
            try:
                cost = float(d.get("cost") or 0.0)
            except (TypeError, ValueError):
                continue
            if src in alert_set:
                out["alert"] += cost
            elif src in insp_set:
                out["inspection"] += cost
            elif src in conv_set:
                out["conversation"] += cost
            else:
                out["other"] += cost
        return {k: round(v, 6) for k, v in out.items()}
