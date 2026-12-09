"""Cron jitter utilities for inspection tasks.

Applies a random ±10-minute offset to on-the-hour Quartz cron expressions
so that tasks don't all fire at :00 and cause LLM concurrency spikes.
"""

import logging
import random

logger = logging.getLogger(__name__)


def is_on_the_hour_cron(cron: str) -> bool:
    """Return True if *cron* is an on-the-hour Quartz expression.

    "On-the-hour" means: seconds field is ``0`` **and** minutes field is ``0``.
    Step/range/wildcard minutes (``0/5``, ``*``, ``15``, ``0,30``) are NOT on-the-hour.
    """
    parts = (cron or "").strip().split()
    if len(parts) < 6:
        return False
    sec, minute = parts[0], parts[1]
    return sec == "0" and minute == "0"


def apply_cron_jitter(cron: str, direction: str = "after") -> str:
    """Apply a random 1–10 minute jitter to an on-the-hour cron.

    Parameters
    ----------
    cron : str
        Quartz cron (6 or 7 fields: sec min hour dom month dow [year]).
    direction : str
        ``"after"``  → shift minutes to 1–10 (e.g. 09:00 → 09:07).
        ``"before"`` → shift minutes to 50–59 (or keep :00) **and** hour −1
                        (e.g. 09:00 → 08:53).  For step-hours like ``0/2``
                        or range hours where decrement would wrap (e.g. 0-5
                        → 23-4), only the minute is shifted (hour unchanged).

    Returns the jittered cron string, or the original if not on-the-hour.
    """
    if not is_on_the_hour_cron(cron):
        return cron

    parts = cron.strip().split()
    hour = parts[2]

    if direction == "after":
        parts[1] = str(random.randint(1, 10))
        return " ".join(parts)

    # direction == "before": range 50~60, where 60 means :00 (no shift)
    rand_min = random.randint(50, 60)
    if rand_min == 60:
        parts[1] = "0"
        return " ".join(parts)

    parts[1] = str(rand_min)

    is_step_hour = "/" in hour
    if is_step_hour:
        return " ".join(parts)

    # Fixed or range hour — subtract 1 with wrap-around
    if hour.isdigit():
        h = int(hour)
        parts[2] = str((h - 1) % 24)
    elif "," in hour:
        nums = [str((int(h.strip()) - 1) % 24) for h in hour.split(",")]
        parts[2] = ",".join(nums)
    elif "-" in hour:
        lo, hi = hour.split("-", 1)
        new_lo = (int(lo) - 1) % 24
        new_hi = (int(hi) - 1) % 24
        if new_lo > new_hi:
            logger.warning(
                "cron_jitter: hour range %s would wrap to %d-%d after before-shift, "
                "skipping hour decrement (only minute shifted)",
                hour,
                new_lo,
                new_hi,
            )
        else:
            parts[2] = f"{new_lo}-{new_hi}"
    # wildcard (*) or ? — leave hour unchanged

    return " ".join(parts)
