"""工单存储（MongoDB），照抄 InspectionTaskStore 的 Store + 索引模式。

- ``tickets``：工单主体；幂等键唯一稀疏索引 + verify 调度索引 + status/created_at。
- ``ticket_events``：事件流；按 ticket_id + created_at 查询。
"""

import logging
from datetime import datetime
from typing import Any, Optional

from atticus.infra.database import get_mongo_database
from atticus.infra.timezone import now_utc

logger = logging.getLogger(__name__)


def build_ticket_filter(
    *,
    status: Optional[str] = None,
    priorities: Optional[list[str]] = None,
    sources: Optional[list[str]] = None,
    notify_groups: Optional[list[str]] = None,
    keyword: Optional[str] = None,
    owner_emails: Optional[list[str]] = None,
    created_after: Optional[datetime] = None,
) -> dict[str, Any]:
    """构造 tickets 查询条件，供列表与 KPI 计数共用。

    ``status`` 仅在列表按单状态过滤时传入；KPI 计数不传 status（按 status 分组聚合）。
    keyword 仅匹配 title + ticket_id（与前端 placeholder「搜索标题 / 工单ID」一致）。
    """
    filt: dict[str, Any] = {}
    if status:
        filt["status"] = status
    if priorities:
        filt["priority"] = {"$in": priorities}
    if sources:
        filt["source"] = {"$in": sources}
    if notify_groups:
        filt["source_meta.notify.group_id"] = {"$in": notify_groups}
    if owner_emails:
        filt["owner_email"] = {"$in": owner_emails}
    if created_after is not None:
        filt["created_at"] = {"$gte": created_after}
    if keyword and keyword.strip():
        kw = keyword.strip()
        filt["$or"] = [
            {"title": {"$regex": kw, "$options": "i"}},
            {"ticket_id": {"$regex": kw, "$options": "i"}},
        ]
    return filt


class TicketStore:
    """工单主体存储（collection: tickets），主键为业务 ``ticket_id``。"""

    def __init__(self, db=None) -> None:
        self.db = db if db is not None else get_mongo_database()
        self.collection_name = "tickets"

    async def ensure_indexes(self) -> None:
        if self.db is None:
            return
        collection = self.db[self.collection_name]
        try:
            await collection.create_index("ticket_id", unique=True, name="ticket_id_unique")
            # 幂等键唯一稀疏索引：去重靠它。允许 idempotency_key 缺省（稀疏）。
            await collection.create_index(
                "idempotency_key",
                unique=True,
                sparse=True,
                name="idempotency_key_unique",
            )
            # POST CHECK 调度查询：status + next_run_at。
            await collection.create_index(
                [("status", 1), ("verify_state.next_run_at", 1)],
                name="status_next_run_at",
            )
            await collection.create_index("status")
            await collection.create_index("created_at")
            await collection.create_index("updated_at")
            logger.debug("TicketStore indexes ensured")
        except Exception as e:
            logger.warning(f"Failed to create indexes for tickets: {e}")

    async def create(self, doc: dict[str, Any]) -> Optional[str]:
        """插入工单文档，返回 ticket_id；幂等键冲突时返回 None（由调用方处理去重）。"""
        if self.db is None:
            logger.warning("MongoDB not configured, ticket not saved")
            return None
        from pymongo.errors import DuplicateKeyError

        collection = self.db[self.collection_name]
        now = now_utc()
        doc = dict(doc)
        # model_dump() 会带出值为 None 的时间字段，setdefault 无法覆盖 None，需显式判空
        if doc.get("created_at") is None:
            doc["created_at"] = now
        if doc.get("updated_at") is None:
            doc["updated_at"] = now
        try:
            await collection.insert_one(doc)
            return doc.get("ticket_id")
        except DuplicateKeyError:
            logger.info(
                "ticket create deduped by unique index, idempotency_key=%s",
                doc.get("idempotency_key"),
            )
            return None
        except Exception as e:
            logger.error(f"Failed to create ticket: {e}")
            return None

    async def get_by_ticket_id(self, ticket_id: str) -> Optional[dict[str, Any]]:
        if self.db is None or not ticket_id:
            return None
        collection = self.db[self.collection_name]
        try:
            return await collection.find_one({"ticket_id": ticket_id})
        except Exception as e:
            logger.error(f"Failed to get ticket: {e}")
            return None

    async def get_by_idempotency_key(self, key: str) -> Optional[dict[str, Any]]:
        if self.db is None or not key:
            return None
        collection = self.db[self.collection_name]
        try:
            return await collection.find_one({"idempotency_key": key})
        except Exception as e:
            logger.error(f"Failed to get ticket by idempotency_key: {e}")
            return None

    async def list_tickets(
        self,
        *,
        skip: int = 0,
        limit: int = 20,
        status: Optional[str] = None,
        priorities: Optional[list[str]] = None,
        sources: Optional[list[str]] = None,
        notify_groups: Optional[list[str]] = None,
        keyword: Optional[str] = None,
        owner_emails: Optional[list[str]] = None,
        created_after: Optional[datetime] = None,
        sort_by: str = "created_at",
        sort_desc: bool = True,
    ) -> tuple[list[dict[str, Any]], int]:
        """工单列表，支持全文搜索 + 多维筛选 + 排序。返回 (docs, total)。"""
        if self.db is None:
            return [], 0
        collection = self.db[self.collection_name]
        filt = build_ticket_filter(
            status=status,
            priorities=priorities,
            sources=sources,
            notify_groups=notify_groups,
            keyword=keyword,
            owner_emails=owner_emails,
            created_after=created_after,
        )
        sort_field = (
            sort_by if sort_by in ("created_at", "updated_at", "priority") else "created_at"
        )
        direction = -1 if sort_desc else 1
        try:
            total = await collection.count_documents(filt)
            cursor = (
                collection.find(filt).sort(sort_field, direction).skip(skip).limit(limit)
            )
            docs = await cursor.to_list(length=limit)
            return docs, total
        except Exception as e:
            logger.error(f"Failed to list tickets: {e}")
            return [], 0

    async def count_by_status(
        self,
        *,
        priorities: Optional[list[str]] = None,
        sources: Optional[list[str]] = None,
        notify_groups: Optional[list[str]] = None,
        keyword: Optional[str] = None,
        owner_emails: Optional[list[str]] = None,
        created_after: Optional[datetime] = None,
    ) -> dict[str, int]:
        """各状态工单计数（KPI 卡片），随筛选联动。返回 {status: count, '__all__': total}。"""
        if self.db is None:
            return {}
        collection = self.db[self.collection_name]
        filt = build_ticket_filter(
            priorities=priorities,
            sources=sources,
            notify_groups=notify_groups,
            keyword=keyword,
            owner_emails=owner_emails,
            created_after=created_after,
        )
        try:
            pipeline: list[dict[str, Any]] = []
            if filt:
                pipeline.append({"$match": filt})
            pipeline.append({"$group": {"_id": "$status", "count": {"$sum": 1}}})
            rows = await collection.aggregate(pipeline).to_list(length=50)
            out: dict[str, int] = {}
            total = 0
            for r in rows:
                key = r.get("_id") or "unknown"
                cnt = int(r.get("count") or 0)
                out[key] = cnt
                total += cnt
            out["__all__"] = total
            return out
        except Exception as e:
            logger.error(f"Failed to count tickets by status: {e}")
            return {}

    async def update(self, ticket_id: str, updates: dict[str, Any]) -> bool:
        """按 ticket_id 更新字段（自动刷新 updated_at）。"""
        if self.db is None or not ticket_id:
            return False
        updates = dict(updates)
        updates.pop("_id", None)
        updates["updated_at"] = now_utc()
        collection = self.db[self.collection_name]
        try:
            result = await collection.update_one(
                {"ticket_id": ticket_id}, {"$set": updates}
            )
            return result.matched_count > 0
        except Exception as e:
            logger.error(f"Failed to update ticket: {e}")
            return False

    async def update_verify_state(self, ticket_id: str, verify_state: dict[str, Any]) -> bool:
        """原子更新 verify_state 子文档。"""
        if self.db is None or not ticket_id:
            return False
        collection = self.db[self.collection_name]
        try:
            result = await collection.update_one(
                {"ticket_id": ticket_id},
                {"$set": {"verify_state": verify_state, "updated_at": now_utc()}},
            )
            return result.matched_count > 0
        except Exception:
            logger.exception("Failed to update verify_state for ticket %s", ticket_id)
            return False

    async def delete_by_ticket_id(self, ticket_id: str) -> bool:
        if self.db is None or not ticket_id:
            return False
        try:
            res = await self.db[self.collection_name].delete_one({"ticket_id": ticket_id})
            return res.deleted_count > 0
        except Exception:
            logger.exception("Failed to delete ticket %s", ticket_id)
            return False

    async def find_due_for_verify(self, now: datetime, limit: int = 200) -> list[dict[str, Any]]:
        """查找处于 pending_verify 且 verify_state.next_run_at 已到期的工单。"""
        if self.db is None:
            return []
        collection = self.db[self.collection_name]
        from atticus.models.ticket_models import TicketStatus

        filt = {
            "status": TicketStatus.PENDING_VERIFY.value,
            "verify_state.next_run_at": {"$lte": now},
        }
        try:
            cursor = collection.find(filt).sort("verify_state.next_run_at", 1).limit(limit)
            return await cursor.to_list(length=limit)
        except Exception as e:
            logger.error(f"Failed to find tickets due for verify: {e}")
            return []


class TicketEventStore:
    """工单事件流存储（collection: ticket_events）。"""

    def __init__(self, db=None) -> None:
        self.db = db if db is not None else get_mongo_database()
        self.collection_name = "ticket_events"

    async def ensure_indexes(self) -> None:
        if self.db is None:
            return
        collection = self.db[self.collection_name]
        try:
            await collection.create_index("event_id", unique=True, name="event_id_unique")
            await collection.create_index(
                [("ticket_id", 1), ("created_at", 1)], name="ticket_id_created_at"
            )
            await collection.create_index([("ticket_id", 1), ("kind", 1)], name="ticket_id_kind")
            logger.debug("TicketEventStore indexes ensured")
        except Exception as e:
            logger.warning(f"Failed to create indexes for ticket_events: {e}")

    async def append(self, doc: dict[str, Any]) -> Optional[str]:
        """追加一条事件，返回 event_id。"""
        if self.db is None:
            return None
        collection = self.db[self.collection_name]
        doc = dict(doc)
        if doc.get("created_at") is None:
            doc["created_at"] = now_utc()
        try:
            await collection.insert_one(doc)
            return doc.get("event_id")
        except Exception as e:
            logger.error(f"Failed to append ticket event: {e}")
            return None

    async def list_by_ticket(self, ticket_id: str) -> list[dict[str, Any]]:
        if self.db is None or not ticket_id:
            return []
        collection = self.db[self.collection_name]
        try:
            cursor = collection.find({"ticket_id": ticket_id}).sort("created_at", 1)
            return await cursor.to_list(length=1000)
        except Exception as e:
            logger.error(f"Failed to list ticket events: {e}")
            return []

    async def get_latest(self, ticket_id: str, kind: str) -> Optional[dict[str, Any]]:
        """取某 ticket 下指定 kind 的最新一条事件（如最新 analysis）。"""
        if self.db is None or not ticket_id:
            return None
        collection = self.db[self.collection_name]
        try:
            cursor = (
                collection.find({"ticket_id": ticket_id, "kind": kind})
                .sort("created_at", -1)
                .limit(1)
            )
            docs = await cursor.to_list(length=1)
            return docs[0] if docs else None
        except Exception as e:
            logger.error(f"Failed to get latest ticket event: {e}")
            return None

    async def delete_by_ticket_id(self, ticket_id: str) -> int:
        if self.db is None or not ticket_id:
            return 0
        try:
            res = await self.db[self.collection_name].delete_many({"ticket_id": ticket_id})
            return int(res.deleted_count or 0)
        except Exception:
            logger.exception("Failed to delete ticket events %s", ticket_id)
            return 0

    async def get_by_event_id(self, event_id: str) -> Optional[dict[str, Any]]:
        if self.db is None or not event_id:
            return None
        collection = self.db[self.collection_name]
        try:
            return await collection.find_one({"event_id": event_id})
        except Exception as e:
            logger.error(f"Failed to get ticket event by id: {e}")
            return None
