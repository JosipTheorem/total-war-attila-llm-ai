"""Recognize when an AI app has run out of usage and read when it comes back."""

from __future__ import annotations

from datetime import datetime, timedelta
import re

_LIMIT = re.compile(
    r"(?:hit|reached|exceeded) (?:your|the)\b[^.\n]{0,40}\blimit|\bquota (?:is )?(?:reached|exceeded)|\busage limit"
    r"|\b(?:hour|session|daily|weekly|opus|sonnet|haiku|fable) limit reached|\bout of (?:extra )?usage",
    re.IGNORECASE,
)
_ONE_MODEL = re.compile(r"\b(opus|sonnet|haiku|fable)\b[^.\n]{0,12}\blimit", re.IGNORECASE)
_DURATION = re.compile(r"\bin ((?:\d+ ?(?:days?|d|hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)[ ,]*(?:and )?)+)", re.IGNORECASE)
_RESET = re.compile(r"\b(?:resets|try again)\b(?: at| after| on)?\s*([^\n]{0,60})", re.IGNORECASE)
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_DATE = re.compile(
    rf"\b(?:({'|'.join(_MONTHS)})[a-z]*\.? (\d{{1,2}})(?:st|nd|rd|th)?|(\d{{1,2}}) ({'|'.join(_MONTHS)})[a-z]*)(?:,? (\d{{4}}))?",
    re.IGNORECASE,
)
_CLOCK = re.compile(r"\b(\d{1,2})(?::(\d{2}))? ?(am|pm)\b|\b(\d{1,2}):(\d{2})\b", re.IGNORECASE)
_LONGEST_WAIT = timedelta(days=8)


def is_usage_limit(message: str) -> bool:
    """True for a used-up plan. A plain 429 is not one: it can pass within seconds."""
    return bool(_LIMIT.search(message.replace("\u2019", "'")))


def limited_model(message: str) -> str | None:
    """The model family when only that one is used up (e.g. "opus"), else None: the whole account is."""
    found = _ONE_MODEL.search(message)
    return found.group(1).lower() if found else None


def reset_time(message: str, now: datetime) -> datetime | None:
    """Local time at which the app says it works again, or None when it does not say.

    Known texts: Claude "resets 12:40pm (Europe/Zagreb)", Codex "try again at Jul 10th, 2026 2:02 PM" and
    "try again in 5 days 23 hours 16 minutes", Antigravity "Resets in 53h16m34s".
    """
    duration = _DURATION.search(message)
    if duration:
        units = {"d": 86400, "h": 3600, "m": 60, "s": 1}
        seconds = sum(int(n) * units[u.lower()] for n, u in re.findall(r"(\d+) ?([dhms])", duration.group(1), re.IGNORECASE))
        when = now + timedelta(seconds=seconds)
        return when if when - now <= _LONGEST_WAIT else None
    reset = _RESET.search(message)
    if not reset:
        return None
    text = reset.group(1)
    date, clock = _DATE.search(text), _CLOCK.search(_DATE.sub(" ", text))
    if not date and not clock:
        return None
    hour = minute = 0
    if clock:
        hour, minute = int(clock.group(1) or clock.group(4)), int(clock.group(2) or clock.group(5) or 0)
        if clock.group(3):
            hour = hour % 12 + (12 if clock.group(3).lower() == "pm" else 0)
    try:
        when = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if date:
            month, day = date.group(1) or date.group(4), int(date.group(2) or date.group(3))
            when = when.replace(year=int(date.group(5) or now.year), month=_MONTHS.index(month.lower()) + 1, day=day)
            if not date.group(5) and now - when > timedelta(days=1):
                when = when.replace(year=now.year + 1)
        elif when < now - timedelta(minutes=10):
            when += timedelta(days=1)
    except ValueError:
        return None
    return when if when - now <= _LONGEST_WAIT else None
