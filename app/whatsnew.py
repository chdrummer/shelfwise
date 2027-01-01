"""The "What's new" window after an update.

Release notes come from CHANGELOG.md, shipped inside the image. Each "## X.Y.Z (date)" section
is a version; each "- **Title.** Text" bullet is one item. An optional HTML comment after a
bullet adds a shortcut button in the app and an icon, invisible on GitHub:

    - **Automatic franchises.** One collection per franchise…
      <!-- app: link=#/franchises label="Find your franchises" icon=franchise -->

Which versions have been shown is remembered on the server ("whatsnew_seen"), so the window
appears once per update, whichever browser opens Shelfwise first.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from . import config, db

PATHS = [Path(__file__).resolve().parent.parent / "CHANGELOG.md", Path("/app/CHANGELOG.md")]
HEADING = re.compile(r"^##\s+v?(\d+\.\d+\.\d+)\s*(?:\((.*?)\))?\s*$")
BULLET = re.compile(r"^[-*]\s+(.*)$")
TITLED = re.compile(r"^\*\*(.+?)\*\*\s*(.*)$")
APP_NOTE = re.compile(r"<!--\s*app:(.*?)-->")
ATTR = re.compile(r'(\w+)=(?:"([^"]*)"|(\S+))')
ICONS = {"refresh", "franchise", "poster", "search", "backup", "trakt", "list", "spark", "home", "bell", "stack"}  # as NEWS_ICONS in app.js


def _ver(v: str) -> tuple:
    try:
        return tuple(int(x) for x in v.split("."))
    except (ValueError, AttributeError):
        return ()


def _plain(md: str) -> str:
    """Markdown in a changelog line -> plain text (the app shows text, not HTML)."""
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", md)
    s = s.replace("**", "").replace("`", "")
    return s.strip()


def parse(text: str) -> list[dict]:
    versions: list[dict] = []
    cur: Optional[dict] = None
    for raw in text.splitlines():
        line = raw.rstrip()
        m = HEADING.match(line)
        if m:
            cur = {"version": m.group(1), "date": (m.group(2) or "").strip(), "intro": "", "items": []}
            versions.append(cur)
            continue
        if cur is None or line.startswith("#"):
            if line.startswith("## "):
                cur = None
            continue
        note = APP_NOTE.search(line)
        if note and cur["items"]:
            item = cur["items"][-1]
            for k, q, bare in ATTR.findall(note.group(1)):
                val = q or bare
                if k == "link" and re.fullmatch(r"#/[\w/?=&.-]*", val):
                    item["link"] = val
                elif k == "label":
                    item["label"] = val[:60]
                elif k == "icon" and val in ICONS:
                    item["icon"] = val
                elif k == "text":
                    item["text"] = val[:240]
                elif k == "title":
                    item["title"] = val[:80]
            line = APP_NOTE.sub("", line).strip()
            if not line:
                continue
        b = BULLET.match(line.strip())
        if b:
            body = b.group(1)
            t = TITLED.match(body)
            if t:
                title = _plain(t.group(1)).rstrip(".")
                text_ = _plain(t.group(2))
                # "**Search and sort the Collections page** by name…": the sentence goes on after the bold part
                if text_ and text_[0].islower():
                    title, text_ = _plain(t.group(1) + " " + t.group(2)), ""
            else:
                title, text_ = _plain(body), ""
            # plain bullets (no bold title) are small things: shown as a short "Also" list
            cur["items"].append({"title": title, "text": text_, "icon": "spark"})
        elif line.strip() and not cur["items"] and not cur["intro"]:
            cur["intro"] = _plain(line)
    for v in versions:
        for it in v["items"]:
            it["minor"] = not it["text"]  # a one-liner with no explanation goes in the short "Also" list
    return versions


def changelog() -> list[dict]:
    for p in PATHS:
        try:
            return parse(p.read_text(encoding="utf-8"))
        except OSError:
            continue
    return []


def current() -> Optional[str]:
    v = str(config.VERSION or "")
    return v if re.fullmatch(r"\d+\.\d+\.\d+", v) else None


def released(entry: dict) -> bool:
    return "unreleased" not in entry.get("date", "").lower()


def first_start():
    """At startup: a brand-new install has no news to catch up on. This has to happen before Plex is
    connected; afterwards it looks the same as someone updating from before this window existed."""
    if current() and not db.get_setting("whatsnew_seen") and not db.get_setting("connection") and not db.list_collections():
        mark_seen()


def pending() -> dict:
    """What to show now: versions newer than the last one seen, up to the running one."""
    cur = current()
    if not cur:
        return {"show": False, "current": config.VERSION, "versions": []}
    seen = db.get_setting("whatsnew_seen")
    if not seen:
        # Never recorded. A brand-new install has nothing to announce; someone updating from
        # 0.1.0 (before this window existed) has collections or a Plex connection already.
        if not db.get_setting("connection") and not db.list_collections():
            db.set_setting("whatsnew_seen", cur)
            return {"show": False, "current": cur, "versions": []}
        seen = None
    entries = [e for e in changelog() if released(e) and _ver(e["version"]) <= _ver(cur)]
    if seen:
        entries = [e for e in entries if _ver(e["version"]) > _ver(seen)]
    else:
        entries = entries[:1]  # updating from before this window: just the newest notes
    entries = entries[:6]
    return {"show": bool(entries), "current": cur, "versions": entries}


def recent(n: int = 3) -> dict:
    """For "What's new" in Settings: the latest notes, whatever was seen."""
    cur = current()
    entries = changelog()
    if cur:
        entries = [e for e in entries if released(e) and _ver(e["version"]) <= _ver(cur)]
    return {"show": bool(entries), "current": cur or config.VERSION, "versions": entries[:n]}


def mark_seen():
    cur = current()
    if cur:
        db.set_setting("whatsnew_seen", cur)
