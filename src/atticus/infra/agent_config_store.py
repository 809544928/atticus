"""Agent config storage (MongoDB collection agent_config).

Unified store for system + custom agents. Use AGENT_NAME_DEFAULT for the
built-in coordinator agent name.
"""

import logging
import re
from typing import Any, Optional

from bson import ObjectId
from bson.errors import InvalidId

from atticus.infra.database import get_mongo_database
from atticus.infra.timezone import now_utc
from atticus.models.mongo_base_model import AgentConfigModel

logger = logging.getLogger(__name__)

# Default system agent name used for coordinator when no biz
AGENT_NAME_DEFAULT = "default"


class AgentConfigStore:
    """Store and retrieve agent configurations (unified system + custom)."""

    _active_filter: dict[str, Any] = {"is_deleted": {"$ne": True}}

    @staticmethod
    def _apply_search_filter(filt: dict[str, Any], search: Optional[str]) -> dict[str, Any]:
        """AND substring match across displayed/searchable agent metadata."""
        trimmed = (search or "").strip()
        if not trimmed:
            return filt
        pattern = re.escape(trimmed)
        regex = {"$regex": pattern, "$options": "i"}
        search_clause: dict[str, Any] = {
            "$or": [
                {"agent_name": regex},
                {"description": regex},
                {"operators": regex},
                {"created_by": regex},
                {"updated_by": regex},
                {"tags": regex},
                {"business_line": regex},
            ],
        }
        return {"$and": [filt, search_clause]}

    def __init__(self) -> None:
        self.db = get_mongo_database()
        self.collection_name = "agent_config"

    async def ensure_indexes(self) -> None:
        """Create unique index on agent_name. Default agent is created manually via UI."""
        if self.db is None:
            return
        collection = self.db[self.collection_name]
        try:
            await collection.create_index(
                "agent_name",
                unique=True,
                name="agent_name_unique",
            )
            logger.debug("AgentConfigStore indexes ensured")
        except Exception as e:
            logger.warning(f"Failed to create indexes for agent_config: {e}")

    async def create_config(self, config: dict[str, Any]) -> str:
        """Create a new agent config. Reuses doc if same agent_name was soft-deleted."""
        if self.db is None:
            logger.warning("MongoDB not configured, agent config not saved")
            return ""
        collection = self.db[self.collection_name]
        agent_name = (config.get("agent_name") or "").strip()
        if not agent_name:
            logger.error("agent_name is required")
            return ""
        existing = await collection.find_one({"agent_name": agent_name})
        if existing:
            if not existing.get("is_deleted"):
                logger.warning(f"Agent config already exists: {agent_name}")
                return ""
            now = now_utc()
            updates = {k: v for k, v in config.items() if k != "_id"}
            updates["created_at"] = now
            updates["updated_at"] = now
            updates["is_deleted"] = False
            if config.get("created_by") is not None:
                updates["created_by"] = config["created_by"]
                updates["updated_by"] = config["created_by"]
            try:
                await collection.update_one({"_id": existing["_id"]}, {"$set": updates})
                doc_id = str(existing["_id"])
                logger.info(f"Agent config re-added: {agent_name} (id={doc_id})")
                return doc_id
            except Exception as e:
                logger.error(f"Failed to re-add agent config: {e}")
                return ""
        now = now_utc()
        config = dict(config)
        config["created_at"] = now
        config["updated_at"] = now
        config.setdefault("is_deleted", False)
        if config.get("created_by"):
            config.setdefault("updated_by", config["created_by"])
        try:
            result = await collection.insert_one(config)
            doc_id = str(result.inserted_id)
            logger.info(f"Agent config created: {agent_name} (id={doc_id})")
            return doc_id
        except Exception as e:
            logger.error(f"Failed to create agent config: {e}")
            return ""

    async def get_config(self, agent_name: str) -> Optional[dict]:
        """Get agent config by agent_name (excludes soft-deleted)."""
        if self.db is None:
            return None
        collection = self.db[self.collection_name]
        try:
            doc = await collection.find_one({"agent_name": agent_name, **self._active_filter})
            if doc is None:
                return None
            return AgentConfigModel.model_validate(doc).model_dump()
        except Exception as e:
            logger.error(f"Failed to get agent config: {e}")
            return None

    async def get_config_by_id(self, config_id: str) -> Optional[dict]:
        """Get agent config by MongoDB _id."""
        if self.db is None:
            return None
        try:
            oid = ObjectId(config_id)
        except (InvalidId, Exception):
            return None
        collection = self.db[self.collection_name]
        try:
            doc = await collection.find_one({"_id": oid, **self._active_filter})
            if doc is None:
                return None
            return AgentConfigModel.model_validate(doc).model_dump()
        except Exception as e:
            logger.error(f"Failed to get agent config by id: {e}")
            return None

    async def list_agent_names(self) -> list[str]:
        """Return all active agent names (lightweight: name-only projection).

        Used by hot paths that only need the set of agents (e.g. concurrency
        snapshot / reconcile) and must avoid a full ``SCAN`` over Redis keyspace.
        """
        if self.db is None:
            return []
        collection = self.db[self.collection_name]
        try:
            cursor = collection.find(
                self._active_filter,
                projection={"agent_name": 1, "_id": 0},
            ).sort("agent_name", 1)
            docs = await cursor.to_list(length=None)
            return [d["agent_name"] for d in docs if d.get("agent_name")]
        except Exception as e:
            logger.error(f"Failed to list agent names: {e}")
            return []

    async def line_tag_maps(
        self,
    ) -> tuple[dict[str, Optional[str]], dict[str, list[str]]]:
        """单次扫活跃 agent 返回 ``({agent_name: business_line}, {agent_name: tags})``。

        供统计层按业务线归属 / 标签筛选使用；与
        ``AlertGroupTagStore.group_line_tag_maps`` 形态对称。失败返回 ``({}, {})``。
        """
        if self.db is None:
            return {}, {}
        collection = self.db[self.collection_name]
        try:
            cursor = collection.find(
                self._active_filter,
                projection={"agent_name": 1, "business_line": 1, "tags": 1, "_id": 0},
            )
            docs = await cursor.to_list(length=None)
        except Exception as e:
            logger.warning("failed to build agent line/tag maps: %s", e)
            return {}, {}
        line_map: dict[str, Optional[str]] = {}
        tag_map: dict[str, list[str]] = {}
        for d in docs:
            name = d.get("agent_name")
            if not name:
                continue
            line_map[name] = d.get("business_line")
            tag_map[name] = list(d.get("tags") or [])
        return line_map, tag_map

    async def list_configs(
        self,
        skip: int = 0,
        limit: int = 100,
        agent_type: Optional[str] = None,
        search: Optional[str] = None,
    ) -> list[dict]:
        """List agent configs (excludes soft-deleted), optionally by agent_type."""
        if self.db is None:
            return []
        collection = self.db[self.collection_name]
        filt = dict(self._active_filter)
        if agent_type:
            filt["agent_type"] = agent_type
        filt = self._apply_search_filter(filt, search)
        try:
            cursor = collection.find(filt).sort("agent_name", 1).skip(skip).limit(limit)
            docs = await cursor.to_list(length=limit)
            return [AgentConfigModel.model_validate(d).model_dump() for d in docs]
        except Exception as e:
            logger.error(f"Failed to list agent configs: {e}")
            return []

    async def count_configs(
        self, agent_type: Optional[str] = None, search: Optional[str] = None
    ) -> int:
        """Count active agent configs."""
        if self.db is None:
            return 0
        collection = self.db[self.collection_name]
        filt = dict(self._active_filter)
        if agent_type:
            filt["agent_type"] = agent_type
        filt = self._apply_search_filter(filt, search)
        try:
            return await collection.count_documents(filt)
        except Exception as e:
            logger.error(f"Failed to count agent configs: {e}")
            return 0

    async def update_config_by_id(self, config_id: str, updates: dict[str, Any]) -> bool:
        """Update agent config by _id. Cannot change agent_name."""
        if self.db is None:
            return False
        try:
            oid = ObjectId(config_id)
        except (InvalidId, Exception):
            return False
        collection = self.db[self.collection_name]
        updates = dict(updates)
        updates["updated_at"] = now_utc()
        updates.pop("agent_name", None)
        updates.pop("_id", None)
        updates.pop("created_at", None)
        updates.pop("created_by", None)
        try:
            result = await collection.update_one(
                {"_id": oid, **self._active_filter},
                {"$set": updates},
            )
            return result.matched_count > 0
        except Exception as e:
            logger.error(f"Failed to update agent config: {e}")
            return False

    async def update_mcp_verification_fields(
        self,
        config_id: str,
        mcp_name: str,
        fields: dict[str, Any],
    ) -> bool:
        """原子地更新 ``mcp_servers[]`` 中 ``name == mcp_name`` 那条记录的字段。

        使用 arrayFilters 精确定位，避免整数组覆盖引起的并发写冲突。
        不更新 ``updated_at``（避免被判定为用户编辑动作）。
        """
        if self.db is None:
            return False
        if not mcp_name or not fields:
            return False
        try:
            oid = ObjectId(config_id)
        except (InvalidId, TypeError):
            return False
        collection = self.db[self.collection_name]
        set_clause = {f"mcp_servers.$[elem].{k}": v for k, v in fields.items()}
        try:
            result = await collection.update_one(
                {"_id": oid, **self._active_filter},
                {"$set": set_clause},
                array_filters=[{"elem.name": mcp_name}],
            )
            return result.matched_count > 0
        except Exception as e:
            logger.error(
                "Failed to update mcp verification fields (config_id=%s mcp=%s): %s",
                config_id,
                mcp_name,
                e,
            )
            return False

    async def update_external_skill_verification_fields(
        self,
        config_id: str,
        item_id: str,
        commit_sha: str,
        fields: dict[str, Any],
    ) -> bool:
        """原子更新 ``external_skills[]`` 中 (item_id, commit_sha) 那条记录的字段。

        校验字段（verification_status / verification_reason / mcp_resolved / ...）
        由后台 LLM 流程写入，不应跟用户表单编辑动作（``updated_at``）混在一起。
        """
        if self.db is None:
            return False
        if not item_id or not commit_sha or not fields:
            return False
        try:
            oid = ObjectId(config_id)
        except (InvalidId, TypeError):
            return False
        collection = self.db[self.collection_name]
        set_clause = {f"external_skills.$[elem].{k}": v for k, v in fields.items()}
        try:
            result = await collection.update_one(
                {"_id": oid, **self._active_filter},
                {"$set": set_clause},
                array_filters=[
                    {"elem.item_id": item_id, "elem.commit_sha": commit_sha},
                ],
            )
            return result.matched_count > 0
        except Exception as e:
            logger.error(
                "Failed to update external_skill verification (config=%s item=%s sha=%s): %s",
                config_id,
                item_id,
                commit_sha,
                e,
            )
            return False

    async def list_configs_with_pending_external_skill(self) -> list[dict]:
        """扫描有 ``external_skills[].verification_status == 'verifying'`` 的 agent_config。

        用于 Pod 启动重投：把上轮 LLM 任务没跑完的 skill 重新调度一次。
        中间态 ``verifying`` 会被捡回；``verified`` / ``rejected`` 是终态，不会被捡回
        （reverify 路径若需要重跑，调用方先把 status 改回 verifying）。
        """
        if self.db is None:
            return []
        collection = self.db[self.collection_name]
        filt: dict[str, Any] = {
            **self._active_filter,
            "external_skills.verification_status": "verifying",
        }
        try:
            cursor = collection.find(filt)
            docs = await cursor.to_list(length=None)
            return [AgentConfigModel.model_validate(d).model_dump(by_alias=True) for d in docs]
        except Exception as e:
            logger.error(f"Failed to scan pending external_skill configs: {e}")
            return []

    async def list_configs_with_pending_mcp(self) -> list[dict]:
        """扫描所有活跃 agent_config，返回包含需要（再）校验的 MCP 的文档。

        匹配三类 MCP：
        - ``verification_status`` 为 ``pending`` / ``verifying``（正常调度路径上的中间态）。
        - ``verification_status`` 为 ``null`` 或字段缺失（功能上线前的历史 MCP 数据）。
          —— 走同一套抢锁 + llm_task_pool 最低优先级排队，不会挤占用户流量。

        终态（``verified_no_duplicate`` / ``disabled_by_dedup`` / ``verify_failed``）
        不会被扫描到：前两者已完成，后者需用户手动重试。

        用于 Pod 启动扫描重投；不分页（数量在业务上可控）。
        """
        if self.db is None:
            return []
        collection = self.db[self.collection_name]
        filt: dict[str, Any] = {
            **self._active_filter,
            "mcp_servers": {
                "$elemMatch": {
                    "$or": [
                        {"verification_status": {"$in": ["pending", "verifying"]}},
                        {"verification_status": None},
                        {"verification_status": {"$exists": False}},
                    ],
                },
            },
        }
        try:
            cursor = collection.find(filt)
            docs = await cursor.to_list(length=None)
            return [AgentConfigModel.model_validate(d).model_dump(by_alias=True) for d in docs]
        except Exception as e:
            logger.error(f"Failed to scan pending mcp configs: {e}")
            return []

    async def delete_config_by_id(self, config_id: str, operator: Optional[str] = None) -> bool:
        """Soft-delete agent config by _id."""
        if self.db is None:
            return False
        try:
            oid = ObjectId(config_id)
        except (InvalidId, Exception):
            return False
        collection = self.db[self.collection_name]
        update_fields: dict[str, Any] = {
            "is_deleted": True,
            "updated_at": now_utc(),
        }
        if operator:
            update_fields["updated_by"] = operator
        try:
            result = await collection.update_one(
                {"_id": oid, **self._active_filter},
                {"$set": update_fields},
            )
            return result.matched_count > 0
        except Exception as e:
            logger.error(f"Failed to delete agent config: {e}")
            return False
