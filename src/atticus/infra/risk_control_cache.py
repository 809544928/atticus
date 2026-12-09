"""Redis-backed cache for risk control restrictions.

All active restrictions are stored in a single Redis key as JSON.
This serves as the single source of truth for runtime enforcement
(inspection disabled checks, etc.).

MongoDB ``quality_risk_actions`` stores the full audit log, and
a periodic yjob sync rebuilds the Redis key as a fallback.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Optional

from atticus.infra.redis_client import get_redis_client
from atticus.infra.timezone import now_utc, utc_to_shanghai

logger = logging.getLogger(__name__)

RESTRICTIONS_KEY = "atticus:risk_control:restrictions"

_EMPTY: dict[str, dict[str, Any]] = {
    "disable_inspection": {},
    "disable_agent": {},
    "freeze_user": {},
}


def _parse_dt(s: str) -> datetime:
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


async def _write(client: Any, data: dict[str, dict[str, Any]]) -> None:
    try:
        await client.set(RESTRICTIONS_KEY, json.dumps(data, ensure_ascii=False))
    except Exception:
        logger.warning("risk_control_cache: failed to write restrictions", exc_info=True)


# ──────────────────── Public API ────────────────────


async def get_restrictions(*, include_expired: bool = False) -> dict[str, dict[str, Any]]:
    """Read current restrictions from Redis, filtering out expired items by default."""
    client = get_redis_client()
    if client is None:
        return {k: dict(v) for k, v in _EMPTY.items()}

    try:
        raw = await client.get(RESTRICTIONS_KEY)
        if not raw:
            return {k: dict(v) for k, v in _EMPTY.items()}
        data: dict[str, dict[str, Any]] = json.loads(raw)
    except Exception:
        logger.warning("risk_control_cache: failed to read restrictions", exc_info=True)
        return {k: dict(v) for k, v in _EMPTY.items()}

    if include_expired:
        return data

    now = now_utc()
    cleaned: dict[str, dict[str, Any]] = {}
    dirty = False
    for action_type in _EMPTY:
        bucket = data.get(action_type, {})
        active: dict[str, Any] = {}
        for tid, info in bucket.items():
            exp = info.get("expires_at")
            if exp and _parse_dt(exp) <= now:
                dirty = True
                continue
            active[tid] = info
        cleaned[action_type] = active

    if dirty:
        await _write(client, cleaned)

    return cleaned


async def is_restricted(action_type: str, target_id: str) -> bool:
    """Check whether a specific target is currently restricted.
    
    Returns True only if:
    1. The target_id exists in the restrictions
    2. The current time is >= start_time (if set)
    3. The current time is < expires_at (if set) OR expires_at is None (permanent)
    """
    restrictions = await get_restrictions()
    bucket = restrictions.get(action_type, {})
    info = bucket.get(target_id)
    if not info:
        return False
    
    # Check start_time: restriction should only be active after start_time
    start_str = info.get("start_time")
    if start_str:
        try:
            start_dt = _parse_dt(start_str)
            if now_utc() < start_dt:
                # Not yet started
                return False
        except Exception:
            logger.warning(
                "risk_control_cache: failed to parse start_time for %s/%s: %s",
                action_type, target_id, start_str, exc_info=True
            )
    
    # The expiration check is already handled by get_restrictions()
    return True


async def add_restrictions(
    action_type: str,
    targets: list[dict[str, Any]],
    expires_at: Optional[datetime] = None,
    start_time: Optional[datetime] = None,
) -> None:
    """Add or overwrite restrictions for the given targets.

    Each item in *targets* must have ``target_id`` and ``target_name``.
    ``expires_at`` and ``start_time`` must be timezone-aware; stored in UTC for consistency.
    """
    client = get_redis_client()
    if client is None:
        return

    data = await get_restrictions(include_expired=False)
    bucket = data.setdefault(action_type, {})
    for t in targets:
        # Normalize to UTC for consistent storage and comparison
        exp_utc = None
        if expires_at:
            if expires_at.tzinfo is None:
                logger.warning(
                    "risk_control_cache: received naive datetime for expires_at, "
                    "assuming UTC. Please pass timezone-aware datetimes."
                )
                exp_utc = expires_at.replace(tzinfo=timezone.utc)
            else:
                exp_utc = expires_at.astimezone(timezone.utc)

        start_utc = None
        if start_time:
            if start_time.tzinfo is None:
                logger.warning(
                    "risk_control_cache: received naive datetime for start_time, "
                    "assuming UTC. Please pass timezone-aware datetimes."
                )
                start_utc = start_time.replace(tzinfo=timezone.utc)
            else:
                start_utc = start_time.astimezone(timezone.utc)

        bucket[t["target_id"]] = {
            "target_name": t.get("target_name", t["target_id"]),
            "start_time": start_utc.isoformat() if start_utc else None,
            "expires_at": exp_utc.isoformat() if exp_utc else None,
        }

    await _write(client, data)


async def remove_restriction(action_type: str, target_id: str) -> None:
    """Remove a single target from the restrictions."""
    client = get_redis_client()
    if client is None:
        return

    data = await get_restrictions(include_expired=True)
    bucket = data.get(action_type, {})
    if target_id in bucket:
        del bucket[target_id]
        await _write(client, data)


async def sync_from_mongo() -> int:
    """Rebuild the Redis key from MongoDB ``quality_risk_actions``.

    Processes all action logs ordered by ``created_at`` and replays
    create / revoke operations to reconstruct the current state.
    Returns the number of active restrictions written.
    """
    client = get_redis_client()
    if client is None:
        return 0

    try:
        from atticus.infra.database import get_mongo_database
        db = get_mongo_database()
        if db is None:
            return 0

        collection = db["quality_risk_actions"]
        cursor = collection.find({}).sort("created_at", 1)
        docs = await cursor.to_list(length=10000)
    except Exception:
        logger.warning("risk_control_cache: failed to read mongo for sync", exc_info=True)
        return 0

    now = now_utc()
    state: dict[str, dict[str, Any]] = {k: {} for k in _EMPTY}

    for doc in docs:
        op = doc.get("op", "create")
        action_type = doc.get("action_type", "")
        if action_type not in state:
            continue

        targets: list[dict[str, str]] = doc.get("targets") or []
        # Backward compat: old docs have target_id/target_name instead of targets[]
        if not targets:
            tid = doc.get("target_id", "")
            tname = doc.get("target_name", tid)
            if tid:
                targets = [{"target_id": tid, "target_name": tname}]

        if op == "create":
            exp = doc.get("expires_at")
            exp_utc = None
            if exp:
                if isinstance(exp, datetime):
                    exp_dt = exp
                else:
                    exp_dt = _parse_dt(str(exp))

                # Normalize to UTC regardless of input timezone
                if exp_dt.tzinfo is None:
                    logger.warning(
                        "risk_control_cache: MongoDB expires_at has no timezone info, "
                        "assuming UTC: action_id=%s", doc.get("action_id", "unknown")
                    )
                    exp_dt = exp_dt.replace(tzinfo=timezone.utc)
                else:
                    exp_dt = exp_dt.astimezone(timezone.utc)

                if exp_dt <= now:
                    for t in targets:
                        state[action_type].pop(t.get("target_id", ""), None)
                    continue
                exp_utc = exp_dt

            start = doc.get("start_time")
            start_utc = None
            if start:
                if isinstance(start, datetime):
                    start_dt = start
                else:
                    start_dt = _parse_dt(str(start))

                # Normalize to UTC regardless of input timezone
                if start_dt.tzinfo is None:
                    logger.warning(
                        "risk_control_cache: MongoDB start_time has no timezone info, "
                        "assuming UTC: action_id=%s", doc.get("action_id", "unknown")
                    )
                    start_dt = start_dt.replace(tzinfo=timezone.utc)
                else:
                    start_dt = start_dt.astimezone(timezone.utc)
                start_utc = start_dt

            for t in targets:
                tid = t.get("target_id", "")
                if not tid:
                    continue
                state[action_type][tid] = {
                    "target_name": t.get("target_name", tid),
                    "start_time": start_utc.isoformat() if start_utc else None,
                    "expires_at": exp_utc.isoformat() if exp_utc else None,
                }
        elif op == "revoke":
            for t in targets:
                state[action_type].pop(t.get("target_id", ""), None)

    await _write(client, state)

    total = sum(len(v) for v in state.values())
    logger.info("risk_control_cache: sync complete, %d active restrictions", total)
    return total
