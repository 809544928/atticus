"""External skill 全局版本表 (collection: external_skill_versions)。

主键 (item_id, commit_sha)，多 agent 共享同 sha；ref_count 原子 $inc，归 0 立即 GC。
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any, Optional

from pymongo import ReturnDocument

from atticus.infra.database import get_mongo_database
from atticus.infra.timezone import now_utc

logger = logging.getLogger(__name__)

COLLECTION_NAME = "external_skill_versions"


class ExternalSkillStore:
    """Per-(item_id, commit_sha) 行的版本表 store。"""

    def __init__(self) -> None:
        self.db = get_mongo_database()
        self.collection_name = COLLECTION_NAME

    async def ensure_indexes(self) -> None:
        """复合唯一主键 + item_id + draft GC 复合索引。"""
        if self.db is None:
            return
        collection = self.db[self.collection_name]
        try:
            await collection.create_index(
                [("item_id", 1), ("commit_sha", 1)],
                unique=True,
                name="item_sha_unique",
            )
            await collection.create_index("item_id", name="item_id_idx")
            # GC 扫描查询为 (ref_count==0, updated_at<cutoff)；不再按 draft 过滤
            # （ref=0 既覆盖未 save 的孤儿草稿，也覆盖 decr 归 0 后 OSS 删除失败的待重试行）
            await collection.create_index(
                [("ref_count", 1), ("updated_at", 1)],
                name="ref_count_gc_idx",
            )
            logger.debug("ExternalSkillStore indexes ensured")
        except Exception as e:
            logger.warning("Failed to create indexes for %s: %s", self.collection_name, e)

    async def get_version(
        self, item_id: str, commit_sha: str
    ) -> Optional[dict[str, Any]]:
        if self.db is None or not item_id or not commit_sha:
            return None
        collection = self.db[self.collection_name]
        try:
            return await collection.find_one(
                {"item_id": item_id, "commit_sha": commit_sha}
            )
        except Exception as e:
            logger.error("get_version(%s, %s) failed: %s", item_id, commit_sha, e)
            return None

    async def get_versions_by_refs(
        self, refs: list[dict[str, str]]
    ) -> list[dict[str, Any]]:
        """按 [{item_id, commit_sha}] 批量取条目。"""
        if self.db is None or not refs:
            return []
        or_clauses = [
            {"item_id": r.get("item_id"), "commit_sha": r.get("commit_sha")}
            for r in refs
            if r.get("item_id") and r.get("commit_sha")
        ]
        if not or_clauses:
            return []
        collection = self.db[self.collection_name]
        try:
            cursor = collection.find({"$or": or_clauses})
            return await cursor.to_list(length=None)
        except Exception as e:
            logger.error("get_versions_by_refs failed: %s", e)
            return []

    async def upsert_draft_version(
        self,
        *,
        item_id: str,
        commit_sha: str,
        name: str,
        description: str,
        branch: str,
        repository_url: str,
        mcp_tools_cache: list[str],
        oss_uri: str,
        body_size: int,
        verified_by: Optional[str] = None,
    ) -> bool:
        """首次写入版本表（草稿态、ref_count=0）。同 (item_id, sha) 已存在 no-op。"""
        if self.db is None:
            return False
        if not item_id or not commit_sha:
            return False
        collection = self.db[self.collection_name]
        now = now_utc()
        try:
            result = await collection.update_one(
                {"item_id": item_id, "commit_sha": commit_sha},
                {
                    "$setOnInsert": {
                        "item_id": item_id,
                        "commit_sha": commit_sha,
                        "name": name,
                        "description": description,
                        "branch": branch,
                        "repository_url": repository_url,
                        "mcp_tools_cache": mcp_tools_cache or [],
                        "oss_uri": oss_uri,
                        "body_size": body_size,
                        "verified_at": now,
                        "verified_by": verified_by or "",
                        "ref_count": 0,
                        "draft": True,
                        "created_at": now,
                        "updated_at": now,
                    },
                },
                upsert=True,
            )
            return result.upserted_id is not None or result.matched_count > 0
        except Exception as e:
            logger.error(
                "upsert_draft_version(%s, %s) failed: %s", item_id, commit_sha, e
            )
            return False

    async def incr_ref_count(self, item_id: str, commit_sha: str) -> bool:
        """原子 +1 ref_count，同时清除 draft。"""
        if self.db is None or not item_id or not commit_sha:
            return False
        collection = self.db[self.collection_name]
        try:
            result = await collection.update_one(
                {"item_id": item_id, "commit_sha": commit_sha},
                {
                    "$inc": {"ref_count": 1},
                    "$set": {"draft": False, "updated_at": now_utc()},
                },
            )
            return result.matched_count > 0
        except Exception as e:
            logger.error("incr_ref_count(%s, %s) failed: %s", item_id, commit_sha, e)
            return False

    async def decr_ref_count(self, item_id: str, commit_sha: str) -> int:
        """原子 -1，返回更新后 ref_count；不存在或失败返回 -1。归 0 时调用方负责 GC。"""
        if self.db is None or not item_id or not commit_sha:
            return -1
        collection = self.db[self.collection_name]
        try:
            doc = await collection.find_one_and_update(
                {"item_id": item_id, "commit_sha": commit_sha},
                {"$inc": {"ref_count": -1}, "$set": {"updated_at": now_utc()}},
                return_document=ReturnDocument.AFTER,
            )
            if not doc:
                return -1
            return int(doc.get("ref_count", -1))
        except Exception as e:
            logger.error("decr_ref_count(%s, %s) failed: %s", item_id, commit_sha, e)
            return -1

    async def delete_version(self, item_id: str, commit_sha: str) -> bool:
        """删除条目；调用方负责先删 OSS。"""
        if self.db is None or not item_id or not commit_sha:
            return False
        collection = self.db[self.collection_name]
        try:
            result = await collection.delete_one(
                {"item_id": item_id, "commit_sha": commit_sha}
            )
            return result.deleted_count > 0
        except Exception as e:
            logger.error("delete_version(%s, %s) failed: %s", item_id, commit_sha, e)
            return False

    async def list_draft_versions_for_gc(
        self, *, older_than_hours: int = 24
    ) -> list[dict[str, Any]]:
        """ref_count==0 && updated_at 早于指定小时。

        命中两类孤儿：
        - draft=true：用户 add 后未 save 关页（updated_at 即 created_at）
        - draft=false：被引用过但 decr 归 0 后 OSS 删除失败、版本行保留待重试
        """
        if self.db is None:
            return []
        cutoff = now_utc() - timedelta(hours=older_than_hours)
        collection = self.db[self.collection_name]
        try:
            cursor = collection.find(
                {
                    "ref_count": 0,
                    "updated_at": {"$lt": cutoff},
                }
            )
            return await cursor.to_list(length=None)
        except Exception as e:
            logger.error("list_draft_versions_for_gc failed: %s", e)
            return []

_store: ExternalSkillStore | None = None


def get_external_skill_store() -> ExternalSkillStore:
    """模块级 singleton。"""
    global _store
    if _store is None:
        _store = ExternalSkillStore()
    return _store
