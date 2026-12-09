"""Redis client singleton.

Provides an async Redis client for transient data (e.g. chat stream buffer).
"""

import logging
from typing import TYPE_CHECKING, Optional, Union

import redis.asyncio as aioredis

from atticus.infra.config import dynamic_settings

if TYPE_CHECKING:
    from redis.asyncio.cluster import RedisCluster

logger = logging.getLogger(__name__)

# 单机与集群客户端接口兼容（get/set/rpush/expire/lrange/pipeline）
_redis_client: Optional[Union[aioredis.Redis, "RedisCluster"]] = None


def get_redis_client() -> Optional[Union[aioredis.Redis, "RedisCluster"]]:
    """Get or create the global async Redis client (singleton).

    Returns None if redis_url is not configured.
    当 redis_cluster=True 时使用 Redis Cluster 客户端，避免 MovedError。
    """
    global _redis_client

    if _redis_client is not None:
        return _redis_client

    redis_url = dynamic_settings.redis_url
    if not redis_url:
        logger.warning("Redis URL not configured — chat stream buffer disabled")
        return None

    use_cluster = getattr(dynamic_settings, "redis_cluster", False)

    try:
        if use_cluster:
            from redis.asyncio.cluster import RedisCluster

            _redis_client = RedisCluster.from_url(
                redis_url,
                decode_responses=True,
                socket_connect_timeout=5,
            )
            logger.info("Redis Cluster client created: %s", redis_url)
        else:
            _redis_client = aioredis.from_url(
                redis_url,
                decode_responses=True,
                socket_connect_timeout=5,
            )
            logger.info("Redis client created: %s", redis_url)
        return _redis_client
    except Exception as e:
        logger.error("Failed to create Redis client: %s", e)
        return None
