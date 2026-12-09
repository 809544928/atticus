"""MongoDB store for shared conversation sessions."""

import logging
import secrets
import string
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from atticus.infra.database import get_mongo_database
from atticus.infra.timezone import now_utc

logger = logging.getLogger(__name__)

COLLECTION_NAME = "shared_sessions"
SHARE_ID_LENGTH = 12
SHARE_TTL_DAYS = 30


def _generate_share_id(length: int = SHARE_ID_LENGTH) -> str:
    alphabet = string.ascii_lowercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


class ShareStore:
    """CRUD operations on the shared_sessions collection."""

    def __init__(self) -> None:
        self.db = get_mongo_database()

    async def ensure_indexes(self) -> None:
        if self.db is None:
            return
        collection = self.db[COLLECTION_NAME]
        try:
            await collection.create_index("share_id", unique=True)
            await collection.create_index("expires_at", expireAfterSeconds=0)
            logger.debug("ShareStore indexes ensured")
        except Exception as e:
            logger.warning("Failed to create share indexes: %s", e)

    async def create_share(
        self,
        share_type: str,
        messages: list[dict[str, Any]],
        session_id: str,
        agent_name: str,
        created_by: str,
        created_by_name: str,
        title: str,
        ticket_id: Optional[str] = None,
    ) -> Optional[str]:
        """Insert a share document and return the share_id."""
        if self.db is None:
            logger.warning("MongoDB not configured, share not created")
            return None

        collection = self.db[COLLECTION_NAME]
        now = now_utc()
        share_id = _generate_share_id()

        doc = {
            "share_id": share_id,
            "share_type": share_type,
            "messages": messages,
            "session_id": session_id,
            "ticket_id": ticket_id,
            "agent_name": agent_name or "",
            "created_by": created_by,
            "created_by_name": created_by_name,
            "title": title,
            "created_at": now,
            "expires_at": now + timedelta(days=SHARE_TTL_DAYS),
            "allow_continue": True,
        }

        try:
            await collection.insert_one(doc)
            logger.info("Share created: share_id=%s, type=%s, by=%s", share_id, share_type, created_by)
            return share_id
        except Exception as e:
            logger.error("Failed to create share: %s", e)
            return None

    async def get_share(self, share_id: str) -> Optional[dict[str, Any]]:
        """Fetch a share document by share_id. Returns None if not found or expired."""
        if self.db is None:
            return None

        collection = self.db[COLLECTION_NAME]
        try:
            doc = await collection.find_one({"share_id": share_id})
            if doc is None:
                return None
            expires_at = doc.get("expires_at")
            if isinstance(expires_at, datetime):
                if expires_at.tzinfo is None:
                    expires_at = expires_at.replace(tzinfo=timezone.utc)
                if expires_at < now_utc():
                    return None
            return doc
        except Exception as e:
            logger.error("Failed to get share %s: %s", share_id, e)
            return None
