"""CompositeBackend factory for offloading large tool results to local disk.

Routes ``/large_tool_results/`` writes to a per-session subdirectory on the
local filesystem so they never enter LangGraph state (and therefore never
bloat MongoDB checkpoints).  All other paths fall through to the default
``StateBackend``.
"""

from __future__ import annotations

import logging
import os
import shutil

from deepagents.backends import StateBackend
from deepagents.backends.composite import CompositeBackend
from deepagents.backends.filesystem import FilesystemBackend

logger = logging.getLogger(__name__)


_DEFAULT_ARTIFACTS_DIR = "/tmp/atticus_artifacts"


def _get_artifacts_dir() -> str:
    from atticus.infra.config import dynamic_settings

    return getattr(dynamic_settings, "artifacts_dir", None) or _DEFAULT_ARTIFACTS_DIR


def create_agent_backend(runtime):
    """CompositeBackend factory: ``/large_tool_results/`` → disk, rest → state.

    Called by ``create_deep_agent(backend=create_agent_backend)``.
    The *runtime* argument is provided by the DeepAgents framework and carries
    ``runtime.config.configurable.thread_id`` which we use as session isolation
    key.
    """
    base_dir = _get_artifacts_dir()

    session_id = "default"
    config = runtime.config if hasattr(runtime, "config") else {}
    configurable = config.get("configurable", {})
    session_id = configurable.get("thread_id", session_id)

    session_dir = os.path.join(base_dir, session_id)
    os.makedirs(session_dir, exist_ok=True)

    return CompositeBackend(
        default=StateBackend(runtime),
        routes={
            "/large_tool_results/": FilesystemBackend(
                root_dir=session_dir,
                virtual_mode=True,
            ),
        },
    )


def cleanup_session_artifacts(session_id: str) -> None:
    """Delete the artifacts subdirectory for a completed session.

    Safe to call even if the directory doesn't exist or was already cleaned.
    Runs synchronously — fast for small directory trees on local/emptyDir.
    """
    if not session_id:
        logger.warning("cleanup_session_artifacts: empty session_id, skip")
        return

    base_dir = os.path.realpath(_get_artifacts_dir())
    session_dir = os.path.realpath(os.path.join(base_dir, session_id))

    if not session_dir.startswith(base_dir + os.sep):
        logger.warning(
            "cleanup_session_artifacts: path traversal blocked "
            "(session_id=%r resolved to %s, outside %s)",
            session_id,
            session_dir,
            base_dir,
        )
        return

    shutil.rmtree(session_dir, ignore_errors=True)
    logger.info("Cleaned up session artifacts: %s", session_dir)
