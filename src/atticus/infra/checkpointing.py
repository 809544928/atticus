"""LangGraph checkpointing integration.

This module provides an optional MongoDB-backed checkpointer for session memory.
If the MongoDB checkpointer dependency isn't installed or MongoDB isn't configured,
the app will gracefully fall back to no persistence.

Write failures (e.g. DocumentTooLarge) are caught and logged so that the agent
execution is never interrupted by a checkpoint persistence problem.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Optional, Sequence

from atticus.infra.config import dynamic_settings

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_checkpointer = None


def _make_resilient_saver(**kwargs):
    """Create a MongoDBSaver subclass that swallows write errors at runtime.

    We defer the import and subclassing so that the module stays importable
    even when langgraph-checkpoint-mongodb is not installed.
    """
    from langgraph.checkpoint.mongodb import MongoDBSaver

    class ResilientMongoDBSaver(MongoDBSaver):
        """MongoDBSaver that degrades gracefully on write failures.

        Read paths (get / list) are untouched.  Only put / put_writes and
        their async variants are wrapped so that exceptions like
        ``DocumentTooLarge`` are logged but never propagated.
        """

        def put(self, config, checkpoint, metadata, new_versions):
            try:
                return super().put(config, checkpoint, metadata, new_versions)
            except Exception as exc:
                logger.warning("Checkpoint put failed (degraded): %s", exc)
                return {
                    "configurable": {
                        "thread_id": config["configurable"]["thread_id"],
                        "checkpoint_ns": config["configurable"]["checkpoint_ns"],
                        "checkpoint_id": checkpoint["id"],
                    }
                }

        async def aput(self, config, checkpoint, metadata, new_versions):
            try:
                return await super().aput(config, checkpoint, metadata, new_versions)
            except Exception as exc:
                logger.warning("Checkpoint aput failed (degraded): %s", exc)
                return {
                    "configurable": {
                        "thread_id": config["configurable"]["thread_id"],
                        "checkpoint_ns": config["configurable"]["checkpoint_ns"],
                        "checkpoint_id": checkpoint["id"],
                    }
                }

        def put_writes(
            self,
            config,
            writes: Sequence[tuple[str, Any]],
            task_id: str,
            task_path: str = "",
        ) -> None:
            try:
                return super().put_writes(config, writes, task_id, task_path)
            except Exception as exc:
                logger.warning("Checkpoint put_writes failed (degraded): %s", exc)

        async def aput_writes(
            self,
            config,
            writes: Sequence[tuple[str, Any]],
            task_id: str,
            task_path: str = "",
        ) -> None:
            try:
                return await super().aput_writes(config, writes, task_id, task_path)
            except Exception as exc:
                logger.warning("Checkpoint aput_writes failed (degraded): %s", exc)

    return ResilientMongoDBSaver(**kwargs)


def get_checkpointer():
    """Return a singleton LangGraph Checkpointer (MongoDB-backed), or None."""
    global _checkpointer

    if _checkpointer is not None:
        return _checkpointer

    with _lock:
        if _checkpointer is not None:
            return _checkpointer

        mongodb_url = getattr(dynamic_settings, "mongodb_url", None)
        mongodb_db = getattr(dynamic_settings, "mongodb_database", None)

        if not mongodb_url or not mongodb_db:
            logger.info("Checkpointing disabled (MongoDB not configured)")
            _checkpointer = None
            return None

        try:
            from langgraph.checkpoint.mongodb.utils import DRIVER_METADATA
            from pymongo import MongoClient
            from pymongo.errors import OperationFailure

            # Explicit timeouts so a stalled MongoDB cannot block
            # `aput` / `aput_writes` indefinitely. pymongo defaults to
            # ``socketTimeoutMS=None``, which let LangGraph's checkpoint
            # writes hang a worker thread forever when the socket stalled.
            # On timeout pymongo raises NetworkTimeout / ServerSelectionTimeoutError,
            # which ResilientMongoDBSaver below catches and degrades gracefully.
            client = MongoClient(
                mongodb_url,
                driver=DRIVER_METADATA,
                connectTimeoutMS=10_000,
                socketTimeoutMS=30_000,
                serverSelectionTimeoutMS=10_000,
            )

            ttl_seconds: Optional[int] = getattr(dynamic_settings, "langgraph_checkpoint_ttl_seconds", None)
            if ttl_seconds is not None and ttl_seconds <= 0:
                ttl_seconds = None

            saver_kwargs = dict(
                client=client,
                db_name=str(mongodb_db),
                checkpoint_collection_name="agent_checkpoints",
                writes_collection_name="checkpoint_writes",
                ttl=ttl_seconds,
            )

            try:
                _checkpointer = _make_resilient_saver(**saver_kwargs)
            except OperationFailure as oe:
                if oe.code != 85:
                    raise
                logger.warning(
                    "TTL index conflict detected (code 85), dropping stale TTL indexes and retrying: %s", oe
                )
                db = client[str(mongodb_db)]
                for col_name in ("agent_checkpoints", "checkpoint_writes"):
                    try:
                        db[col_name].drop_index("created_at_1")
                        logger.info("Dropped stale TTL index 'created_at_1' on %s", col_name)
                    except OperationFailure:
                        pass
                _checkpointer = _make_resilient_saver(**saver_kwargs)

            logger.info(
                "LangGraph checkpointing enabled (MongoDB, resilient): db=%s, checkpoints=%s, writes=%s, ttl_seconds=%s",
                str(mongodb_db),
                "agent_checkpoints",
                "checkpoint_writes",
                ttl_seconds,
            )
            return _checkpointer
        except ImportError:
            logger.warning("Checkpointing disabled (missing dependency). Install 'langgraph-checkpoint-mongodb'.",
                           exc_info=True)
            _checkpointer = None
            return None
        except Exception as e:
            logger.warning("Checkpointing disabled (init failed): %s", e, exc_info=True)
            _checkpointer = None
            return None


def close_checkpointer() -> None:
    """Close checkpointer resources if initialized."""
    global _checkpointer
    with _lock:
        if _checkpointer is None:
            return
        try:
            close_fn = getattr(_checkpointer, "close", None)
            if callable(close_fn):
                close_fn()
        except Exception:
            logger.debug("Failed to close checkpointer", exc_info=True)
        finally:
            _checkpointer = None


def append_message_to_thread(
    thread_id: str,
    message_content: str,
    *,
    role: str = "human",
    dedup_tag: str = "",
) -> bool:
    """Append a message to an existing thread's checkpoint.

    Loads the latest checkpoint for *thread_id*, appends a message to
    ``state["messages"]``, and saves the updated checkpoint.  This is
    used to inject version-update notifications into active discuss
    sessions so the LLM sees the new report content on the next turn.

    Args:
        dedup_tag: If provided, the function checks whether any existing
            message already carries the same tag in ``additional_kwargs``
            and skips the append if so (idempotency guard).

    Returns True on success, False on any failure (logged, not raised).
    """
    saver = get_checkpointer()
    if saver is None:
        return False

    config = {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}
    try:
        tup = saver.get_tuple(config)
    except Exception as exc:
        logger.warning("append_message_to_thread get_tuple failed (thread=%s): %s", thread_id, exc)
        return False

    if tup is None:
        logger.debug("append_message_to_thread: no checkpoint for thread_id=%s", thread_id)
        return False

    checkpoint = getattr(tup, "checkpoint", None)
    metadata = getattr(tup, "metadata", None)
    if checkpoint is None:
        return False

    try:
        from langchain_core.messages import HumanMessage, SystemMessage

        channel_values = checkpoint.get("channel_values", {})
        messages = list(channel_values.get("messages", []))

        if dedup_tag:
            for msg in messages:
                kwargs = getattr(msg, "additional_kwargs", None) or {}
                if kwargs.get("dedup_tag") == dedup_tag:
                    logger.debug(
                        "append_message_to_thread: skipped duplicate (tag=%s, thread=%s)",
                        dedup_tag, thread_id,
                    )
                    return True

        msg_cls = SystemMessage if role == "system" else HumanMessage
        extra_kwargs: dict[str, Any] = {}
        if dedup_tag:
            extra_kwargs["dedup_tag"] = dedup_tag
        new_msg = msg_cls(content=message_content, additional_kwargs=extra_kwargs)

        messages.append(new_msg)
        channel_values["messages"] = messages
        checkpoint["channel_values"] = channel_values

        saver.put(config, checkpoint, metadata or {}, {})
        logger.info("append_message_to_thread: appended %s message to thread=%s (tag=%s)", role, thread_id, dedup_tag or "-")
        return True
    except Exception as exc:
        logger.warning("append_message_to_thread failed (thread=%s): %s", thread_id, exc)
        return False


def copy_checkpoint_to_thread(source_thread_id: str, target_thread_id: str) -> bool:
    """Copy the latest checkpoint from one thread to another (e.g. for 和我讨论 inherit).

    Uses Checkpointer API: get_tuple(thread_id=source) then put(thread_id=target, ...).
    Data is persisted to MongoDB by the saver.

    Returns:
        True if copy was performed, False if checkpointer is disabled, source has no checkpoint,
        or copy failed (errors are logged, not raised).
    """
    saver = get_checkpointer()
    if saver is None:
        return False
    config_source = {"configurable": {"thread_id": source_thread_id, "checkpoint_ns": ""}}
    try:
        tuple_src = saver.get_tuple(config_source)
    except Exception as exc:
        logger.warning("copy_checkpoint_to_thread get_tuple failed (source=%s): %s", source_thread_id, exc)
        return False
    if tuple_src is None:
        logger.debug("copy_checkpoint_to_thread: no checkpoint for source thread_id=%s", source_thread_id)
        return False
    checkpoint = getattr(tuple_src, "checkpoint", None)
    metadata = getattr(tuple_src, "metadata", None)
    if checkpoint is None:
        return False
    config_target = {"configurable": {"thread_id": target_thread_id, "checkpoint_ns": ""}}
    try:
        saver.put(config_target, checkpoint, metadata or {}, {})
        logger.info("copy_checkpoint_to_thread: copied source=%s -> target=%s", source_thread_id, target_thread_id)
        return True
    except Exception as exc:
        logger.warning("copy_checkpoint_to_thread put failed (target=%s): %s", target_thread_id, exc)
        return False
