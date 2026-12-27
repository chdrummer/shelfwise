"""When scheduled builds run: a set time of day (Settings > Schedule), in the container's time zone."""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Optional

from . import db

DEFAULT_TIME = "04:00"
DEFAULT_DAY = 6  # Sunday (Monday is 0)
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def zone() -> tzinfo:
    name = os.environ.get("TZ", "").strip()
    if name:
        try:
            from zoneinfo import ZoneInfo
            return ZoneInfo(name)
        except Exception:
            pass
    return datetime.now().astimezone().tzinfo or timezone.utc


def zone_name() -> str:
    return os.environ.get("TZ", "").strip() or str(datetime.now().astimezone().tzname() or "UTC")


def clean_time(v) -> str:
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(v or ""))
    if not m or int(m[1]) > 23 or int(m[2]) > 59:
        return DEFAULT_TIME
    return f"{int(m[1]):02d}:{m[2]}"


def settings() -> dict:
    day = db.get_setting("build_day")
    try:
        day = int(day) if day is not None else DEFAULT_DAY
    except (TypeError, ValueError):
        day = DEFAULT_DAY
    return {"build_time": clean_time(db.get_setting("build_time") or DEFAULT_TIME),
            "build_day": day if 0 <= day <= 6 else DEFAULT_DAY}


def save(values: dict):
    if "build_time" in values:
        db.set_setting("build_time", clean_time(values["build_time"]))
    if "build_day" in values:
        try:
            d = int(values["build_day"])
            if 0 <= d <= 6:
                db.set_setting("build_day", str(d))
        except (TypeError, ValueError):
            pass


def _at(day, hhmm: str, tz) -> datetime:
    h, m = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=tz)


def last_slot(schedule: str, now: Optional[float] = None, s: Optional[dict] = None) -> Optional[float]:
    """The most recent time (epoch seconds) this schedule was meant to run, or None for manual."""
    s = s or settings()
    tz = zone()
    t = datetime.fromtimestamp(now if now is not None else datetime.now().timestamp(), tz)
    if schedule == "daily":
        slot = _at(t.date(), s["build_time"], tz)
        if slot > t:
            slot = _at(t.date() - timedelta(days=1), s["build_time"], tz)
    elif schedule == "weekly":
        back = (t.weekday() - s["build_day"]) % 7
        slot = _at(t.date() - timedelta(days=back), s["build_time"], tz)
        if slot > t:
            slot = _at(slot.date() - timedelta(days=7), s["build_time"], tz)
    elif schedule == "6h":
        base = _at(t.date(), s["build_time"], tz)
        slots = [base + timedelta(hours=6 * k) for k in range(-4, 4)]
        slot = max(x for x in slots if x <= t)
    else:
        return None
    return slot.timestamp()


def next_slot(schedule: str, now: Optional[float] = None) -> Optional[float]:
    s = settings()
    tz = zone()
    t = datetime.fromtimestamp(now if now is not None else datetime.now().timestamp(), tz)
    if schedule == "daily":
        slot = _at(t.date(), s["build_time"], tz)
        return (slot if slot > t else _at(t.date() + timedelta(days=1), s["build_time"], tz)).timestamp()
    if schedule == "weekly":
        ahead = (s["build_day"] - t.weekday()) % 7
        slot = _at(t.date() + timedelta(days=ahead), s["build_time"], tz)
        return (slot if slot > t else _at(slot.date() + timedelta(days=7), s["build_time"], tz)).timestamp()
    if schedule == "6h":
        base = _at(t.date(), s["build_time"], tz)
        return min(x for x in (base + timedelta(hours=6 * k) for k in range(-4, 6)) if x > t).timestamp()
    return None


def describe(now: Optional[float] = None) -> dict:
    """What Settings shows: the saved time and the container's clock."""
    tz = zone()
    t = datetime.fromtimestamp(now if now is not None else datetime.now().timestamp(), tz)
    nd = datetime.fromtimestamp(next_slot("daily", now), tz)
    nw = datetime.fromtimestamp(next_slot("weekly", now), tz)
    return {**settings(), "days": DAYS, "time_zone": zone_name(),
            "server_time": t.isoformat(timespec="minutes"),
            "next_daily": nd.isoformat(timespec="minutes"), "next_weekly": nw.isoformat(timespec="minutes")}
