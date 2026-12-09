"""Shared utility for running async coroutines on the main uvicorn event loop.

YJob handlers execute on a thread pool. Previously each handler created a fresh
event loop, which caused ``RuntimeError: Future attached to a different loop``
when async clients (Redis, httpx, …) held references to the main loop.

The fix is to submit coroutines to the main loop via
``asyncio.run_coroutine_threadsafe`` and block the worker thread until the
result is ready.
"""

import asyncio
import logging
from typing import Optional

logger = logging.getLogger(__name__)

_main_loop: Optional[asyncio.AbstractEventLoop] = None


def set_main_loop(loop: asyncio.AbstractEventLoop) -> None:
    """Store a reference to the main (uvicorn) event loop at application startup."""
    global _main_loop
    _main_loop = loop
    logger.debug("event_loop: main loop registered: %s", loop)


def get_main_loop() -> Optional[asyncio.AbstractEventLoop]:
    return _main_loop


def run_on_main_loop(coro):
    """Submit *coro* to the main event loop and block until it completes.

    Must be called from a non-async thread (e.g. a YJob worker thread).
    Returns the coroutine result or re-raises any exception.
    """
    loop = _main_loop
    if loop is None or loop.is_closed():
        raise RuntimeError(
            "Main event loop not available. "
            "Ensure set_main_loop() is called during application startup."
        )
    future = asyncio.run_coroutine_threadsafe(coro, loop)
    return future.result()
