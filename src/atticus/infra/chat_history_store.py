"""MongoDB queries for chat history (session list, session detail, etc.)."""

import logging
from datetime import datetime, timezone
from typing import Any

from atticus.infra.database import get_mongo_database
from atticus.infra.timezone import SHANGHAI_TZ, now_utc

logger = logging.getLogger(__name__)

COLLECTION_NAME = "request_logs"


def _source_filter(source: str | list[str]) -> Any:
    """规范化 source 过滤条件：单值用相等，多值用 ``$in``。

    用于 list_sessions / get_session_messages / delete_sessions 等接口
    在主菜单场景下同时检索老接口（``chat_send``）和新接口（``open_chat``）的
    ``request_logs``。其它显式 source 调用（alert_discuss / inspection_discuss
    / sop_harness / inspection_harness 等）继续传单字符串，行为与改动前完全一致。
    """
    if isinstance(source, (list, tuple, set)):
        values = [s for s in source if s]
        if not values:
            return None
        if len(values) == 1:
            return values[0]
        return {"$in": list(values)}
    return source


def _mongo_dt_to_shanghai(dt: Any) -> Any:
    """Convert a naive UTC datetime (as returned by MongoDB) to Asia/Shanghai.

    MongoDB stores all datetimes in UTC and returns them as naive (no tzinfo).
    We re-attach UTC, then convert to +08:00 so the API response carries the
    correct timezone for the frontend.
    """
    if isinstance(dt, datetime) and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).astimezone(SHANGHAI_TZ)
    return dt


class ChatHistoryStore:
    """Read-oriented store for chat history queries on request_logs."""

    def __init__(self) -> None:
        self.db = get_mongo_database()

    async def delete_sessions(
        self,
        user_id: str,
        session_ids: list[str],
        source: str | list[str] = "chat_send",
    ) -> int:
        """Soft-delete one or more sessions by marking their request_logs
        as deleted.

        Sets ``deleted: true`` and ``deleted_at`` on every request_log
        document that belongs to the given sessions, so subsequent
        list queries can filter them out cheaply in the $match stage.

        Returns:
            Number of documents marked as deleted.
        """
        if self.db is None or not session_ids:
            return 0

        collection = self.db[COLLECTION_NAME]
        now = now_utc()

        try:
            result = await collection.update_many(
                {
                    "user_id": user_id,
                    "source": _source_filter(source),
                    "session_id": {"$in": session_ids},
                },
                {"$set": {"deleted": True, "deleted_at": now}},
            )
            return result.modified_count
        except Exception as e:
            logger.error("Failed to soft-delete sessions: %s", e)
            return 0

    async def mark_discuss_deleted_by_ticket(
        self,
        ticket_id: str,
        source: str = "alert_discuss",
        exclude_session_id: str | None = None,
    ) -> int:
        """软删除该工单下的讨论记录。

        Args:
            ticket_id: 工单 ID。
            source: 讨论来源（alert_discuss / inspection_discuss）。
            exclude_session_id: 如果指定，保留该 session 的记录不删除
                （用于讨论中触发报告更新时，保留当前对话）。
        Returns:
            被标记删除的文档数量。
        """
        if self.db is None or not (ticket_id or "").strip():
            return 0
        collection = self.db[COLLECTION_NAME]
        now = now_utc()
        try:
            query: dict[str, Any] = {
                "ticket_id": ticket_id.strip(),
                "source": source,
            }
            if exclude_session_id:
                query["session_id"] = {"$ne": exclude_session_id}
            result = await collection.update_many(
                query,
                {"$set": {"deleted": True, "deleted_at": now}},
            )
            if result.modified_count:
                logger.info(
                    "mark_discuss_deleted_by_ticket: ticket_id=%s, source=%s, excluded=%s, count=%s",
                    ticket_id,
                    source,
                    exclude_session_id or "none",
                    result.modified_count,
                )
            return result.modified_count
        except Exception as e:
            logger.error("Failed to mark discuss deleted for ticket %s: %s", ticket_id, e)
            return 0

    async def list_sessions(
        self,
        user_id: str,
        start_time: datetime,
        end_time: datetime,
        limit: int = 50,
        source: str | list[str] = "chat_send",
    ) -> list[dict[str, Any]]:
        """List chat sessions grouped by session_id within a time range.

        Uses an aggregation pipeline:
        1. Match by user_id + timestamp range (hits compound index),
           excluding deleted documents via ``deleted: {$ne: true}``
        2. Sort by timestamp asc so $first/$last are correct
        3. Group by session_id to extract first/last fields
        4. Sort sessions by latest time desc
        5. Limit results

        Returns:
            List of dicts with keys:
            sessionId, question, agentName, startTime, latestTime
        """
        if self.db is None:
            return []

        collection = self.db[COLLECTION_NAME]

        match_filter: dict[str, Any] = {
            "user_id": user_id,
            "source": _source_filter(source),
            "timestamp": {"$gte": start_time, "$lte": end_time},
            "session_id": {"$ne": None},
            "deleted": {"$ne": True},
        }

        pipeline: list[dict[str, Any]] = [
            {"$match": match_filter},
            {"$sort": {"timestamp": 1}},
            {
                "$group": {
                    "_id": "$session_id",
                    "startTime": {"$first": "$timestamp"},
                    "latestTime": {"$last": "$updated_at"},
                    "firstQuery": {"$first": "$query"},
                    "forkedTitle": {"$first": "$metadata.forked_title"},
                    "agentName": {"$first": "$agent_name"},
                    "lastAnswer": {"$last": "$answer"},
                },
            },
            {"$sort": {"latestTime": -1}},
            {"$limit": limit},
            {
                "$project": {
                    "_id": 0,
                    "sessionId": "$_id",
                    "startTime": 1,
                    "latestTime": 1,
                    "question": {
                        "$cond": {
                            "if": {
                                "$and": [
                                    {"$ne": ["$firstQuery", None]},
                                    {"$ne": ["$firstQuery", ""]},
                                ]
                            },
                            "then": "$firstQuery",
                            "else": {"$ifNull": ["$forkedTitle", ""]},
                        }
                    },
                    "agentName": 1,
                    "answered": {
                        "$and": [
                            {"$ne": ["$lastAnswer", None]},
                            {"$ne": ["$lastAnswer", ""]},
                        ]
                    },
                },
            },
        ]

        try:
            cursor = collection.aggregate(pipeline)
            results = await cursor.to_list(length=limit)
            # Fix timezone: MongoDB returns naive UTC datetimes
            for doc in results:
                for key in ("startTime", "latestTime"):
                    if key in doc:
                        doc[key] = _mongo_dt_to_shanghai(doc[key])
            return results
        except Exception as e:
            logger.error(f"Failed to list sessions: {e}")
            return []

    async def get_session_messages(
        self,
        session_id: str,
        source: str | list[str] = "chat_send",
    ) -> list[dict[str, Any]]:
        """Get all request_logs for a session, sorted by timestamp asc.

        Each document contains:
        - query (user content), timestamp (user time)
        - answer (assistant content), updated_at (assistant time)

        Returns:
            List of raw log dicts with keys: query, answer, timestamp, updated_at
        """
        if self.db is None:
            return []

        collection = self.db[COLLECTION_NAME]

        try:
            cursor = collection.find(
                {"session_id": session_id, "source": _source_filter(source)},
                {
                    "_id": 0,
                    "trace_id": 1,
                    "query": 1,
                    "answer": 1,
                    "timestamp": 1,
                    "updated_at": 1,
                    "feedback": 1,
                    "agent_name": 1,
                    "metadata": 1,
                    "image_urls": 1,
                },
            ).sort("timestamp", 1)
            results = await cursor.to_list(length=500)
            # Fix timezone: MongoDB returns naive UTC datetimes
            for doc in results:
                for key in ("timestamp", "updated_at"):
                    if key in doc:
                        doc[key] = _mongo_dt_to_shanghai(doc[key])
            return results
        except Exception as e:
            logger.error(f"Failed to get session messages: {e}")
            return []

    @staticmethod
    def _report_doc_to_pseudo_log(report: dict[str, Any]) -> dict[str, Any]:
        """Convert a reports-collection document to a pseudo request_log dict
        that callers can prepend to the discuss message list."""
        doc: dict[str, Any] = {
            "trace_id": report.get("trace_id", ""),
            "query": "",
            "answer": report.get("content", ""),
            "agent_name": report.get("agent_name", ""),
            "timestamp": report.get("created_at"),
            "updated_at": report.get("updated_at"),
        }
        for key in ("timestamp", "updated_at"):
            if key in doc and doc[key] is not None:
                doc[key] = _mongo_dt_to_shanghai(doc[key])
        return doc

    async def _get_report_as_context(
        self,
        ticket_id: str,
        report_type: list[str],
        report_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Fetch a report and return it as a pseudo log document (query='', answer=report).

        If ``report_id`` is provided, fetches that exact version (anchored context).
        Otherwise falls back to the latest report (legacy behaviour).
        """
        try:
            from atticus.infra.report_store import ReportStore

            store = ReportStore()
            if report_id:
                report = await store.get_report_by_id(report_id)
            else:
                report = await store.get_latest_report(ticket_id, report_type=report_type)
            if report and report.get("content"):
                return self._report_doc_to_pseudo_log(report)
        except Exception as e:
            logger.warning(
                "Failed to get report from reports table for ticket %s: %s", ticket_id, e
            )
        return None

    @staticmethod
    def _extract_initial_report_id(logs: list[dict[str, Any]]) -> str | None:
        """Extract initial_report_id from the first log's metadata (if present)."""
        for log in logs:
            meta = log.get("metadata") or {}
            rid = meta.get("initial_report_id")
            if rid:
                return str(rid).strip() or None
        return None

    async def _get_discuss_messages(
        self,
        user_id: str,
        ticket_id: str,
        source: str,
        report_type: list[str],
    ) -> list[dict[str, Any]]:
        """Common implementation for all *_discuss history queries.

        Fetches request_logs for the given (user, ticket, source), then
        prepends pseudo-messages for report versions that existed when the
        discussion was started (all versions up to and including the one
        recorded in ``metadata.initial_report_id``).

        Versions created **after** the discussion started are expected to
        appear as real ``request_logs`` documents injected by
        ``notify_discuss_of_version_update``.

        When the user has no prior messages, a preview is generated from
        all existing versions so the discuss panel is not empty.
        """
        if self.db is None:
            return []

        collection = self.db[COLLECTION_NAME]

        try:
            cursor = collection.find(
                {
                    "user_id": user_id,
                    "ticket_id": ticket_id,
                    "source": source,
                    "deleted": {"$ne": True},
                },
                {
                    "_id": 0,
                    "session_id": 1,
                    "trace_id": 1,
                    "query": 1,
                    "answer": 1,
                    "timestamp": 1,
                    "updated_at": 1,
                    "feedback": 1,
                    "agent_name": 1,
                    "image_urls": 1,
                    "metadata": 1,
                },
            ).sort("timestamp", 1)
            results = await cursor.to_list(length=500)
            for doc in results:
                for key in ("timestamp", "updated_at"):
                    if key in doc:
                        doc[key] = _mongo_dt_to_shanghai(doc[key])

            initial_report_id = self._extract_initial_report_id(results) if results else None
            pseudo = await self._build_version_pseudo_messages(
                ticket_id,
                report_type,
                up_to_report_id=initial_report_id,
            )
            return pseudo + results
        except Exception as e:
            logger.error("Failed to get %s messages: %s", source, e)
            return []

    async def _build_version_pseudo_messages(
        self,
        ticket_id: str,
        report_type: list[str],
        up_to_report_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Generate pseudo-messages from report versions.

        - v1 is emitted as an initial report context message.
        - v2+ are emitted as version-update notification messages.

        If ``up_to_report_id`` is given, only versions up to and
        including that report are included.  If ``None`` (preview mode,
        user hasn't started a discussion), all existing versions are
        included.
        """
        from atticus.infra.report_store import ReportStore

        store = ReportStore()
        all_versions = await store.list_versions(ticket_id, report_type=report_type)
        if not all_versions:
            report = await self._get_report_as_context(ticket_id, report_type)
            if report:
                report["query"] = ""
                report["_is_report_context"] = True
                return [report]
            return []

        if up_to_report_id:
            cutoff = len(all_versions)
            for i, v in enumerate(all_versions):
                if v.get("report_id") == up_to_report_id:
                    cutoff = i + 1
                    break
            versions = all_versions[:cutoff]
        else:
            versions = all_versions

        msgs: list[dict[str, Any]] = []

        for idx, ver in enumerate(versions, start=1):
            ver_report = await store.get_report_by_id(ver.get("report_id", ""))
            if not ver_report or not ver_report.get("content"):
                continue
            display_name = ver.get("created_by") or "系统"
            created_at = ver.get("created_at")
            ts_str = (
                _mongo_dt_to_shanghai(created_at).strftime("%Y-%m-%d %H:%M")
                if created_at
                else "未知时间"
            )
            if idx == 1:
                footer = f"【报告生成】{display_name} 于 {ts_str} 生成了初始报告（v1）"
            else:
                footer = f"【报告更新】{display_name} 于 {ts_str} 触发了报告更新（v{idx}）"
            notification_text = f"{ver_report['content']}\n\n{footer}"
            msgs.append(
                {
                    "trace_id": ver_report.get("trace_id", ""),
                    "query": "",
                    "answer": notification_text,
                    "agent_name": ver_report.get("agent_name", ""),
                    "timestamp": _mongo_dt_to_shanghai(created_at) if created_at else None,
                    "metadata": {
                        "is_version_update_notification": True,
                        "report_version": idx,
                        "triggered_by": display_name,
                    },
                    "_is_report_context": True,
                }
            )

        return msgs

    async def get_alert_discuss_messages(
        self,
        user_id: str,
        ticket_id: str,
    ) -> list[dict[str, Any]]:
        """Get all request_logs for alert_discuss conversation.

        The report that was current when the discussion started is
        prepended as a context message (anchored via initial_report_id).
        """
        return await self._get_discuss_messages(
            user_id,
            ticket_id,
            "alert_discuss",
            ["alert_report"],
        )

    async def get_inspection_discuss_messages(
        self,
        user_id: str,
        ticket_id: str,
    ) -> list[dict[str, Any]]:
        """Get all request_logs for inspection_discuss conversation."""
        return await self._get_discuss_messages(
            user_id,
            ticket_id,
            "inspection_discuss",
            ["inspection"],
        )

    async def get_quality_risk_discuss_messages(
        self,
        user_id: str,
        ticket_id: str,
    ) -> list[dict[str, Any]]:
        """Get all request_logs for quality_risk_discuss conversation."""
        return await self._get_discuss_messages(
            user_id,
            ticket_id,
            "quality_risk_discuss",
            ["quality_risk"],
        )

    async def get_active_discuss_sessions(
        self,
        ticket_id: str,
        source: str,
    ) -> list[dict[str, Any]]:
        """Return distinct (user_id, session_id) pairs for active discuss sessions."""
        if self.db is None or not ticket_id:
            return []
        collection = self.db[COLLECTION_NAME]
        try:
            pipeline = [
                {
                    "$match": {
                        "ticket_id": ticket_id,
                        "source": source,
                        "deleted": {"$ne": True},
                        "session_id": {"$ne": None},
                    }
                },
                {
                    "$group": {
                        "_id": {"user_id": "$user_id", "session_id": "$session_id"},
                    }
                },
                {
                    "$project": {
                        "_id": 0,
                        "user_id": "$_id.user_id",
                        "session_id": "$_id.session_id",
                    }
                },
            ]
            return await collection.aggregate(pipeline).to_list(length=500)
        except Exception as e:
            logger.error("Failed to get active discuss sessions for ticket %s: %s", ticket_id, e)
            return []

    async def notify_discuss_of_version_update(
        self,
        ticket_id: str,
        source: str,
        created_by: str | None,
        report_content: str,
        version: int,
        exclude_session_id: str | None = None,
    ) -> int:
        """Inject a version-update notification into all active discuss sessions
        for *ticket_id* except the triggering user's session.

        For each target session, inserts a ``request_logs`` document and
        appends the notification to the LangGraph checkpoint so the LLM
        sees the new report on the next turn.

        Returns the number of sessions notified.
        """
        if self.db is None or not ticket_id:
            return 0

        discuss_source = source
        if discuss_source not in ("alert_discuss", "inspection_discuss", "quality_risk_discuss"):
            return 0

        sessions = await self.get_active_discuss_sessions(ticket_id, discuss_source)
        if not sessions:
            return 0

        from atticus.infra.trace_id_util import generate_trace_id

        triggered_by = (created_by or "").strip()
        display_name = triggered_by or "系统自动更新"
        now = now_utc()
        footer = f"{display_name} 于 {now.strftime('%Y-%m-%d %H:%M')} 触发了报告更新（v{version}）"
        notification_text = f"{report_content}\n\n{footer}"

        checkpoint_text = (
            f"[报告版本更新通知]\n"
            f"{display_name} 于 {now.strftime('%Y-%m-%d %H:%M')} "
            f"触发了报告更新，当前为第 {version} 版。\n"
            f"请在后续对话中以此版本报告内容为准。\n\n"
            f"--- 更新后的报告内容 ---\n"
            f"{report_content}"
        )
        dedup_tag = f"report_update:{ticket_id}:v{version}"

        collection = self.db[COLLECTION_NAME]
        count = 0
        for sess in sessions:
            uid = (sess.get("user_id") or "").strip()
            sid = (sess.get("session_id") or "").strip()
            if not uid or not sid:
                continue
            if triggered_by and uid == triggered_by:
                continue
            if exclude_session_id and sid == exclude_session_id:
                continue

            try:
                trace_id = generate_trace_id()
                await collection.insert_one(
                    {
                        "trace_id": trace_id,
                        "query": "",
                        "answer": notification_text,
                        "agent_name": "",
                        "user_id": uid,
                        "session_id": sid,
                        "ticket_id": ticket_id,
                        "source": discuss_source,
                        "timestamp": now,
                        "updated_at": now,
                        "metadata": {
                            "is_version_update_notification": True,
                            "report_version": version,
                            "triggered_by": triggered_by,
                        },
                    }
                )

                from atticus.infra.checkpointing import append_message_to_thread

                append_message_to_thread(
                    sid,
                    checkpoint_text,
                    role="human",
                    dedup_tag=dedup_tag,
                )

                count += 1
            except Exception as e:
                logger.error(
                    "Failed to notify discuss session (user=%s, session=%s): %s",
                    uid,
                    sid,
                    e,
                )

        if count:
            logger.info(
                "notify_discuss_of_version_update: ticket=%s, source=%s, notified=%d sessions",
                ticket_id,
                discuss_source,
                count,
            )
        return count

    async def get_trace_by_id(self, trace_id: str) -> dict[str, Any] | None:
        """Get a specific trace (request_log) by its trace_id.

        Returns the document regardless of whether it has an answer or not.
        The caller decides what to do based on the ``answer`` field
        (empty / partial / complete).

        Returns:
            A dict with keys: trace_id, session_id, query, answer,
            timestamp — or None if no matching trace exists.
        """
        if self.db is None:
            return None

        collection = self.db[COLLECTION_NAME]

        try:
            doc = await collection.find_one(
                {"trace_id": trace_id},
                {
                    "_id": 0,
                    "trace_id": 1,
                    "session_id": 1,
                    "query": 1,
                    "answer": 1,
                    "timestamp": 1,
                },
            )
            if doc:
                for key in ("timestamp",):
                    if key in doc:
                        doc[key] = _mongo_dt_to_shanghai(doc[key])
            return doc
        except Exception as e:
            logger.error(f"Failed to get trace by id: {e}")
            return None
