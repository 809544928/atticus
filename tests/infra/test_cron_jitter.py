"""Tests for atticus.infra.cron_jitter."""

import pytest

from atticus.infra.cron_jitter import apply_cron_jitter, is_on_the_hour_cron

# ── is_on_the_hour_cron ──────────────────────────────────────────────


@pytest.mark.parametrize(
    "cron",
    [
        "0 0 * * * ?",
        "0 0 9 * * ?",
        "0 0 0 * * ?",
        "0 0 0/2 * * ?",
        "0 0 0/4 * * ?",
        "0 0 9 ? * MON-FRI",
        "0 0 9 ? * MON",
        "0 0 8,12,18 * * ?",
    ],
)
def test_on_the_hour_positive(cron: str):
    assert is_on_the_hour_cron(cron) is True


@pytest.mark.parametrize(
    "cron",
    [
        "0 15 * * * ?",
        "0 30 9 * * ?",
        "0 0/5 * * * ?",
        "0 0/10 * * * ?",
        "0 * * * * ?",
        "",
        "invalid",
        "0 0 9 *",
    ],
)
def test_on_the_hour_negative(cron: str):
    assert is_on_the_hour_cron(cron) is False


# ── apply_cron_jitter direction="after" ──────────────────────────────


def test_jitter_after_minute_range():
    for _ in range(50):
        result = apply_cron_jitter("0 0 9 * * ?", direction="after")
        parts = result.split()
        minute = int(parts[1])
        assert 1 <= minute <= 10
        assert parts[0] == "0"
        assert parts[2] == "9"


def test_jitter_after_wildcard_hour():
    for _ in range(20):
        result = apply_cron_jitter("0 0 * * * ?", direction="after")
        parts = result.split()
        minute = int(parts[1])
        assert 1 <= minute <= 10
        assert parts[2] == "*"


def test_jitter_after_step_hour():
    for _ in range(20):
        result = apply_cron_jitter("0 0 0/2 * * ?", direction="after")
        parts = result.split()
        minute = int(parts[1])
        assert 1 <= minute <= 10
        assert parts[2] == "0/2"


# ── apply_cron_jitter direction="before" ─────────────────────────────


def test_jitter_before_minute_range():
    for _ in range(50):
        result = apply_cron_jitter("0 0 9 * * ?", direction="before")
        parts = result.split()
        minute = int(parts[1])
        assert minute == 0 or 50 <= minute <= 59
        if minute == 0:
            assert parts[2] == "9"
        else:
            assert parts[2] == "8"


def test_jitter_before_midnight_wrap():
    """0 0 0 * * ? (midnight) → hour wraps to 23, or stays 0 if :00."""
    for _ in range(20):
        result = apply_cron_jitter("0 0 0 * * ?", direction="before")
        parts = result.split()
        minute = int(parts[1])
        assert minute == 0 or 50 <= minute <= 59
        if minute == 0:
            assert parts[2] == "0"
        else:
            assert parts[2] == "23"


def test_jitter_before_step_hour_keeps_hour():
    """Step hours (0/2, 0/4) should NOT have hour decremented."""
    for _ in range(20):
        result = apply_cron_jitter("0 0 0/4 * * ?", direction="before")
        parts = result.split()
        minute = int(parts[1])
        assert minute == 0 or 50 <= minute <= 59
        assert parts[2] == "0/4"


def test_jitter_before_wildcard_hour():
    for _ in range(20):
        result = apply_cron_jitter("0 0 * * * ?", direction="before")
        parts = result.split()
        minute = int(parts[1])
        assert minute == 0 or 50 <= minute <= 59
        assert parts[2] == "*"


def test_jitter_before_comma_hours():
    for _ in range(20):
        result = apply_cron_jitter("0 0 8,12,18 * * ?", direction="before")
        parts = result.split()
        minute = int(parts[1])
        assert minute == 0 or 50 <= minute <= 59
        if minute == 0:
            assert parts[2] == "8,12,18"
        else:
            assert parts[2] == "7,11,17"


def test_jitter_before_range_hours():
    for _ in range(20):
        result = apply_cron_jitter("0 0 9-17 * * ?", direction="before")
        parts = result.split()
        minute = int(parts[1])
        assert minute == 0 or 50 <= minute <= 59
        if minute == 0:
            assert parts[2] == "9-17"
        else:
            assert parts[2] == "8-16"


def test_jitter_before_range_hours_wrap():
    """Range 0-5 would become 23-4 after decrement — hour should stay unchanged."""
    for _ in range(20):
        result = apply_cron_jitter("0 0 0-5 * * ?", direction="before")
        parts = result.split()
        minute = int(parts[1])
        assert minute == 0 or 50 <= minute <= 59
        if minute == 0:
            assert parts[2] == "0-5"
        else:
            assert parts[2] == "0-5"  # hour NOT decremented due to wrap


# ── non-on-the-hour passthrough ──────────────────────────────────────


@pytest.mark.parametrize(
    "cron",
    [
        "0 15 9 * * ?",
        "0 0/5 * * * ?",
        "0 * * * * ?",
    ],
)
def test_non_on_the_hour_returns_unchanged(cron: str):
    assert apply_cron_jitter(cron, direction="after") == cron
    assert apply_cron_jitter(cron, direction="before") == cron


# ── preserves trailing fields ────────────────────────────────────────


def test_preserves_dow_and_extra_fields():
    result = apply_cron_jitter("0 0 9 ? * MON-FRI", direction="after")
    parts = result.split()
    assert len(parts) == 6
    assert parts[3] == "?"
    assert parts[4] == "*"
    assert parts[5] == "MON-FRI"
