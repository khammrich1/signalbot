"""Automatic pacing: turn "N messages per day over H hours" into delays and breaks.

The user types two numbers. The app spreads the messages evenly over the window, adds +/-25% random
jitter to every gap (so it never looks like a timer), and takes a longer break every 15-20 messages,
all inside the window. A hard safety floor keeps the gap between two messages at 90 seconds or more,
whatever numbers are typed. If the numbers can't fit without breaking that floor, the message count is
lowered (clamped) to what fits, and the plan says so in `warning`.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

MIN_GAP_SECONDS = 90            # never less than this between two messages (automatic mode)
JITTER = 0.25                   # each gap is the average +/- 25%
BREAK_FACTOR = 3.0              # a break is about 3 normal gaps long (also +/- 25%)
MIN_WINDOW_HOURS, MAX_WINDOW_HOURS, DEFAULT_WINDOW_HOURS = 1, 24, 8   # v1.1.4: up to 24 hours (was 16)
MIN_AVG_GAP = MIN_GAP_SECONDS / (1 - JITTER)     # 120 s: the slowest-jitter gap is then still >= 90 s


def clamp_window(hours) -> int:
    try:
        h = int(round(float(hours)))
    except (TypeError, ValueError):
        h = DEFAULT_WINDOW_HOURS
    return max(MIN_WINDOW_HOURS, min(MAX_WINDOW_HOURS, h))


def batch_size(n: int) -> int:
    """Messages between longer breaks: 20 for bigger runs, 15 for smaller ones."""
    return 20 if n >= 40 else 15


def breaks_for(n: int) -> int:
    return max(0, (n - 1) // batch_size(n)) if n > 1 else 0


def avg_gap_for(n: int, window_hours: float) -> float:
    """Average gap so n messages (with their breaks) fill the window exactly."""
    if n <= 1:
        return float(window_hours) * 3600.0
    k = breaks_for(n)
    return float(window_hours) * 3600.0 / ((n - 1 - k) + k * BREAK_FACTOR)


def max_messages_for(window_hours: float) -> int:
    """Most messages that fit in the window without going under the safety floor."""
    n = 1
    while avg_gap_for(n + 1, window_hours) >= MIN_AVG_GAP and n < 5000:
        n += 1
    return n


def _half_up(x: float) -> int:
    return int(math.floor(x + 0.5))


def _fmt_range(lo: float, hi: float) -> str:
    """'9–15 min' for slow pacing, '90–151 s' when the gaps are short."""
    if lo < 150:
        return f"{_half_up(lo)}–{_half_up(hi)} s"
    return f"{_half_up(lo / 60)}–{_half_up(hi / 60)} min"


def fmt_hours(seconds: float) -> str:
    s = int(round(seconds))
    if s < 60:
        return "under a minute"
    m = int(round(s / 60))
    if m < 60:
        return f"{m} min"
    h, m = divmod(m, 60)
    return f"{h} hr" + (f" {m} min" if m else "")


@dataclass(frozen=True)
class AutoPlan:
    requested: int          # what the user typed
    count: int              # what will really be sent per day (<= requested)
    window_hours: int
    avg_gap: float          # seconds
    min_delay: int          # seconds, jitter range for each gap (min is never below MIN_GAP_SECONDS)
    max_delay: int
    rest_every: int         # 0 = no longer breaks needed
    rest_min: int           # seconds
    rest_max: int
    total_seconds: float    # expected time for `count` messages
    clamped: bool
    warning: str

    def readout(self) -> str:
        """Plain-words summary shown under the inputs in Settings."""
        if self.count <= 1:
            return "1 message a day: sent right away, no waiting."
        gap = f"About 1 message every {_fmt_range(self.min_delay, self.max_delay)}"
        brk = f"break every {self.rest_every}" if self.rest_every else "no longer breaks needed"
        return f"{gap}, {brk}, done in ~{fmt_hours(self.total_seconds)}"


def plan(count, window_hours=DEFAULT_WINDOW_HOURS) -> AutoPlan:
    """Work out delays and breaks for `count` messages spread over `window_hours`."""
    window = clamp_window(window_hours)
    try:
        requested = max(1, int(count))
    except (TypeError, ValueError):
        requested = 1
    n = requested
    while n > 1 and avg_gap_for(n, window) < MIN_AVG_GAP:
        n -= 1
    clamped = n < requested
    warning = ""
    if clamped:
        warning = (f"{requested} messages can't fit in {window} hr without going under the "
                   f"{MIN_GAP_SECONDS}-second safety floor between messages. Lowered to {n} per day. "
                   f"Use a longer window to send more.")
    g = avg_gap_for(n, window)
    k = breaks_for(n)
    lo = max(MIN_GAP_SECONDS, int(math.floor(g * (1 - JITTER) + 0.5)))
    hi = max(lo, int(math.ceil(g * (1 + JITTER))))
    r = g * BREAK_FACTOR
    total = 0.0 if n <= 1 else (n - 1 - k) * g + k * r
    return AutoPlan(requested=requested, count=n, window_hours=window, avg_gap=g, min_delay=lo, max_delay=hi,
                    rest_every=batch_size(n) if k else 0,
                    rest_min=int(round(r * (1 - JITTER))) if k else 0,
                    rest_max=int(round(r * (1 + JITTER))) if k else 0,
                    total_seconds=total, clamped=clamped, warning=warning)
