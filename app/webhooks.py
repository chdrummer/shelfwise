"""Rebuild collections when Radarr or Sonarr imports something.

Radarr/Sonarr call /api/webhook/<token> ("Connect" -> Webhook). Shelfwise waits a moment for
Plex to pick the file up, finds the title in Plex, and rebuilds only the collections that
should now include it. If Plex hasn't added it yet, it tries again a few times.
Upgrades (a better file for something already there) are skipped: the title is in Plex already.
A new episode of a show skips the collections that have the show, except the ones about time.
"""
from __future__ import annotations

import logging
import secrets
import threading
import time
from typing import Callable, Optional

from . import db, rules, seasons

log = logging.getLogger("shelfwise")

FIRST_WAIT = 60                    # seconds before the first look in Plex
RETRY_AFTER = (120, 420, 1200)     # then 2, 7 and 20 more minutes
LOG_SIZE = 25
IMPORT_EVENTS = {"download", "moviefileimported", "episodefileimported"}
AIRING_LISTS = {"on_the_air", "airing_today"}  # TMDB lists that move along with new episodes

_lock = threading.Lock()
_pending: list[dict] = []
_wake = threading.Event()
_thread: Optional[threading.Thread] = None
_backend_fn: Optional[Callable] = None


def token() -> str:
    t = db.get_setting("webhook_token")
    if not t:
        t = secrets.token_urlsafe(18)
        db.set_setting("webhook_token", t)
    return t


def new_token() -> str:
    db.set_setting("webhook_token", None)
    return token()


def check(t: str) -> bool:
    return bool(t) and secrets.compare_digest(str(t), token())


def history() -> list:
    return db.get_setting("webhook_log") or []


def _log(entry: dict):
    with _lock:
        items = [dict(entry, at=time.time())] + (db.get_setting("webhook_log") or [])
        db.set_setting("webhook_log", items[:LOG_SIZE])


def parse(payload: dict) -> Optional[dict]:
    """Pull the useful bits out of a Radarr or Sonarr webhook. None for events we ignore."""
    if not isinstance(payload, dict):
        return None
    event = str(payload.get("eventType") or "")
    if event.lower() == "test":
        return {"test": True, "app": "Sonarr" if "series" in payload else "Radarr"}
    if event.lower() not in IMPORT_EVENTS:
        return None
    if isinstance(payload.get("movie"), dict):
        m = payload["movie"]
        ids = {"tmdb": m.get("tmdbId"), "imdb": m.get("imdbId")}
        kind, title, year, app = "movie", m.get("title"), m.get("year"), "Radarr"
    elif isinstance(payload.get("series"), dict):
        m = payload["series"]
        ids = {"tvdb": m.get("tvdbId"), "imdb": m.get("imdbId"), "tmdb": m.get("tmdbId")}
        kind, title, year, app = "show", m.get("title"), m.get("year"), "Sonarr"
    else:
        return None
    ids = {k: str(v) for k, v in ids.items() if v not in (None, "", 0, "0")}
    if not ids:
        return None
    return {"kind": kind, "ids": ids, "title": title or "?", "year": year, "app": app,
            "upgrade": bool(payload.get("isUpgrade"))}


def receive(payload: dict) -> dict:
    info = parse(payload)
    if info is None:
        return {"ok": True, "queued": False, "note": "Ignored (not an import)."}
    if info.get("test"):
        _log({"app": info["app"], "title": "Test from " + info["app"], "result": "Connected"})
        return {"ok": True, "queued": False, "note": "Test received."}
    if info["upgrade"]:
        log.info("%s upgraded the file of '%s'; nothing to rebuild", info["app"], info["title"])
        return {"ok": True, "queued": False, "note": "Ignored (an upgrade of a file that was already there)."}
    now = time.time()
    with _lock:
        # the same title imported twice (several episodes) is handled once
        for p in _pending:
            if p["kind"] == info["kind"] and set(p["ids"].items()) & set(info["ids"].items()):
                p["due"] = max(p["due"], now + FIRST_WAIT)
                break
        else:
            _pending.append({**info, "received": now, "due": now + FIRST_WAIT, "tries": 0})
    _wake.set()
    return {"ok": True, "queued": True}


def _find(backend, kind: str, ids: dict):
    """Look for the title in Plex. Returns [(library key, item key)]."""
    found = []
    for lib in backend.libraries():
        if lib.type != kind:
            continue
        try:
            backend.all_items(lib.key, fresh=True)  # a quick check for new items
            idx = backend.id_index(lib.key)
        except Exception as e:
            log.info("Webhook: couldn't read library %s: %s", lib.title, e)
            continue
        for k in ("tmdb", "imdb", "tvdb"):
            it = idx.get(f"{k}:{ids[k]}") if ids.get(k) else None
            if it:
                found.append((str(lib.key), it.key))
                break
    return found


def _item(backend, lib_key: str, item_key: str):
    for it in backend.all_items(lib_key):
        if it.key == item_key:
            return it
    return None


def about_time(rule: dict) -> bool:
    """Recently added, on the air…: a new episode can matter even if the show is in it already."""
    if rule.get("sort") == "added_desc":
        return True
    srcs = rule.get("sources") or []
    if any(f.get("added_within_days") for f in [rule.get("filters") or {}] + [s.get("filters") or {} for s in srcs]):
        return True
    return any(s.get("type") == "tmdb" and s.get("list") in AIRING_LISTS for s in srcs)


def _has_it(backend, rule: dict, item_key: str) -> bool:
    """Is it in the collection in Plex right now?"""
    try:
        return item_key in (backend.collection_keys(str(rule["library"]), rule["name"]) or [])
    except Exception:
        return False  # not sure, so check the rule properly


def affected(backend, lib_key: str, item_key: str) -> tuple[list[int], int]:
    """(collections in this library to rebuild for the item, how many were left alone because the
    show is in them already). A new show isn't in any yet, so it still reaches all of its collections."""
    settings = rules.settings_dict()
    item = _item(backend, lib_key, item_key)
    lib = backend.library(lib_key)
    is_show = lib is not None and lib.type == "show"
    out, already = [], 0
    for row in db.list_collections():
        r = row["rule"]
        if str(r.get("library")) != lib_key or r.get("draft") or not r.get("enabled", True):
            continue
        season = r.get("season") or {}
        if season.get("enabled") and not seasons.in_season(season):
            continue
        srcs = r.get("sources") or []
        if srcs and all(x.get("type") == "plex" for x in srcs):
            # library filters only: a quick check in memory before asking Plex
            from .media import matches
            if item is not None and not any(matches(item, x.get("filters") or {}) for x in srcs):
                continue
        if is_show and not about_time(r) and _has_it(backend, r, item_key):
            already += 1
            continue
        try:
            res = rules.resolve(r, backend, settings)
        except Exception:
            continue
        if any(i.key == item_key for i in res.items):
            out.append(row["id"])
    return out, already


def process_due(backend, now: Optional[float] = None) -> int:
    """Handle every pending import whose time has come. Returns how many were handled."""
    now = now or time.time()
    with _lock:
        due = [p for p in _pending if p["due"] <= now]
    handled = 0
    for p in due:
        found = _find(backend, p["kind"], p["ids"])
        if not found:
            p["tries"] += 1
            if p["tries"] > len(RETRY_AFTER):
                with _lock:
                    _pending.remove(p)
                _log({"app": p["app"], "title": p["title"], "year": p["year"],
                      "result": "Plex never showed it, so nothing was rebuilt"})
            else:
                p["due"] = now + RETRY_AFTER[p["tries"] - 1]
            continue
        with _lock:
            _pending.remove(p)
        cids: list = []
        already = 0
        for lib_key, item_key in found:
            more, had = affected(backend, lib_key, item_key)
            cids += [c for c in more if c not in cids]
            already += had
        if cids:
            # Don't send missing titles here: each one that arrived would trigger the next batch,
            # and the "at most, per build" limit would mean nothing.
            results = rules.run_many(cids, backend, send_missing=False)
            names = [(db.get_collection(c) or {}).get("rule", {}).get("name", f"#{c}") for c in cids]
            errors = sum(1 for r in results if r.get("status") == "error")
            _log({"app": p["app"], "title": p["title"], "year": p["year"],
                  "result": "Rebuilt " + ", ".join(names[:6]) + (f" and {len(names) - 6} more" if len(names) > 6 else "")
                            + (f" ({errors} failed)" if errors else ""), "collections": cids})
        else:
            _log({"app": p["app"], "title": p["title"], "year": p["year"],
                  "result": "New episode; the show's collections already have it" if already
                            else "In Plex; no collection includes it"})
        handled += 1
    return handled


def pending() -> list:
    with _lock:
        return [{"title": p["title"], "app": p["app"], "due": p["due"], "tries": p["tries"]} for p in _pending]


def _loop():
    while True:
        with _lock:
            nxt = min((p["due"] for p in _pending), default=None)
        timeout = None if nxt is None else max(1.0, nxt - time.time())
        _wake.wait(timeout)
        _wake.clear()
        b = _backend_fn() if _backend_fn else None
        if b is None:
            continue
        try:
            process_due(b)
        except Exception as e:
            log.warning("Webhook processing failed: %s", e)


def start(backend_fn: Callable):
    global _thread, _backend_fn
    _backend_fn = backend_fn
    if _thread is None:
        _thread = threading.Thread(target=_loop, daemon=True, name="webhooks")
        _thread.start()
