"""MongoDB store for quality risk control actions.

Actions collection stores disable/freeze operations with time limits.
Reports are stored in the shared ``reports`` collection via ReportStore
(report_type = "quality_risk") to reuse the discuss/update infrastructure.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Optional

from atticus.infra.database import get_mongo_database
from atticus.infra.timezone import now_utc

logger = logging.getLogger(__name__)

ACTIONS_COLLECTION = "quality_risk_actions"


class QualityRiskStore:
    def __init__(self, db=None):
        self.db = db if db is not None else get_mongo_database()

    async def ensure_indexes(self) -> None:
        if self.db is None:
            return
        try:
            actions = self.db[ACTIONS_COLLECTION]
            await actions.create_index("action_id", unique=True)
            await actions.create_index([("action_type", 1), ("op", 1)])
            await actions.create_index([("created_at", -1)])
            logger.debug("QualityRiskStore indexes ensured")
        except Exception as e:
            logger.warning("Failed to create quality_risk indexes: %s", e)

    # ──────────────────── Actions ────────────────────

    async def create_action(self, action: dict[str, Any]) -> str:
        if self.db is None:
            return ""
        collection = self.db[ACTIONS_COLLECTION]
        try:
            action.setdefault("created_at", now_utc())
            action.setdefault("status", "active")
            result = await collection.insert_one(action)
            return str(result.inserted_id)
        except Exception as e:
            logger.error("Failed to create risk action: %s", e)
            return ""

    async def get_action(self, action_id: str) -> Optional[dict[str, Any]]:
        if self.db is None:
            return None
        collection = self.db[ACTIONS_COLLECTION]
        try:
            return await collection.find_one({"action_id": action_id})
        except Exception as e:
            logger.error("Failed to get risk action: %s", e)
            return None

    async def list_actions(
        self,
        skip: int = 0,
        limit: int = 50,
        status: Optional[str] = None,
        action_type: Optional[str] = None,
    ) -> tuple[list[dict[str, Any]], int]:
        if self.db is None:
            return [], 0
        collection = self.db[ACTIONS_COLLECTION]
        filt: dict[str, Any] = {}
        if status:
            filt["op"] = status
        if action_type:
            filt["action_type"] = action_type
        try:
            total = await collection.count_documents(filt)
            cursor = collection.find(filt).sort("created_at", -1).skip(skip).limit(limit)
            docs = await cursor.to_list(length=limit)
            return docs, total
        except Exception as e:
            logger.error("Failed to list risk actions: %s", e)
            return [], 0

    async def get_active_actions(
        self,
        action_type: Optional[str] = None,
        target_id: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Return currently active (non-expired, non-revoked) actions."""
        if self.db is None:
            return []
        collection = self.db[ACTIONS_COLLECTION]
        filt: dict[str, Any] = {"status": "active"}
        if action_type:
            filt["action_type"] = action_type
        if target_id:
            filt["target_id"] = target_id
        try:
            now = now_utc()
            expired_ids = []
            cursor = collection.find(filt).sort("created_at", -1)
            docs = await cursor.to_list(length=200)

            result = []
            for doc in docs:
                expires_at = doc.get("expires_at")
                if expires_at and expires_at <= now:
                    expired_ids.append(doc["action_id"])
                    continue
                result.append(doc)

            if expired_ids:
                await collection.update_many(
                    {"action_id": {"$in": expired_ids}},
                    {"$set": {"status": "expired"}},
                )

            return result
        except Exception as e:
            logger.error("Failed to get active risk actions: %s", e)
            return []

    async def revoke_action(
        self,
        action_id: str,
        revoked_by: str,
        reason: str = "",
    ) -> bool:
        if self.db is None:
            return False
        collection = self.db[ACTIONS_COLLECTION]
        try:
            result = await collection.update_one(
                {"action_id": action_id, "status": "active"},
                {"$set": {
                    "status": "revoked",
                    "revoked_at": now_utc(),
                    "revoked_by": revoked_by,
                    "revoke_reason": reason,
                }},
            )
            return result.modified_count > 0
        except Exception as e:
            logger.error("Failed to revoke risk action: %s", e)
            return False

    async def is_target_restricted(
        self,
        action_type: str,
        target_id: str,
    ) -> Optional[dict[str, Any]]:
        """Check if a target (user/agent/task) has an active restriction."""
        actions = await self.get_active_actions(action_type=action_type, target_id=target_id)
        return actions[0] if actions else None
