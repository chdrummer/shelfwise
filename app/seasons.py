"""Seasonal collections: only live (and pinned to Home) during part of the year."""
from __future__ import annotations

import datetime as dt
import re
from typing import Optional

OUTSIDE = {
    "hide": "Hide it from Home screens",
    "delete": "Remove it from Plex (it comes back next season)",
    "keep": "Leave it as it is",
}

PRESETS = [
    {"id": "valentines", "name": "Valentine's Day", "start": "02-01", "end": "02-14", "keyword": "valentine's day"},
    {"id": "stpatricks", "name": "St. Patrick's Day", "start": "03-01", "end": "03-17", "keyword": "st. patrick's day"},
    {"id": "summer", "name": "Summer", "start": "06-01", "end": "08-31", "keyword": "summer"},
    {"id": "july4", "name": "Fourth of July", "start": "06-28", "end": "07-07", "keyword": "independence day"},
    {"id": "halloween", "name": "Halloween", "start": "10-01", "end": "10-31", "keyword": "halloween"},
    {"id": "thanksgiving", "name": "Thanksgiving", "start": "11-01", "end": "11-30", "keyword": "thanksgiving"},
    {"id": "christmas", "name": "Christmas", "start": "12-01", "end": "12-31", "keyword": "christmas"},
    {"id": "newyear", "name": "New Year's", "start": "12-26", "end": "01-05", "keyword": "new year's eve"},
]

_MMDD = re.compile(r"^(\d{1,2})-(\d{1,2})$")


def parse_mmdd(v: str) -> Optional[tuple]:
    m = _MMDD.match(str(v or "").strip())
    if not m:
        return None
    mo, d = int(m.group(1)), int(m.group(2))
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return None
    return mo, d


def normalize(season: Optional[dict]) -> dict:
    s = season or {}
    out = {"enabled": bool(s.get("enabled"))}
    start, end = parse_mmdd(s.get("start")), parse_mmdd(s.get("end"))
    if out["enabled"] and (not start or not end):
        from .rules import RuleError
        raise RuleError("Pick the dates for the season (month and day for start and end).")
    if start and end:
        out["start"] = f"{start[0]:02d}-{start[1]:02d}"
        out["end"] = f"{end[0]:02d}-{end[1]:02d}"
    out["outside"] = s.get("outside") if s.get("outside") in OUTSIDE else "hide"
    out["pin"] = bool(s.get("pin", True))
    if s.get("pin_to") in ("me", "friends"):  # chosen on the Home screen page; without it, everyone's
        out["pin_to"] = s["pin_to"]
    return out


def in_season(season: dict, today: Optional[dt.date] = None) -> bool:
    """True when the rule has no season, or today falls in it (ranges may wrap past New Year)."""
    if not season or not season.get("enabled"):
        return True
    today = today or dt.date.today()
    start, end = parse_mmdd(season.get("start")), parse_mmdd(season.get("end"))
    if not start or not end:
        return True
    t = (today.month, today.day)
    if start <= end:
        return start <= t <= end
    return t >= start or t <= end  # wraps, e.g. Dec 26 – Jan 5


def next_start(season: dict, today: Optional[dt.date] = None) -> Optional[dt.date]:
    start = parse_mmdd(season.get("start"))
    if not start:
        return None
    today = today or dt.date.today()
    for year in (today.year, today.year + 1):
        try:
            d = dt.date(year, *start)
        except ValueError:  # Feb 29
            d = dt.date(year, start[0], 28)
        if d > today:
            return d
    return None


def describe(season: dict) -> str:
    def fmt(v):
        mo, d = parse_mmdd(v)
        return dt.date(2001, mo, min(d, 28 if mo == 2 else d)).strftime("%b ") + str(d)
    return f"{fmt(season['start'])} – {fmt(season['end'])}"


def from_kometa_schedule(value) -> tuple[Optional[dict], Optional[str], list]:
    """Kometa `schedule:` → (season, schedule, notes)."""
    notes = []
    text = str(value or "").strip().lower()
    ranges = re.findall(r"range\((\d{1,2})/(\d{1,2})-(\d{1,2})/(\d{1,2})\)", text)
    season = None
    if ranges:
        a, b, c, d = ranges[0]
        season = {"enabled": True, "start": f"{int(a):02d}-{int(b):02d}", "end": f"{int(c):02d}-{int(d):02d}",
                  "outside": "keep", "pin": False}
        if len(ranges) > 1:
            notes.append("Only the first date range of the schedule was used.")
    schedule = None
    if "weekly" in text or "monthly" in text:
        schedule = "weekly"
    elif "daily" in text or "hourly" in text:
        schedule = "daily"
    elif "never" in text:
        schedule = "manual"
    if not season and not schedule and text:
        notes.append(f"Schedule '{value}' isn't supported; rebuilds daily instead.")
    return season, schedule, notes
