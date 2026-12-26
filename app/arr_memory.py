"""Remembers which titles Radarr and Sonarr have had, so ones you delete there aren't sent again.

A title is remembered when Shelfwise sends it, or finds it already there while building a collection
that sends missing titles. If it's remembered but no longer in Radarr/Sonarr, you removed it.
"""
from __future__ import annotations

import logging
import re
import threading
from urllib.parse import unquote

from . import db

log = logging.getLogger("shelfwise.arr")

KEY = "arr_seen"  # {"radarr": [["imdb:tt1", "tmdb:2"], …], "sonarr": […]}
_lock = threading.Lock()


def ids(tmdb=None, imdb=None, tvdb=None) -> set:
    return {f"{k}:{v}" for k, v in (("tmdb", tmdb), ("imdb", imdb), ("tvdb", tvdb)) if v not in (None, "", 0, "0")}


def _read() -> dict:
    data = db.get_setting(KEY)
    return data if isinstance(data, dict) else {}


def _merge(entries: list, new: list) -> list:
    """Add id sets to a list of them, joining ones that are the same title."""
    out = [set(e) for e in entries]
    at = {i: n for n, e in enumerate(out) for i in e}
    for e in new:
        e = set(e)
        if not e:
            continue
        hits = sorted({at[i] for i in e if i in at})
        if not hits:
            out.append(e)
            n = len(out) - 1
        else:
            n = hits[0]
            for h in hits:
                e |= out[h]
                if h != n:
                    out[h] = set()
            out[n] = e
        for i in e:
            at[i] = n
    return [sorted(e) for e in out if e]


def known(service: str) -> set:
    return {i for e in _read().get(service) or [] for i in e}


def count(service: str) -> int:
    return len(_read().get(service) or [])


def remember(service: str, titles: list) -> None:
    if not titles:
        return
    with _lock:
        data = _read()
        old = data.get(service) or []
        new = _merge(old, titles)
        if new != old:
            db.set_setting(KEY, {**data, service: new})


def forget(service: str) -> None:
    with _lock:
        db.set_setting(KEY, {**_read(), service: []})


def restore(data: dict) -> bool:
    """Add what a backup remembers to what's remembered here."""
    done = False
    for service in ("radarr", "sonarr"):
        rows = [[str(i) for i in e if re.fullmatch(r"(tmdb|tvdb):\d+|imdb:tt\d+", str(i))]
                for e in data.get(service) or [] if isinstance(e, list)]
        if any(rows):
            remember(service, rows)
            done = True
    return done


_LOOKUP = re.compile(r"/api/v3/(movie|series)/lookup\S*[?&](?:imdbId=(tt\d+)|tmdbId=(\d+)|term=(tvdb|imdb):(\w+))")
_SENT = re.compile(r'POST \S+/api/v3/(movie|series) "HTTP/\S+ 201')


def learn_from_log() -> int:
    """Once, after updating from a version that didn't remember: read what was sent from the saved log."""
    if db.get_setting("arr_seen_from_log"):
        return 0
    from . import logs
    found: dict = {"radarr": [], "sonarr": []}
    last: dict = {}
    for path in logs.files():
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            if "/api/v3/" not in line:
                continue
            line = unquote(line)
            m = _LOOKUP.search(line)
            if m:
                last[m[1]] = ids(imdb=m[2] or (m[5] if m[4] == "imdb" else None), tmdb=m[3],
                                 tvdb=m[5] if m[4] == "tvdb" else None)
                continue
            m = _SENT.search(line)
            if m:
                found["radarr" if m[1] == "movie" else "sonarr"].append(last.pop(m[1], set()))
            elif "/lookup" in line:
                last.clear()  # looked up by name: the log doesn't say which title
    n = 0
    for service, titles in found.items():
        remember(service, titles)
        n += len(_merge([], titles))
    db.set_setting("arr_seen_from_log", 1)
    if n:
        log.info("Remembered %d titles sent to Radarr/Sonarr before, from the saved log", n)
    return n
