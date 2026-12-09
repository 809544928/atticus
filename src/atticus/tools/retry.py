"""Shared retry utilities for external API tools.

Provides exponential backoff retry for transient network failures.
"""

from __future__ import annotations

import asyncio
import functools
import logging
from typing import Callable, TypeVar

import httpx

logger = logging.getLogger(__name__)

# Transient exceptions that warrant retry
TRANSIENT_EXCEPTIONS = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.ReadTimeout,
    httpx.PoolTimeout,
)

T = TypeVar("T")


def with_retry(max_retries: int = 2, base_delay: float = 1.0):
    """Decorator for async functions with exponential backoff retry.

    Args:
        max_retries: Maximum number of retry attempts (default: 2)
        base_delay: Base delay in seconds, doubles each retry (default: 1.0)

    Example:
        @with_retry(max_retries=3)
        async def fetch_data():
            ...
    """

    def decorator(func: Callable[..., T]) -> Callable[..., T]:
        @functools.wraps(func)
        async def wrapper(*args, **kwargs) -> T:
            last_exc = None
            for attempt in range(max_retries + 1):
                try:
                    return await func(*args, **kwargs)
                except TRANSIENT_EXCEPTIONS as e:
                    last_exc = e
                    if attempt < max_retries:
                        wait = base_delay * (2 ** attempt)
                        logger.debug(
                            "%s retry %d/%d after %s, waiting %.1fs",
                            func.__name__,
                            attempt + 1,
                            max_retries,
                            type(e).__name__,
                            wait,
                        )
                        await asyncio.sleep(wait)
            raise last_exc

        return wrapper

    return decorator
