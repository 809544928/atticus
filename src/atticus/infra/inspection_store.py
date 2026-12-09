"""巡检任务配置存储（MongoDB）。

- inspection_tasks：巡检任务配置（任务名、指令、agent、cron、通知组、开关、yjob_job_id 等）；
  支持逻辑删除，字段 deleted_at 有值表示已删除。
- 执行记录已迁移至 request_logs（source="inspection", ticket_id=task_id）。
"""

import logging
from typing import Any, Optional

# 仅查询未逻辑删除的任务时使用的过滤条件
_NOT_DELETED: dict[str, Any] = {
    "$or": [
        {"deleted_at": {"$exists": False}},
        {"deleted_at": None},
    ]
}

from bson import ObjectId
from bson.errors import InvalidId

from atticus.infra.database import get_mongo_database
from atticus.infra.timezone import now_utc

logger = logging.getLogger(__name__)


class InspectionTaskStore:
    """巡检任务配置存储（collection: inspection_tasks）。"""

    def __init__(self, db=None) -> None:
        self.db = db if db is not None else get_mongo_database()
        self.collection_name = "inspection_tasks"

    async def ensure_indexes(self) -> None:
        if self.db is None:
            return
        collection = self.db[self.collection_name]
        try:
            await collection.create_index(
                "yjob_job_id",
                unique=True,
                sparse=True,
                name="yjob_job_id_unique",
            )
            await collection.create_index("enabled")
            await collection.create_index("updated_at")
            await collection.create_index("deleted_at", sparse=True)
            logger.debug("InspectionTaskStore indexes ensured")
        except Exception as e:
            logger.warning(f"Failed to create indexes for inspection_tasks: {e}")

    async def create(self, doc: dict[str, Any]) -> str:
        """创建一条巡检任务，返回 _id 字符串。"""
        if self.db is None:
            logger.warning("MongoDB not configured, inspection task not saved")
            return ""
        collection = self.db[self.collection_name]
        now = now_utc()
        doc = dict(doc)
        doc.setdefault("created_at", now)
        doc.setdefault("updated_at", now)
        doc.setdefault("enabled", True)
        # auto_adoption_enabled 默认开启：同版本未劣化时自动点赞，加速反馈回收；
        # 劣化保护触发或用户手动关闭后会被置为 False。
        doc.setdefault("auto_adoption_enabled", True)
        # created_by / updated_by 由调用方传入，创建时 updated_by 与 created_by 一致
        if doc.get("created_by") is not None and doc.get("updated_by") is None:
            doc["updated_by"] = doc["created_by"]
        try:
            result = await collection.insert_one(doc)
            return str(result.inserted_id)
        except Exception as e:
            logger.error(f"Failed to create inspection task: {e}")
            return ""

    async def get_by_id(self, task_id: str) -> Optional[dict[str, Any]]:
        """根据 _id 查询单条任务（不含已逻辑删除）。"""
        if self.db is None:
            return None
        try:
            oid = ObjectId(task_id)
        except InvalidId:
            return None
        collection = self.db[self.collection_name]
        try:
            doc = await collection.find_one({"_id": oid, **_NOT_DELETED})
            return doc
        except Exception as e:
            logger.error(f"Failed to get inspection task: {e}")
            return None

    async def get_by_ids(self, task_ids: list[str]) -> dict[str, dict[str, Any]]:
        """批量按 _id 查询任务，返回 {task_id: doc}（不含已逻辑删除）。"""
        if self.db is None or not task_ids:
            return {}
        oids: list[ObjectId] = []
        id_map: dict[ObjectId, str] = {}
        for task_id in task_ids:
            try:
                oid = ObjectId(task_id)
            except InvalidId:
                continue
            oids.append(oid)
            id_map[oid] = task_id
        if not oids:
            return {}
        collection = self.db[self.collection_name]
        try:
            docs = await collection.find({"_id": {"$in": oids}, **_NOT_DELETED}).to_list(
                length=len(oids)
            )
            return {id_map[doc["_id"]]: doc for doc in docs if doc.get("_id") in id_map}
        except Exception as e:
            logger.error(f"Failed to batch get inspection tasks: {e}")
            return {}

    async def list_tasks(
        self,
        skip: int = 0,
        limit: int = 20,
        enabled: Optional[bool] = None,
        name_keyword: Optional[str] = None,
        notify_group: Optional[str] = None,
        agent_name: Optional[str] = None,
        burst_enabled: Optional[bool] = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """列表，按 updated_at 降序；仅返回未逻辑删除的任务。支持任务名模糊搜索、通知组精确筛选、agent_name 精确筛选。返回 (docs, total)。"""
        if self.db is None:
            return [], 0
        collection = self.db[self.collection_name]
        filt: dict[str, Any] = {**_NOT_DELETED}
        if enabled is not None:
            filt["enabled"] = enabled
        if name_keyword and name_keyword.strip():
            filt["name"] = {"$regex": name_keyword.strip(), "$options": "i"}
        if notify_group is not None and notify_group.strip():
            filt["notify_group"] = notify_group.strip()
        if agent_name is not None and agent_name.strip():
            filt["agent_name"] = agent_name.strip()
        if burst_enabled is not None:
            filt["burst_config.enabled"] = burst_enabled
        try:
            total = await collection.count_documents(filt)
            cursor = collection.find(filt).sort("updated_at", -1).skip(skip).limit(limit)
            docs = await cursor.to_list(length=limit)
            return docs, total
        except Exception as e:
            logger.error(f"Failed to list inspection tasks: {e}")
            return [], 0

    async def update(
        self, task_id: str, updates: dict[str, Any], *, touch_updated_at: bool = True
    ) -> bool:
        """按 _id 更新任务（只更新 updates 中的字段）。"""
        if self.db is None:
            return False
        try:
            oid = ObjectId(task_id)
        except InvalidId:
            return False
        updates = dict(updates)
        updates.pop("_id", None)
        if touch_updated_at:
            updates["updated_at"] = now_utc()
        collection = self.db[self.collection_name]
        try:
            result = await collection.update_one(
                {"_id": oid},
                {"$set": updates},
            )
            return result.matched_count > 0
        except Exception as e:
            logger.error(f"Failed to update inspection task: {e}")
            return False

    async def update_burst_state(self, task_id: str, burst_state: dict[str, Any]) -> bool:
        """原子更新 burst_state 子文档。"""
        if self.db is None:
            return False
        try:
            oid = ObjectId(task_id)
        except InvalidId:
            return False
        collection = self.db[self.collection_name]
        try:
            result = await collection.update_one(
                {"_id": oid},
                {"$set": {"burst_state": burst_state, "updated_at": now_utc()}},
            )
            return result.matched_count > 0
        except Exception:
            logger.exception("Failed to update burst_state for task %s", task_id)
            return False

    async def delete(self, task_id: str) -> bool:
        """按 _id 逻辑删除一条任务（设置 deleted_at）。"""
        if self.db is None:
            return False
        try:
            oid = ObjectId(task_id)
        except InvalidId:
            return False
        collection = self.db[self.collection_name]
        try:
            result = await collection.update_one(
                {"_id": oid},
                {"$set": {"deleted_at": now_utc()}},
            )
            return result.matched_count > 0
        except Exception as e:
            logger.error(f"Failed to delete inspection task: {e}")
            return False

    async def find_auto_adoption_disabled_tasks(self) -> list[dict[str, Any]]:
        """查找所有自动反馈关闭且任务仍在运行的巡检任务。

        "仍在运行"指 enabled=True 或 burst_config.enabled=True，即定时/burst 至少有一个开着。
        不做天数过滤，由调用方在 Python 侧逐个判断。
        """
        if self.db is None:
            return []
        collection = self.db[self.collection_name]
        filt: dict[str, Any] = {
            **_NOT_DELETED,
            "auto_adoption_enabled": False,
            "$or": [
                {"enabled": True},
                {"burst_config.enabled": True},
            ],
        }
        try:
            cursor = collection.find(filt)
            return await cursor.to_list(length=500)
        except Exception as e:
            logger.error(f"Failed to find auto_adoption_disabled tasks: {e}")
            return []
