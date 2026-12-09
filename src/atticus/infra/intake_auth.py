"""告警源接入鉴权 + 限流：``X-Atticus-Token`` 入站 M2M 校验。

接入方请求头携带预分配 token，对照 Config Center ``ticket_intake_tokens`` JSON 解析：

``{token: {"source": "...", "rate_limit_per_min": N?}}``

- ``source`` 必填，用于标识工单来源；缺失/无效则 401。
- ``rate_limit_per_min`` 可选；>0 按 per-token 固定窗口（1 分钟）限流，超额 429；
  缺省/<=0 不限流。Redis 不可用时降级放行。
"""

import json
import logging
import time
from typing import Any, Optional

from fastapi import Header, HTTPException

from atticus.infra.config import get_config_value
from atticus.infra.redis_client import get_redis_client

logger = logging.getLogger(__name__)

INTAKE_TOKEN_HEADER = "X-Atticus-Token"
_RATE_LIMIT_KEY_PREFIX = "intake:ratelimit:"


def _load_token_entries() -> dict[str, dict[str, Any]]:
    """读 ticket_intake_tokens JSON → {token: entry}；非法/缺省返回空。

    entry 至少包含 ``source``；可选 ``rate_limit_per_min``。
    """
    raw = get_config_value("ticket_intake_tokens", "{}")
    data: Any = raw if isinstance(raw, dict) else None
    if data is None and isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                data = parsed
        except json.JSONDecodeError:
            logger.warning("ticket_intake_tokens is not valid JSON")
    result: dict[str, dict[str, Any]] = {}
    for k, v in (data or {}).items():
        if not isinstance(v, dict):
            continue
        source = str(v.get("source") or "").strip()
        if not source:
            continue
        entry: dict[str, Any] = {"source": source}
        rate = v.get("rate_limit_per_min")
        if rate is not None:
            try:
                entry["rate_limit_per_min"] = int(rate)
            except (TypeError, ValueError):
                pass
        result[str(k)] = entry
    return result


def resolve_source_by_token(token: Optional[str]) -> Optional[str]:
    """纯函数：token → 绑定 source；无效返回 None。"""
    tok = (token or "").strip()
    entry = _load_token_entries().get(tok) if tok else None
    return entry["source"] if entry else None


async def _check_rate_limit(token: str, limit: int) -> None:
    """per-token 固定窗口限流；超额抛 429；Redis 不可用降级放行。"""
    if limit <= 0:
        return
    redis = get_redis_client()
    if redis is None:
        return
    window = int(time.time() // 60)
    key = f"{_RATE_LIMIT_KEY_PREFIX}{token}:{window}"
    try:
        count = await redis.incr(key)
        if count == 1:
            await redis.expire(key, 90)
    except Exception as exc:
        logger.warning("intake rate-limit check failed (fail-open): %s", exc)
        return
    if count > limit:
        logger.warning("intake rate limit exceeded: token=%s count=%s limit=%s",
                       token[:8] + "***", count, limit)
        raise HTTPException(
            status_code=429,
            detail=f"接入 Token 请求过于频繁（>{limit}/min），请稍后重试",
        )


async def verify_intake_token(
    x_atticus_token: Optional[str] = Header(default=None, alias=INTAKE_TOKEN_HEADER),
) -> str:
    """FastAPI 依赖：校验 X-Atticus-Token + 限流，返回绑定的 source。失败抛 401/429。"""
    tok = (x_atticus_token or "").strip()
    entry = _load_token_entries().get(tok) if tok else None
    if not entry:
        raise HTTPException(status_code=401, detail="无效的接入 Token（X-Atticus-Token）")
    await _check_rate_limit(tok, int(entry.get("rate_limit_per_min") or 0))
    return entry["source"]
