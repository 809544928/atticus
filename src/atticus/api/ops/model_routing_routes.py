"""Real-time model-routing state (health / freeze / QPS) for ops/debugging.

Reflects live Redis state (rolling stat counters + freeze markers); historical
trends and the derived capacity *limit* are served from InfluxDB elsewhere.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query

from atticus.infra import model_router
from atticus.infra.auth import CurrentUser, get_current_user
from atticus.infra.config import dynamic_settings
from atticus.infra.timezone import SHANGHAI_TZ
from atticus.models.common_schemas import StatusInfo

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/atticus/ops", tags=["ops"])

_RANGE_PRESETS: dict[str, int] = {
    "5m": 5,
    "30m": 30,
    "1h": 60,
    "3h": 180,
    "1d": 1440,
    "7d": 10080,
    "30d": 43200,
}


def _parse_time_range(
    start: Optional[str], end: Optional[str], range_preset: Optional[str]
) -> tuple[datetime, datetime]:
    """Resolve an explicit [start, end) window or fall back to a preset (default 6h)."""
    now_utc = datetime.now(SHANGHAI_TZ).astimezone(timezone.utc)
    if start and end:
        try:
            s = datetime.fromisoformat(start)
            e = datetime.fromisoformat(end)
            if s.tzinfo is None:
                s = s.replace(tzinfo=SHANGHAI_TZ)
            if e.tzinfo is None:
                e = e.replace(tzinfo=SHANGHAI_TZ)
            return s.astimezone(timezone.utc), e.astimezone(timezone.utc)
        except ValueError:
            logger.warning(
                "_parse_time_range: invalid ISO8601 params start=%r end=%r, falling back to preset",
                start,
                end,
            )
    minutes = _RANGE_PRESETS.get(range_preset or "", 360)
    return now_utc - timedelta(minutes=minutes), now_utc


def _all_configured_models() -> list[str]:
    """All model keys from ``llm_model_config`` (order-preserving, deduplicated)."""
    out: list[str] = []
    seen: set[str] = set()

    def _add(name: str) -> None:
        n = name.strip()
        if n and n not in seen:
            seen.add(n)
            out.append(n)

    cfg_raw = getattr(dynamic_settings, "llm_model_config", None)
    if cfg_raw:
        try:
            cfg = json.loads(cfg_raw) if isinstance(cfg_raw, str) else cfg_raw
            if isinstance(cfg, dict):
                for k in cfg:
                    if isinstance(k, str):
                        _add(k)
        except (json.JSONDecodeError, TypeError):
            pass

    return out


@router.get("/model-routing")
async def get_model_routing(
    models: Optional[str] = Query(
        default=None,
        description="逗号分隔的模型 key 列表；缺省时聚合 llm_model_pools 中的全部模型",
    ),
    current_user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    """实时模型路由状态：各模型健康度/QPS、各 capacity_group 冻结剩余时间。"""
    if models:
        model_list = [m.strip() for m in models.split(",") if m.strip()]
    else:
        model_list = _all_configured_models()

    snap = await model_router.snapshot(model_list)
    return {"status": StatusInfo.success().model_dump(), "body": snap}


@router.get("/model-routing/summary")
async def get_model_routing_summary(
    start: Optional[str] = Query(default=None, description="ISO8601 起始时间（含）"),
    end: Optional[str] = Query(default=None, description="ISO8601 结束时间（不含）"),
    range_preset: Optional[str] = Query(default=None, description="预设窗口，如 1h/3h/1d；缺省 6h"),
    current_user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    """历史汇总：窗口内各模型/容量组的调用量、成功/429/失败计数、成功率/429率/平均时延。"""
    from atticus.services.model_routing_read_service import get_routing_summary

    s, e = _parse_time_range(start, end, range_preset)
    body = await get_routing_summary(s, e)
    return {"status": StatusInfo.success().model_dump(), "body": body}


@router.get("/model-routing/timeseries")
async def get_model_routing_timeseries(
    start: Optional[str] = Query(default=None, description="ISO8601 起始时间（含）"),
    end: Optional[str] = Query(default=None, description="ISO8601 结束时间（不含）"),
    range_preset: Optional[str] = Query(default=None, description="预设窗口，如 1h/3h/1d；缺省 6h"),
    current_user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    """历史趋势：自适应分桶，每模型一条 series（调用量/成功率/429率/平均时延）。"""
    from atticus.services.model_routing_read_service import get_routing_timeseries

    s, e = _parse_time_range(start, end, range_preset)
    body = await get_routing_timeseries(s, e)
    return {"status": StatusInfo.success().model_dump(), "body": body}
