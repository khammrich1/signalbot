"""Conservative pacing: random gaps, periodic long rests, daily caps."""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Optional

from .storage import KIND_ANNOUNCEMENT, Storage


@dataclass
class ThrottlePolicy:
    min_delay: float = 20.0
    max_delay: float = 60.0
    rest_every: int = 25          # after this many sends, take a long rest
    rest_min: float = 300.0
    rest_max: float = 900.0
    daily_cap: int = 150
    max_auto_floodwait: int = 900  # wait automatically for FloodWait up to this, else pause

    def __post_init__(self):
        self.min_delay = max(1.0, float(self.min_delay))
        self.max_delay = max(self.min_delay, float(self.max_delay))
        self.rest_every = max(0, int(self.rest_every))
        self.rest_min = max(0.0, float(self.rest_min))
        self.rest_max = max(self.rest_min, float(self.rest_max))
        self.daily_cap = max(1, int(self.daily_cap))

    @classmethod
    def from_plan(cls, plan, max_auto_floodwait: int = 900) -> "ThrottlePolicy":
        """Policy for automatic pacing (see pacing.py). Gaps are never under the 90 s safety floor."""
        return cls(min_delay=plan.min_delay, max_delay=plan.max_delay,
                   rest_every=plan.rest_every, rest_min=plan.rest_min, rest_max=plan.rest_max,
                   daily_cap=plan.count, max_auto_floodwait=max_auto_floodwait)

    @classmethod
    def from_settings(cls, storage: Storage, kind: str) -> "ThrottlePolicy":
        from . import adaptive, pacing
        p = "announce" if kind == KIND_ANNOUNCEMENT else "invite"
        cap = adaptive.effective_cap(storage, kind)       # your number, or the lower automatic one
        flood = storage.get_int("max_auto_floodwait")
        if storage.get_setting(f"{p}_pacing_mode") == "manual":
            return cls(
                min_delay=storage.get_int(f"{p}_min_delay"),
                max_delay=storage.get_int(f"{p}_max_delay"),
                rest_every=storage.get_int(f"{p}_rest_every"),
                rest_min=storage.get_int(f"{p}_rest_min"),
                rest_max=storage.get_int(f"{p}_rest_max"),
                daily_cap=cap,
                max_auto_floodwait=flood,
            )
        return cls.from_plan(pacing.plan(cap, storage.get_int(f"{p}_window_hours")), flood)


@dataclass
class Throttle:
    policy: ThrottlePolicy
    rng: random.Random = field(default_factory=random.Random)
    sent_in_run: int = 0

    def delay_after_send(self) -> float:
        """Seconds to wait after a successful send (gap, or a long rest every N sends)."""
        self.sent_in_run += 1
        p = self.policy
        if p.rest_every and self.sent_in_run % p.rest_every == 0:
            return self.rng.uniform(p.rest_min, p.rest_max)
        return self.rng.uniform(p.min_delay, p.max_delay)

    def remaining_today(self, sent_today: int) -> int:
        return max(0, self.policy.daily_cap - sent_today)

    def estimate_seconds(self, n: int) -> float:
        """Rough average duration for n sends (ignores daily cap)."""
        if n <= 0:
            return 0.0
        p = self.policy
        avg_gap = (p.min_delay + p.max_delay) / 2
        rests = (n - 1) // p.rest_every if p.rest_every else 0
        avg_rest = (p.rest_min + p.rest_max) / 2
        return (n - 1 - rests) * avg_gap + rests * avg_rest

    def estimate_days(self, n: int, sent_today: int = 0) -> int:
        """How many calendar days (including today) n sends need under the daily cap."""
        if n <= 0:
            return 0
        first = self.remaining_today(sent_today)
        if n <= first:
            return 1
        rest = n - first
        cap = self.policy.daily_cap
        return 1 + (rest + cap - 1) // cap


def human_duration(seconds: Optional[float]) -> str:
    if seconds is None:
        return "?"
    s = int(seconds)
    if s < 60:
        return f"{s}s"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m} min"
    h, m = divmod(m, 60)
    return f"{h} h {m} min"


def approx_duration(seconds: Optional[float]) -> str:
    """Like human_duration but friendlier for estimates: 'less than a minute', '14 min', '1 hr 50 min'."""
    if seconds is None:
        return "?"
    s = int(round(seconds))
    if s < 60:
        return "less than a minute"
    m = int(round(s / 60))
    if m < 60:
        return f"{m} min"
    h, m = divmod(m, 60)
    return f"{h} hr" + (f" {m} min" if m else "")


def _days_word(days: int) -> str:
    return f"~{days} day" + ("s" if days != 1 else "")


def estimate_label(policy: ThrottlePolicy, n: int, sent_today: int = 0, selected_word: str = "selected") -> str:
    """'Estimated send time: ...' for n messages under the current pacing and daily limit."""
    if n <= 0:
        return "Estimated send time: —"
    t = Throttle(policy)
    days = t.estimate_days(n, sent_today)
    left_today = t.remaining_today(sent_today)
    count = f"{n} {selected_word}"
    if days <= 1:
        return f"Estimated send time: ~{approx_duration(t.estimate_seconds(n))} ({count})"
    if left_today <= 0:
        return (f"Estimated send time: today's limit of {policy.daily_cap} is already used, "
                f"{_days_word(days)} total ({count}, {policy.daily_cap}/day limit)")
    today = approx_duration(t.estimate_seconds(left_today))
    return (f"Estimated send time: ~{today} today, {_days_word(days)} total "
            f"({count}, {policy.daily_cap}/day limit)")


def remaining_label(policy: ThrottlePolicy, pending: int, sent_today: int = 0, paused: bool = False,
                    current_wait: float = 0.0) -> str:
    """'Est. time remaining: ...' while sending, for the messages still waiting to go out."""
    if pending <= 0:
        return "Est. time remaining: —"
    t = Throttle(policy)
    left_today = t.remaining_today(sent_today)
    today_n = min(pending, left_today)
    # waits between the remaining sends, plus the wait already in progress
    secs = (t.estimate_seconds(today_n + 1) if today_n else 0.0) + max(0.0, current_wait)
    days = t.estimate_days(pending, sent_today) if left_today > 0 else t.estimate_days(pending, sent_today)
    tail = " (paused)" if paused else ""
    if days <= 1:
        return f"Est. time remaining: ~{approx_duration(secs)}{tail}"
    if today_n <= 0:
        return f"Est. time remaining: continues tomorrow, {_days_word(days)} total{tail}"
    return (f"Est. time remaining: ~{approx_duration(secs)} today, {_days_word(days)} total "
            f"({policy.daily_cap}/day limit){tail}")
