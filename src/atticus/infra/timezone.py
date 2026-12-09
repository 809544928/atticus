"""Timezone utilities — project-wide China Standard Time (Asia/Shanghai, UTC+8)."""

from datetime import datetime, timezone, timedelta

SHANGHAI_TZ = timezone(timedelta(hours=8))


def now_utc() -> datetime:
    """Return current datetime in Asia/Shanghai timezone (UTC+8)."""
    return datetime.now(timezone.utc)


def timestamp_ms_to_utc(ts_ms: int) -> datetime:
    """Convert a millisecond unix timestamp to UTC datetime."""
    return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)


def utc_to_shanghai(dt: datetime) -> datetime | None:
    if dt is None:
        return None

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)

    return dt.astimezone(SHANGHAI_TZ)


def ts_to_str(ts, fmt="%Y-%m-%d %H:%M:%S"):
    if not ts:
        return None
    try:
        ts_val = float(ts)
        if ts_val > 1e12:
            ts_val /= 1000.0

        # 转为北京时间
        dt = datetime.fromtimestamp(ts_val, tz=timezone.utc).astimezone(timezone(timedelta(hours=8)))
        return dt.strftime(fmt)
    except Exception:
        return str(ts)
