from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from typing import TYPE_CHECKING, Optional
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

import dateparser
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from atticus.tools.base import ToolDef

from atticus.infra.config import dynamic_settings


def _default_timezone_name() -> str:
    return (
        getattr(dynamic_settings, "agent_default_timezone", None)
        or getattr(dynamic_settings, "default_timezone", None)
        or "Asia/Shanghai"
    )


def _default_end_delay_seconds() -> int:
    # Monitoring systems often have ingest delay; default to 5 minutes.
    try:
        return int(getattr(dynamic_settings, "metrics_time_end_delay_seconds", 300) or 300)
    except Exception:
        return 300


def _default_round_to_seconds() -> int:
    try:
        return int(getattr(dynamic_settings, "metrics_time_round_to_seconds", 60) or 60)
    except Exception:
        return 60


def _tz(tz_name: Optional[str]) -> ZoneInfo:
    name = (tz_name or "").strip() or _default_timezone_name()

    # Common timezone aliases that ZoneInfo doesn't recognize
    tz_aliases = {
        "GMT+8": "Asia/Shanghai",
        "CST": "Asia/Shanghai",
        "UTC+8": "Asia/Shanghai",
        "+08:00": "Asia/Shanghai",
        "+0800": "Asia/Shanghai",
        "北京时间": "Asia/Shanghai",
    }
    name = tz_aliases.get(name, name)

    try:
        return ZoneInfo(name)
    except Exception:
        # Fallback to Asia/Shanghai (default business timezone)
        return ZoneInfo("Asia/Shanghai")


def _epoch_ms(dt: datetime) -> int:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=dt_timezone.utc)
    return int(dt.timestamp() * 1000)


def _floor_ms(ms: int, round_to_seconds: int) -> int:
    if round_to_seconds <= 0:
        return ms
    step = round_to_seconds * 1000
    return ms - (ms % step)


def _coerce_epoch_ms(value: int) -> int:
    """Accept seconds or milliseconds, return milliseconds.

    Heuristic:
    - < 10^11 => seconds (e.g., 1700000000)
    - otherwise => milliseconds
    """
    if value < 100_000_000_000:
        return int(value * 1000)
    return int(value)


def _iso_z(dt: datetime) -> str:
    # Always return ISO with timezone offset.
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=dt_timezone.utc)
    return dt.isoformat()


_RE_CN_REL = re.compile(r"(最近|过去|近)\s*(\d+)\s*(分钟|分|小时|时|天|日|周)")
_RE_EN_REL = re.compile(
    r"\b(last|past)\s+(\d+)\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days|w|week|weeks)\b",
    re.IGNORECASE,
)


def _parse_relative_range(text: str, *, now: datetime) -> Optional[tuple[datetime, datetime, str]]:
    t = (text or "").strip()
    if not t:
        return None

    m = _RE_CN_REL.search(t)
    if m:
        n = int(m.group(2))
        unit = m.group(3)
        if unit in ("分钟", "分"):
            delta = timedelta(minutes=n)
        elif unit in ("小时", "时"):
            delta = timedelta(hours=n)
        elif unit in ("天", "日"):
            delta = timedelta(days=n)
        else:  # 周
            delta = timedelta(weeks=n)
        return (now - delta, now, f"relative_cn:{m.group(0)}")

    m2 = _RE_EN_REL.search(t)
    if m2:
        n = int(m2.group(2))
        u = m2.group(3).lower()
        if u in ("s", "sec", "secs", "second", "seconds"):
            delta = timedelta(seconds=n)
        elif u in ("m", "min", "mins", "minute", "minutes"):
            delta = timedelta(minutes=n)
        elif u in ("h", "hr", "hrs", "hour", "hours"):
            delta = timedelta(hours=n)
        elif u in ("d", "day", "days"):
            delta = timedelta(days=n)
        else:
            delta = timedelta(weeks=n)
        return (now - delta, now, f"relative_en:{m2.group(0)}")

    # Short forms like 15m/2h/7d
    m3 = re.search(r"\b(\d+)\s*(s|m|h|d|w)\b", t, re.IGNORECASE)
    if m3 and (
        "最近" in t or "近" in t or "过去" in t or "last" in t.lower() or "past" in t.lower()
    ):
        n = int(m3.group(1))
        u = m3.group(2).lower()
        delta = {
            "s": timedelta(seconds=n),
            "m": timedelta(minutes=n),
            "h": timedelta(hours=n),
            "d": timedelta(days=n),
            "w": timedelta(weeks=n),
        }[u]
        return (now - delta, now, f"relative_short:{m3.group(0)}")

    return None


def _parse_day_keywords(
    text: str, *, now: datetime, tzinfo: ZoneInfo
) -> Optional[tuple[datetime, datetime, str]]:
    t = (text or "").strip().lower()
    if not t:
        return None

    def day_start(d: datetime) -> datetime:
        return d.replace(hour=0, minute=0, second=0, microsecond=0)

    if "today" in t or "今天" in t:
        start = day_start(now)
        return (start, now, "day:today")
    if "yesterday" in t or "昨天" in t or "昨日" in t:
        start = day_start(now - timedelta(days=1))
        end = day_start(now)
        return (start, end, "day:yesterday")

    if "this week" in t or "本周" in t:
        # Monday as week start
        start = day_start(now) - timedelta(days=now.weekday())
        return (start, now, "week:this_week")
    if "last week" in t or "上周" in t:
        start_this = day_start(now) - timedelta(days=now.weekday())
        start = start_this - timedelta(days=7)
        end = start_this
        return (start, end, "week:last_week")

    if "this month" in t or "本月" in t:
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        return (start, now, "month:this_month")
    if "last month" in t or "上月" in t:
        first_this = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        last_month_end = first_this
        # go back 1 day to land in last month
        d = first_this - timedelta(days=1)
        start = d.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        return (start, last_month_end, "month:last_month")

    return None


_RE_ISO = re.compile(r"(\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?(?:Z|[+-]\d{2}:\d{2})?)")
_RE_YMD = re.compile(r"\b(\d{4})[/-](\d{1,2})[/-](\d{1,2})\b")
_RE_YMD_TIME_RANGE = re.compile(
    r"\b(\d{4}[/-]\d{1,2}[/-]\d{1,2})\s+"
    r"(\d{1,2}:\d{2}(?::\d{2})?)\s*[-~—–至到]\s*"
    r"(\d{1,2}:\d{2}(?::\d{2})?)\b"
)


def _parse_time_part(value: str) -> tuple[int, int, int]:
    parts = value.strip().split(":")
    hour = int(parts[0])
    minute = int(parts[1]) if len(parts) > 1 else 0
    second = int(parts[2]) if len(parts) > 2 else 0
    return hour, minute, second


def _normalize_24h(raw: str) -> str:
    """Replace '24:00(:00)' with '00:00(:00)' and track that +1 day is needed.

    Returns the normalized string.  Callers that need the +1 day adjustment
    should also call _needs_day_rollover on the original string.
    """
    return re.sub(r"\b24:00(?::00)?\b", "00:00:00", raw)


def _needs_day_rollover(raw: str) -> bool:
    return bool(re.search(r"\b24:00(?::00)?\b", raw))


def _parse_with_dateparser(text: str, *, tzinfo: ZoneInfo, now_dt: datetime) -> Optional[datetime]:
    if not text:
        return None
    tz_name = getattr(tzinfo, "key", None) or str(tzinfo)
    dt = dateparser.parse(
        text,
        languages=["zh", "en"],
        settings={
            "TIMEZONE": tz_name,
            "TO_TIMEZONE": tz_name,
            "RETURN_AS_TIMEZONE_AWARE": True,
            "PREFER_DATES_FROM": "past",
            "RELATIVE_BASE": now_dt,
        },
    )
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tzinfo)
    return dt.astimezone(tzinfo)


def _try_parse_explicit(
    text: str, *, tzinfo: ZoneInfo, now_dt: datetime
) -> Optional[tuple[datetime, datetime, str]]:
    t = (text or "").strip()
    if not t:
        return None

    # If user passes explicit ranges: "start=... end=..."
    m = re.search(
        r"start(?:_time)?(?:_ms)?\s*=\s*(.+?)\s+end(?:_time)?(?:_ms)?\s*=\s*(.+)",
        t,
        re.IGNORECASE,
    )
    if m:
        start_raw = m.group(1).strip()
        end_raw = m.group(2).strip()
        if start_raw.isdigit() and end_raw.isdigit() and len(start_raw) >= 9 and len(end_raw) >= 9:
            s_ms = _coerce_epoch_ms(int(start_raw))
            e_ms = _coerce_epoch_ms(int(end_raw))
            s_dt = datetime.fromtimestamp(s_ms / 1000, tz=dt_timezone.utc).astimezone(tzinfo)
            e_dt = datetime.fromtimestamp(e_ms / 1000, tz=dt_timezone.utc).astimezone(tzinfo)
            return (s_dt, e_dt, "explicit:epoch_kv")
        start_dt = _parse_with_dateparser(start_raw, tzinfo=tzinfo, now_dt=now_dt)
        end_dt = _parse_with_dateparser(end_raw, tzinfo=tzinfo, now_dt=now_dt)
        if start_dt and end_dt:
            return (start_dt, end_dt, "explicit:kv_range")

    # Date + time range like "2026-01-21 18:00-19:00"
    m_range = _RE_YMD_TIME_RANGE.search(t)
    if m_range:
        date_raw, start_raw, end_raw = m_range.groups()
        date_raw = date_raw.replace("/", "-")
        y, mo, d = [int(x) for x in date_raw.split("-")]
        start_rollover = _needs_day_rollover(start_raw)
        end_rollover = _needs_day_rollover(end_raw)
        sh, sm, ss = _parse_time_part(_normalize_24h(start_raw))
        eh, em, es = _parse_time_part(_normalize_24h(end_raw))
        start_dt = datetime(y, mo, d, sh, sm, ss, tzinfo=tzinfo)
        end_dt = datetime(y, mo, d, eh, em, es, tzinfo=tzinfo)
        if start_rollover:
            start_dt = start_dt + timedelta(days=1)
        if end_rollover:
            end_dt = end_dt + timedelta(days=1)
        if end_dt <= start_dt:
            end_dt = end_dt + timedelta(days=1)
        return (start_dt, end_dt, "explicit:ymd_time_range")

    # ISO strings: take first two as start/end
    iso = _RE_ISO.findall(t)
    if len(iso) >= 2:

        def parse_one(s: str) -> datetime:
            rollover = _needs_day_rollover(s)
            s2 = _normalize_24h(s).replace("Z", "+00:00")
            dt = datetime.fromisoformat(s2)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=tzinfo)
            dt = dt.astimezone(tzinfo)
            if rollover:
                dt = dt + timedelta(days=1)
            return dt

        start = parse_one(iso[0])
        end = parse_one(iso[1])
        return (start, end, "explicit:iso_pair")

    # Single YYYY-MM-DD => that whole day
    m3 = _RE_YMD.search(t)
    if m3:
        y, mo, d = int(m3.group(1)), int(m3.group(2)), int(m3.group(3))
        start = datetime(y, mo, d, 0, 0, 0, tzinfo=tzinfo)
        end = start + timedelta(days=1)
        return (start, end, "explicit:ymd_day")

    return None


@dataclass(frozen=True)
class _ResolvedRange:
    timezone: str
    now_ms: int
    start_time_ms: int
    end_time_ms: int
    start_time_iso: str
    end_time_iso: str
    round_to_seconds: int
    end_delay_seconds: int
    reason: str


def _resolve(
    *,
    text: str,
    timezone_name: Optional[str],
    now_ms: Optional[int],
    round_to_seconds: Optional[int],
    end_delay_seconds: Optional[int],
    default_range: str,
) -> _ResolvedRange:
    tzinfo = _tz(timezone_name)
    tz_name = timezone_name or _default_timezone_name()
    r = int(round_to_seconds) if round_to_seconds is not None else _default_round_to_seconds()
    delay = (
        int(end_delay_seconds) if end_delay_seconds is not None else _default_end_delay_seconds()
    )

    if now_ms is None:
        now_dt = datetime.now(tzinfo)
        now_ms_val = _epoch_ms(now_dt)
    else:
        now_ms_val = _coerce_epoch_ms(int(now_ms))
        now_dt = datetime.fromtimestamp(now_ms_val / 1000, tz=dt_timezone.utc).astimezone(tzinfo)

    # Apply end delay for metrics querying.
    end_dt = now_dt - timedelta(seconds=max(delay, 0))
    reason = ""

    explicit = _try_parse_explicit(text, tzinfo=tzinfo, now_dt=now_dt)
    if explicit:
        start_dt, end_dt2, reason = explicit
        end_dt = end_dt2
    else:
        day_kw = _parse_day_keywords(text, now=end_dt, tzinfo=tzinfo)
        if day_kw:
            start_dt, end_dt2, reason = day_kw
            end_dt = end_dt2
        else:
            rel = _parse_relative_range(text, now=end_dt)
            if rel:
                start_dt, end_dt2, reason = rel
                end_dt = end_dt2
            else:
                # Default fallback
                if default_range in ("last_1h", "recent_1h"):
                    start_dt = end_dt - timedelta(hours=1)
                elif default_range == "last_30m":
                    start_dt = end_dt - timedelta(minutes=30)
                else:
                    start_dt = end_dt - timedelta(hours=1)
                reason = f"default:{default_range}"

    start_ms = _epoch_ms(start_dt.astimezone(dt_timezone.utc))
    end_ms = _epoch_ms(end_dt.astimezone(dt_timezone.utc))

    # Round down for stable, cache-friendly windows.
    start_ms = _floor_ms(start_ms, r)
    end_ms = _floor_ms(end_ms, r)
    if end_ms <= start_ms:
        # Ensure at least 1 step.
        end_ms = start_ms + max(r, 1) * 1000

    start_iso = _iso_z(
        datetime.fromtimestamp(start_ms / 1000, tz=dt_timezone.utc).astimezone(tzinfo)
    )
    end_iso = _iso_z(datetime.fromtimestamp(end_ms / 1000, tz=dt_timezone.utc).astimezone(tzinfo))

    return _ResolvedRange(
        timezone=tz_name,
        now_ms=now_ms_val,
        start_time_ms=start_ms,
        end_time_ms=end_ms,
        start_time_iso=start_iso,
        end_time_iso=end_iso,
        round_to_seconds=r,
        end_delay_seconds=delay,
        reason=reason or "unknown",
    )


class GetNowInput(BaseModel):
    timezone: Optional[str] = Field(default=None, description="IANA timezone.")


async def get_now(timezone: Optional[str] = None) -> str:
    tzinfo = _tz(timezone)
    dt = datetime.now(tzinfo)
    now_ms = _epoch_ms(dt.astimezone(dt_timezone.utc))
    result = {
        "timezone": timezone or _default_timezone_name(),
        "now_ms": now_ms,
        "now_iso": _iso_z(dt),
    }
    return json.dumps(result, ensure_ascii=False)


class ResolveTimeRangeInput(BaseModel):
    text: str = Field(
        default="",
        description=(
            "Natural-language time expression extracted from the user query, "
            "e.g. '最近1小时', 'last 30 minutes', 'today', '2026-01-19 10:00-12:00'. "
            "If the user does not mention a specific time range, pass an empty string "
            "and the tool will use the default_range."
        ),
    )
    timezone: Optional[str] = Field(default=None, description="IANA timezone.")
    now_ms: Optional[int] = Field(default=None, description="Reference 'now' (epoch ms).")
    round_to_seconds: Optional[int] = Field(default=None, description="Rounding step (seconds).")
    end_delay_seconds: Optional[int] = Field(default=None, description="End delay for ingest lag.")
    default_range: str = Field(default="last_1h", description="Fallback: last_1h/last_30m.")


async def resolve_time_range(
    text: str = "",
    timezone: Optional[str] = None,
    now_ms: Optional[int] = None,
    round_to_seconds: Optional[int] = None,
    end_delay_seconds: Optional[int] = None,
    default_range: str = "last_1h",
) -> str:
    try:
        return _resolve_time_range_inner(
            text=text,
            timezone=timezone,
            now_ms=now_ms,
            round_to_seconds=round_to_seconds,
            end_delay_seconds=end_delay_seconds,
            default_range=default_range,
        )
    except Exception as exc:
        logger.exception("resolve_time_range failed for text=%r", text)
        return json.dumps(
            {
                "error": str(exc),
                "hint": (
                    "Failed to parse the time expression. "
                    "Please fix the input and retry. "
                    "Common issue: use '23:59:59' instead of '24:00'."
                ),
                "original_text": text,
            },
            ensure_ascii=False,
        )


def _resolve_time_range_inner(
    text: str = "",
    timezone: Optional[str] = None,
    now_ms: Optional[int] = None,
    round_to_seconds: Optional[int] = None,
    end_delay_seconds: Optional[int] = None,
    default_range: str = "last_1h",
) -> str:
    resolved = _resolve(
        text=text,
        timezone_name=timezone,
        now_ms=now_ms,
        round_to_seconds=round_to_seconds,
        end_delay_seconds=end_delay_seconds,
        default_range=default_range,
    )
    tzinfo = _tz(timezone)
    tz_name = resolved.timezone or _default_timezone_name()

    start_dt_local = datetime.fromtimestamp(
        resolved.start_time_ms / 1000, tz=dt_timezone.utc
    ).astimezone(tzinfo)
    end_dt_local = datetime.fromtimestamp(
        resolved.end_time_ms / 1000, tz=dt_timezone.utc
    ).astimezone(tzinfo)
    start_local = start_dt_local.strftime("%Y-%m-%d %H:%M:%S")
    end_local = end_dt_local.strftime("%Y-%m-%d %H:%M:%S")

    start_dt_utc = datetime.fromtimestamp(resolved.start_time_ms / 1000, tz=dt_timezone.utc)
    end_dt_utc = datetime.fromtimestamp(resolved.end_time_ms / 1000, tz=dt_timezone.utc)
    start_utc = start_dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    end_utc = end_dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")

    start_ch = f"toDateTime('{start_local}', '{tz_name}')"
    end_ch = f"toDateTime('{end_local}', '{tz_name}')"

    return json.dumps(
        {
            "timezone": tz_name,
            "now_ms": resolved.now_ms,
            # epoch timestamps
            "start_time_ms": resolved.start_time_ms,
            "end_time_ms": resolved.end_time_ms,
            "start_time_s": resolved.start_time_ms // 1000,
            "end_time_s": resolved.end_time_ms // 1000,
            # ISO 8601 with timezone offset — for Prometheus time_from/time_to
            "start_time_iso": resolved.start_time_iso,
            "end_time_iso": resolved.end_time_iso,
            # UTC ISO 8601 (YYYY-MM-DDTHH:MM:SSZ) — for InfluxDB WHERE clauses
            "start_time_utc": start_utc,
            "end_time_utc": end_utc,
            # Local datetime (YYYY-MM-DD HH:MM:SS, no tz) — for MySQL (when server tz = Asia/Shanghai)
            "start_time_local": start_local,
            "end_time_local": end_local,
            # ClickHouse SQL expression with explicit timezone — paste directly into WHERE
            "start_time_clickhouse": start_ch,
            "end_time_clickhouse": end_ch,
            "round_to_seconds": resolved.round_to_seconds,
            "end_delay_seconds": resolved.end_delay_seconds,
            "reason": resolved.reason,
        },
        ensure_ascii=False,
    )


def get_tool_defs() -> list["ToolDef"]:
    """Get framework-agnostic tool definitions for time tools.

    Returns:
        List of ToolDef instances that can be converted to various formats.
    """
    from atticus.tools.base import ToolDef

    return [
        ToolDef(
            name="get_now",
            description="Get current time (now_ms + now_iso).",
            parameters=GetNowInput,
            handler=get_now,
        ),
        ToolDef(
            name="resolve_time_range",
            description=(
                "Parse time range to start/end timestamps. MUST call before any data query. "
                "Returns multiple formats — pick the right one for each datasource type:\n"
                "  _ms: epoch milliseconds → APM tools, log tools\n"
                "  _s: epoch seconds → some MCP tools\n"
                "  _iso: ISO 8601 with tz offset → Prometheus time_from/time_to\n"
                "  _utc: UTC ISO 8601 (YYYY-MM-DDTHH:MM:SSZ) → InfluxDB WHERE\n"
                "  _local: local datetime (YYYY-MM-DD HH:MM:SS, no tz) → MySQL (server tz must match)\n"
                "  _clickhouse: toDateTime('...','Asia/Shanghai') SQL expr → ClickHouse WHERE\n"
                "IMPORTANT: All observability data uses Asia/Shanghai timezone — "
                "do NOT pass other timezones unless explicitly instructed."
            ),
            parameters=ResolveTimeRangeInput,
            handler=resolve_time_range,
        ),
    ]


def get_time_tools() -> list[StructuredTool]:
    """Factory to build time tools for agents/subagents.

    Note: This is a legacy function for backward compatibility.
    Prefer using get_tool_defs() for new code.
    """
    from atticus.tools.adapters.langchain import to_langchain_list

    return to_langchain_list(get_tool_defs())
