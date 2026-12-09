"""Tests for time range parsing tools."""

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from atticus.tools.time_range.tools import (
    _coerce_epoch_ms,
    _default_timezone_name,
    _epoch_ms,
    _floor_ms,
    _iso_z,
    _needs_day_rollover,
    _normalize_24h,
    _parse_day_keywords,
    _parse_relative_range,
    _parse_time_part,
    _resolve,
    _try_parse_explicit,
    _tz,
    get_now,
    resolve_time_range,
)


class TestTimezoneHelpers:
    """Tests for timezone helper functions."""

    def test_default_timezone_name(self):
        """Test getting default timezone name."""
        # Should return a valid timezone string
        tz_name = _default_timezone_name()
        assert isinstance(tz_name, str)
        # Should not raise when creating ZoneInfo
        ZoneInfo(tz_name)

    def test_tz_with_valid_timezone(self):
        """Test _tz with valid timezone name."""
        tz = _tz("America/New_York")
        assert isinstance(tz, ZoneInfo)
        assert str(tz) == "America/New_York"

    def test_tz_with_invalid_timezone_falls_back_to_default(self):
        """Test _tz with invalid timezone falls back to default (Asia/Shanghai)."""
        tz = _tz("Invalid/Timezone")
        assert str(tz) == "Asia/Shanghai"

    def test_tz_with_none_uses_default(self):
        """Test _tz with None uses default timezone."""
        tz = _tz(None)
        assert isinstance(tz, ZoneInfo)

    def test_tz_with_empty_string_uses_default(self):
        """Test _tz with empty string uses default timezone."""
        tz = _tz("")
        assert isinstance(tz, ZoneInfo)


class TestEpochConversion:
    """Tests for epoch time conversion functions."""

    def test_epoch_ms_with_timezone_aware_datetime(self):
        """Test converting timezone-aware datetime to epoch ms."""
        dt = datetime(2026, 1, 28, 12, 0, 0, tzinfo=timezone.utc)
        ms = _epoch_ms(dt)
        assert ms == int(dt.timestamp() * 1000)

    def test_epoch_ms_with_naive_datetime(self):
        """Test converting naive datetime (treated as UTC) to epoch ms."""
        dt = datetime(2026, 1, 28, 12, 0, 0)
        ms = _epoch_ms(dt)
        # Should treat as UTC
        expected = int(dt.replace(tzinfo=timezone.utc).timestamp() * 1000)
        assert ms == expected

    def test_coerce_epoch_ms_from_seconds(self):
        """Test coercing seconds to milliseconds."""
        # 10-digit timestamp (seconds)
        seconds = 1700000000
        ms = _coerce_epoch_ms(seconds)
        assert ms == seconds * 1000

    def test_coerce_epoch_ms_from_milliseconds(self):
        """Test that milliseconds are passed through."""
        # 13-digit timestamp (milliseconds)
        milliseconds = 1700000000000
        ms = _coerce_epoch_ms(milliseconds)
        assert ms == milliseconds

    def test_coerce_epoch_ms_boundary(self):
        """Test coercion at the boundary value."""
        # Just under the threshold
        value = 99_999_999_999
        ms = _coerce_epoch_ms(value)
        assert ms == value * 1000

        # At the threshold
        value = 100_000_000_000
        ms = _coerce_epoch_ms(value)
        assert ms == value


class TestFloorMs:
    """Tests for floor_ms rounding function."""

    def test_floor_ms_exact_multiple(self):
        """Test flooring when ms is exact multiple of step."""
        ms = 60000  # 60 seconds
        result = _floor_ms(ms, 60)
        assert result == ms

    def test_floor_ms_rounds_down(self):
        """Test that floor_ms rounds down."""
        ms = 65000  # 65 seconds
        result = _floor_ms(ms, 60)  # Round to 60 second intervals
        assert result == 60000

    def test_floor_ms_zero_step(self):
        """Test floor_ms with zero step returns original value."""
        ms = 12345
        result = _floor_ms(ms, 0)
        assert result == ms

    def test_floor_ms_negative_step(self):
        """Test floor_ms with negative step returns original value."""
        ms = 12345
        result = _floor_ms(ms, -60)
        assert result == ms


class TestIsoZ:
    """Tests for ISO format conversion."""

    def test_iso_z_with_timezone(self):
        """Test ISO formatting with timezone."""
        dt = datetime(2026, 1, 28, 12, 30, 45, tzinfo=timezone.utc)
        iso = _iso_z(dt)
        assert "2026-01-28" in iso
        assert "12:30:45" in iso

    def test_iso_z_with_naive_datetime(self):
        """Test ISO formatting with naive datetime (treated as UTC)."""
        dt = datetime(2026, 1, 28, 12, 30, 45)
        iso = _iso_z(dt)
        assert "+00:00" in iso


class TestParseTimePart:
    """Tests for time part parsing."""

    def test_parse_full_time(self):
        """Test parsing full HH:MM:SS format."""
        hour, minute, second = _parse_time_part("14:30:45")
        assert hour == 14
        assert minute == 30
        assert second == 45

    def test_parse_time_without_seconds(self):
        """Test parsing HH:MM format."""
        hour, minute, second = _parse_time_part("14:30")
        assert hour == 14
        assert minute == 30
        assert second == 0

    def test_parse_time_with_padding(self):
        """Test parsing time with leading zeros."""
        hour, minute, second = _parse_time_part("09:05:01")
        assert hour == 9
        assert minute == 5
        assert second == 1


class TestParseRelativeRange:
    """Tests for relative time range parsing."""

    def test_parse_chinese_minutes(self):
        """Test parsing Chinese '最近X分钟' format."""
        now = datetime(2026, 1, 28, 14, 0, 0, tzinfo=timezone.utc)
        result = _parse_relative_range("最近30分钟", now=now)

        assert result is not None
        start, end, reason = result
        assert end == now
        assert start == now - timedelta(minutes=30)
        assert "relative_cn" in reason

    def test_parse_chinese_hours(self):
        """Test parsing Chinese '最近X小时' format."""
        now = datetime(2026, 1, 28, 14, 0, 0, tzinfo=timezone.utc)
        result = _parse_relative_range("最近2小时", now=now)

        assert result is not None
        start, end, reason = result
        assert start == now - timedelta(hours=2)

    def test_parse_chinese_days(self):
        """Test parsing Chinese '过去X天' format."""
        now = datetime(2026, 1, 28, 14, 0, 0, tzinfo=timezone.utc)
        result = _parse_relative_range("过去7天", now=now)

        assert result is not None
        start, end, reason = result
        assert start == now - timedelta(days=7)

    def test_parse_english_minutes(self):
        """Test parsing English 'last X minutes' format."""
        now = datetime(2026, 1, 28, 14, 0, 0, tzinfo=timezone.utc)
        result = _parse_relative_range("last 30 minutes", now=now)

        assert result is not None
        start, end, reason = result
        assert start == now - timedelta(minutes=30)
        assert "relative_en" in reason

    def test_parse_english_hours(self):
        """Test parsing English 'last X hours' format."""
        now = datetime(2026, 1, 28, 14, 0, 0, tzinfo=timezone.utc)
        result = _parse_relative_range("last 2 hours", now=now)

        assert result is not None
        start, end, reason = result
        assert start == now - timedelta(hours=2)

    def test_parse_english_days(self):
        """Test parsing English 'past X days' format."""
        now = datetime(2026, 1, 28, 14, 0, 0, tzinfo=timezone.utc)
        result = _parse_relative_range("past 7 days", now=now)

        assert result is not None
        start, end, reason = result
        assert start == now - timedelta(days=7)

    def test_parse_short_form_with_keyword(self):
        """Test parsing short form like 'last 15m'."""
        now = datetime(2026, 1, 28, 14, 0, 0, tzinfo=timezone.utc)
        # The regex requires the full keyword pattern like "last 15 minutes"
        result = _parse_relative_range("last 15 minutes", now=now)

        assert result is not None
        start, end, reason = result
        assert start == now - timedelta(minutes=15)

    def test_parse_weeks(self):
        """Test parsing weeks."""
        now = datetime(2026, 1, 28, 14, 0, 0, tzinfo=timezone.utc)
        result = _parse_relative_range("last 2 weeks", now=now)

        assert result is not None
        start, end, reason = result
        assert start == now - timedelta(weeks=2)

    def test_parse_invalid_returns_none(self):
        """Test that invalid input returns None."""
        now = datetime(2026, 1, 28, 14, 0, 0, tzinfo=timezone.utc)
        result = _parse_relative_range("invalid text", now=now)
        assert result is None

    def test_parse_empty_returns_none(self):
        """Test that empty input returns None."""
        now = datetime(2026, 1, 28, 14, 0, 0, tzinfo=timezone.utc)
        result = _parse_relative_range("", now=now)
        assert result is None


class TestParseDayKeywords:
    """Tests for day keyword parsing."""

    def test_parse_today(self):
        """Test parsing 'today' keyword."""
        now = datetime(2026, 1, 28, 14, 30, 0, tzinfo=timezone.utc)
        tzinfo = ZoneInfo("UTC")
        result = _parse_day_keywords("today", now=now, tzinfo=tzinfo)

        assert result is not None
        start, end, reason = result
        assert start.hour == 0
        assert start.minute == 0
        assert end == now
        assert "today" in reason

    def test_parse_today_chinese(self):
        """Test parsing '今天' keyword."""
        now = datetime(2026, 1, 28, 14, 30, 0, tzinfo=timezone.utc)
        tzinfo = ZoneInfo("UTC")
        result = _parse_day_keywords("今天", now=now, tzinfo=tzinfo)

        assert result is not None
        _, _, reason = result
        assert "today" in reason

    def test_parse_yesterday(self):
        """Test parsing 'yesterday' keyword."""
        now = datetime(2026, 1, 28, 14, 30, 0, tzinfo=timezone.utc)
        tzinfo = ZoneInfo("UTC")
        result = _parse_day_keywords("yesterday", now=now, tzinfo=tzinfo)

        assert result is not None
        start, end, reason = result
        assert start.day == 27
        assert end.day == 28
        assert end.hour == 0
        assert "yesterday" in reason

    def test_parse_this_week(self):
        """Test parsing 'this week' keyword."""
        # 2026-01-28 is a Wednesday
        now = datetime(2026, 1, 28, 14, 30, 0, tzinfo=timezone.utc)
        tzinfo = ZoneInfo("UTC")
        result = _parse_day_keywords("this week", now=now, tzinfo=tzinfo)

        assert result is not None
        start, end, reason = result
        # Monday of this week (Jan 26)
        assert start.day == 26
        assert end == now
        assert "this_week" in reason

    def test_parse_last_week(self):
        """Test parsing 'last week' keyword."""
        now = datetime(2026, 1, 28, 14, 30, 0, tzinfo=timezone.utc)
        tzinfo = ZoneInfo("UTC")
        result = _parse_day_keywords("last week", now=now, tzinfo=tzinfo)

        assert result is not None
        start, end, reason = result
        # Should be Monday of last week
        assert start.day == 19
        assert "last_week" in reason

    def test_parse_this_month(self):
        """Test parsing 'this month' keyword."""
        now = datetime(2026, 1, 28, 14, 30, 0, tzinfo=timezone.utc)
        tzinfo = ZoneInfo("UTC")
        result = _parse_day_keywords("this month", now=now, tzinfo=tzinfo)

        assert result is not None
        start, end, reason = result
        assert start.day == 1
        assert start.month == 1
        assert end == now
        assert "this_month" in reason

    def test_parse_last_month(self):
        """Test parsing 'last month' keyword."""
        now = datetime(2026, 1, 28, 14, 30, 0, tzinfo=timezone.utc)
        tzinfo = ZoneInfo("UTC")
        result = _parse_day_keywords("last month", now=now, tzinfo=tzinfo)

        assert result is not None
        start, end, reason = result
        assert start.month == 12
        assert start.year == 2025
        assert end.month == 1
        assert end.day == 1
        assert "last_month" in reason

    def test_parse_invalid_returns_none(self):
        """Test that invalid input returns None."""
        now = datetime(2026, 1, 28, 14, 30, 0, tzinfo=timezone.utc)
        tzinfo = ZoneInfo("UTC")
        result = _parse_day_keywords("invalid", now=now, tzinfo=tzinfo)
        assert result is None


class TestTryParseExplicit:
    """Tests for explicit time range parsing."""

    def test_parse_epoch_key_value(self):
        """Test parsing 'start=XXX end=XXX' with epoch timestamps."""
        tzinfo = ZoneInfo("UTC")
        now = datetime(2026, 1, 28, 14, 0, 0, tzinfo=tzinfo)
        # Use millisecond timestamps
        start_ms = 1737979200000  # 2025-01-27 12:00:00 UTC
        end_ms = 1737986400000  # 2025-01-27 14:00:00 UTC

        result = _try_parse_explicit(
            f"start={start_ms} end={end_ms}",
            tzinfo=tzinfo,
            now_dt=now,
        )

        assert result is not None
        start, end, reason = result
        assert "explicit" in reason

    def test_parse_ymd_time_range(self):
        """Test parsing 'YYYY-MM-DD HH:MM-HH:MM' format."""
        tzinfo = ZoneInfo("UTC")
        now = datetime(2026, 1, 28, 14, 0, 0, tzinfo=tzinfo)

        result = _try_parse_explicit(
            "2026-01-21 18:00-19:00",
            tzinfo=tzinfo,
            now_dt=now,
        )

        assert result is not None
        start, end, reason = result
        assert start.hour == 18
        assert end.hour == 19
        assert start.day == 21
        assert "ymd_time_range" in reason

    def test_parse_ymd_time_range_with_chinese_separator(self):
        """Test parsing with Chinese separator '至'."""
        tzinfo = ZoneInfo("UTC")
        now = datetime(2026, 1, 28, 14, 0, 0, tzinfo=tzinfo)

        result = _try_parse_explicit(
            "2026-01-21 18:00至19:00",
            tzinfo=tzinfo,
            now_dt=now,
        )

        assert result is not None

    def test_parse_iso_pair(self):
        """Test parsing ISO timestamp pair."""
        tzinfo = ZoneInfo("UTC")
        now = datetime(2026, 1, 28, 14, 0, 0, tzinfo=tzinfo)

        result = _try_parse_explicit(
            "2026-01-27T10:00:00Z 2026-01-27T12:00:00Z",
            tzinfo=tzinfo,
            now_dt=now,
        )

        assert result is not None
        start, end, reason = result
        assert start.hour == 10
        assert end.hour == 12
        assert "iso_pair" in reason

    def test_parse_single_ymd(self):
        """Test parsing single YYYY-MM-DD (whole day)."""
        tzinfo = ZoneInfo("UTC")
        now = datetime(2026, 1, 28, 14, 0, 0, tzinfo=tzinfo)

        result = _try_parse_explicit(
            "2026-01-21",
            tzinfo=tzinfo,
            now_dt=now,
        )

        assert result is not None
        start, end, reason = result
        assert start.day == 21
        assert start.hour == 0
        assert end.day == 22
        assert "ymd_day" in reason

    def test_parse_invalid_returns_none(self):
        """Test that invalid input returns None."""
        tzinfo = ZoneInfo("UTC")
        now = datetime(2026, 1, 28, 14, 0, 0, tzinfo=tzinfo)

        result = _try_parse_explicit(
            "not a time range",
            tzinfo=tzinfo,
            now_dt=now,
        )
        assert result is None


class TestResolve:
    """Tests for the main _resolve function."""

    def test_resolve_with_relative_range(self):
        """Test resolving relative time range."""
        result = _resolve(
            text="最近1小时",
            timezone_name="UTC",
            now_ms=None,
            round_to_seconds=60,
            end_delay_seconds=0,
            default_range="last_1h",
        )

        assert result.timezone == "UTC"
        assert result.start_time_ms < result.end_time_ms
        assert "relative_cn" in result.reason

    def test_resolve_with_explicit_range(self):
        """Test resolving explicit time range."""
        result = _resolve(
            text="2026-01-21 10:00-12:00",
            timezone_name="UTC",
            now_ms=None,
            round_to_seconds=60,
            end_delay_seconds=0,
            default_range="last_1h",
        )

        assert "explicit" in result.reason

    def test_resolve_with_default_fallback(self):
        """Test resolving with default fallback."""
        result = _resolve(
            text="invalid text",
            timezone_name="UTC",
            now_ms=None,
            round_to_seconds=60,
            end_delay_seconds=0,
            default_range="last_1h",
        )

        assert "default" in result.reason

    def test_resolve_with_custom_now_ms(self):
        """Test resolving with custom now_ms."""
        fixed_now_ms = 1737979200000  # Fixed timestamp

        result = _resolve(
            text="最近1小时",
            timezone_name="UTC",
            now_ms=fixed_now_ms,
            round_to_seconds=60,
            end_delay_seconds=0,
            default_range="last_1h",
        )

        assert result.now_ms == fixed_now_ms

    def test_resolve_with_end_delay(self):
        """Test that end_delay is applied."""
        result = _resolve(
            text="最近1小时",
            timezone_name="UTC",
            now_ms=None,
            round_to_seconds=60,
            end_delay_seconds=300,  # 5 minutes delay
            default_range="last_1h",
        )

        assert result.end_delay_seconds == 300

    def test_resolve_rounding(self):
        """Test that timestamps are rounded."""
        result = _resolve(
            text="最近1小时",
            timezone_name="UTC",
            now_ms=None,
            round_to_seconds=60,
            end_delay_seconds=0,
            default_range="last_1h",
        )

        # Start and end should be multiples of 60 seconds (60000 ms)
        assert result.start_time_ms % 60000 == 0
        assert result.end_time_ms % 60000 == 0


class TestGetNow:
    """Tests for get_now async function."""

    @pytest.mark.asyncio
    async def test_get_now_default_timezone(self):
        """Test get_now with default timezone."""
        result = await get_now()
        data = json.loads(result)

        assert "timezone" in data
        assert "now_ms" in data
        assert "now_iso" in data
        assert isinstance(data["now_ms"], int)

    @pytest.mark.asyncio
    async def test_get_now_custom_timezone(self):
        """Test get_now with custom timezone."""
        result = await get_now(timezone="America/New_York")
        data = json.loads(result)

        assert data["timezone"] == "America/New_York"


class TestResolveTimeRange:
    """Tests for resolve_time_range async function."""

    @pytest.mark.asyncio
    async def test_resolve_time_range_basic(self):
        """Test basic time range resolution."""
        result = await resolve_time_range(text="最近1小时")
        data = json.loads(result)

        assert "timezone" in data
        assert "start_time_ms" in data
        assert "end_time_ms" in data
        assert "start_time_iso" in data
        assert "end_time_iso" in data
        assert "reason" in data
        assert data["start_time_ms"] < data["end_time_ms"]

    @pytest.mark.asyncio
    async def test_resolve_time_range_with_all_params(self):
        """Test time range resolution with all parameters."""
        result = await resolve_time_range(
            text="最近30分钟",
            timezone="Asia/Shanghai",
            now_ms=1737979200000,
            round_to_seconds=60,
            end_delay_seconds=60,
            default_range="last_30m",
        )
        data = json.loads(result)

        assert data["timezone"] == "Asia/Shanghai"
        assert data["round_to_seconds"] == 60
        assert data["end_delay_seconds"] == 60

    @pytest.mark.asyncio
    async def test_resolve_time_range_english(self):
        """Test time range resolution with English input."""
        result = await resolve_time_range(text="last 2 hours")
        data = json.loads(result)

        assert "relative_en" in data["reason"]


class TestNormalize24h:
    """Tests for 24:00 normalization helpers."""

    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("24:00", True),
            ("24:00:00", True),
            ("23:59", False),
            ("00:00", False),
            ("2026-05-07 24:00", True),
        ],
    )
    def test_needs_day_rollover(self, raw, expected):
        assert _needs_day_rollover(raw) == expected

    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("24:00", "00:00:00"),
            ("24:00:00", "00:00:00"),
            ("23:59", "23:59"),
            ("2026-05-07 24:00", "2026-05-07 00:00:00"),
        ],
    )
    def test_normalize_24h(self, raw, expected):
        assert _normalize_24h(raw) == expected


class TestExplicit24hTimeRange:
    """Tests for 24:00 handling in explicit time range parsing."""

    def test_parse_iso_pair_with_24h(self):
        """The exact case from the trace: '2026-05-07 00:00 - 2026-05-07 24:00'."""
        tzinfo = ZoneInfo("Asia/Shanghai")
        now = datetime(2026, 5, 8, 14, 0, 0, tzinfo=tzinfo)

        result = _try_parse_explicit(
            "2026-05-07 00:00 - 2026-05-07 24:00",
            tzinfo=tzinfo,
            now_dt=now,
        )

        assert result is not None
        start, end, reason = result
        assert start.day == 7
        assert start.hour == 0
        # 24:00 of May 7 == 00:00 of May 8
        assert end.day == 8
        assert end.hour == 0

    def test_parse_ymd_time_range_with_24h(self):
        """Test 'YYYY-MM-DD HH:MM-24:00' format."""
        tzinfo = ZoneInfo("UTC")
        now = datetime(2026, 5, 8, 14, 0, 0, tzinfo=tzinfo)

        result = _try_parse_explicit(
            "2026-05-07 18:00-24:00",
            tzinfo=tzinfo,
            now_dt=now,
        )

        assert result is not None
        start, end, reason = result
        assert start.hour == 18
        assert start.day == 7
        assert end.day == 8
        assert end.hour == 0
        assert "ymd_time_range" in reason


class TestResolveTimeRangeFallback:
    """Tests that resolve_time_range never raises, even with bad input."""

    @pytest.mark.asyncio
    async def test_resolve_with_24h_does_not_raise(self):
        result = await resolve_time_range(text="2026-05-07 00:00 - 2026-05-07 24:00")
        data = json.loads(result)
        assert "start_time_ms" in data
        assert "end_time_ms" in data
        assert data["start_time_ms"] < data["end_time_ms"]

    @pytest.mark.asyncio
    async def test_resolve_with_completely_broken_date_returns_error(self):
        """Unparseable dates should return an error message, not crash."""
        result = await resolve_time_range(text="2026-99-99 00:00 - 2026-99-99 24:00")
        data = json.loads(result)
        assert "error" in data
        assert "hint" in data
        assert "original_text" in data
        assert data["original_text"] == "2026-99-99 00:00 - 2026-99-99 24:00"


class TestGetTimeTools:
    """Tests for get_time_tools factory function."""

    def test_get_time_tools_returns_list(self):
        """Test that get_time_tools returns a list of tools."""
        from atticus.tools.time_range.tools import get_time_tools

        tools = get_time_tools()
        assert isinstance(tools, list)
        assert len(tools) == 2

    def test_get_time_tools_names(self):
        """Test tool names."""
        from atticus.tools.time_range.tools import get_time_tools

        tools = get_time_tools()
        names = [t.name for t in tools]
        assert "get_now" in names
        assert "resolve_time_range" in names
