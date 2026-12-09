"""告警值班组标签存储（MongoDB 集合 ``alert_group_tags``，Atticus 自有）。

记录告警值班组（yqg_alert 的 group）打上的标签。``group_name`` 冗余存储，
写入时由后端实时调用 ``AlertApiClient.get_group_name_by_id`` 拿取，避免前端伪造。

注意：本 store 是**持久化**标签数据，与 ``agent_run_service.resolve_alert_group_tags()``
（运行时 Langfuse tag 注入，非持久化）是两回事。
"""

import logging
from typing import Any, Optional

from atticus.infra.database import get_mongo_database
from atticus.infra.timezone import now_utc

logger = logging.getLogger(__name__)


class AlertGroupTagStore:
    """告警值班组标签 CRUD。"""

    COLLECTION_NAME = "alert_group_tags"

    def __init__(self) -> None:
        self.db = get_mongo_database()

    async def ensure_indexes(self) -> None:
        if self.db is None:
            return
        try:
            await self.db[self.COLLECTION_NAME].create_index(
                "group_id", unique=True, name="group_id_unique"
            )
            logger.debug("AlertGroupTagStore indexes ensured")
        except Exception as e:
            logger.warning(f"Failed to create indexes for alert_group_tags: {e}")

    async def list_all(self) -> list[dict[str, Any]]:
        """列出所有打了标签记录的组（含 tags 为空但有记录的）。"""
        if self.db is None:
            return []
        try:
            cursor = self.db[self.COLLECTION_NAME].find(
                {}, projection={"_id": 0}
            ).sort("group_id", 1)
            return await cursor.to_list(length=None)
        except Exception as e:
            logger.error(f"Failed to list alert group tags: {e}")
            return []

    async def get(self, group_id: str) -> Optional[dict[str, Any]]:
        if self.db is None:
            return None
        try:
            return await self.db[self.COLLECTION_NAME].find_one(
                {"group_id": str(group_id)}, projection={"_id": 0}
            )
        except Exception as e:
            logger.error(f"Failed to get alert group tags for {group_id}: {e}")
            return None

    async def group_line_tag_maps(
        self,
    ) -> tuple[dict[str, Optional[str]], dict[str, list[str]]]:
        """单次扫表返回 ``(group_line_map, group_tag_map)``。

        - ``group_line_map``：``{group_id: business_line}``，供按业务线聚合。
        - ``group_tag_map``：``{group_id: tags}``，供标签筛选 / 标签聚合。

        两个映射历史上分两次 ``list_all()`` 拉取，实为对同一集合的重复扫描；
        合并为一次读取以省掉一趟全表查询。
        """
        rows = await self.list_all()
        line_map: dict[str, Optional[str]] = {}
        tag_map: dict[str, list[str]] = {}
        for r in rows:
            gid = r.get("group_id")
            if not gid:
                continue
            key = str(gid)
            line_map[key] = r.get("business_line")
            tag_map[key] = list(r.get("tags") or [])
        return line_map, tag_map

    async def upsert(
        self,
        group_id: str,
        tags: list[str],
        updated_by: str,
        business_line: Optional[str] = None,
    ) -> dict[str, Any]:
        """覆盖式 upsert（``tags=[]`` 也保留记录）。

        ``group_name`` 由后端实时拿取并冗余写入；前端传入的 name 不生效。
        ``business_line`` 单选，覆盖写入。
        """
        if self.db is None:
            raise RuntimeError("数据库不可用")
        gid = str(group_id)
        group_name = await self._resolve_group_name(gid)
        now = now_utc()
        set_doc: dict[str, Any] = {
            "tags": list(tags or []),
            "business_line": business_line,
            "updated_at": now,
            "updated_by": updated_by,
        }
        if group_name is not None:
            set_doc["group_name"] = group_name
        await self.db[self.COLLECTION_NAME].update_one(
            {"group_id": gid},
            {"$set": set_doc, "$setOnInsert": {"group_id": gid}},
            upsert=True,
        )
        return await self.get(gid) or {"group_id": gid, **set_doc}

    async def delete(self, group_id: str) -> bool:
        """彻底删除某个组的标签记录。"""
        if self.db is None:
            return False
        try:
            result = await self.db[self.COLLECTION_NAME].delete_one(
                {"group_id": str(group_id)}
            )
            return result.deleted_count > 0
        except Exception as e:
            logger.error(f"Failed to delete alert group tags for {group_id}: {e}")
            return False

    @staticmethod
    async def _resolve_group_name(group_id: str) -> Optional[str]:
        """实时拿组名（5min 缓存由 AlertApiClient 内部维护）。"""
        try:
            from atticus.tools.alert_api.client import get_alert_client

            client = get_alert_client()
            if client is None:
                return None
            return await client.get_group_name_by_id(group_id)
        except Exception as e:
            logger.warning(f"resolve group_name failed for {group_id}: {e}")
            return None
