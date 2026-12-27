"""Automatic franchise collections: one per TMDB collection you own enough movies from.

Each franchise becomes an ordinary Shelfwise collection (a TMDB "collection" source) marked
with rule["auto"] = {"kind": "franchise", "id": <tmdb collection id>}. A scan looks up which
franchise each movie belongs to (once per movie, remembered on disk), then adds collections for
franchises that reach the minimum. Deleting one keeps it from coming back.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

import httpx

from . import config, db, rules
from .media import SORTS
from .sources import external

log = logging.getLogger("shelfwise")

DEFAULTS = {"enabled": False, "min_items": 2, "remove_prefix": "", "remove_suffix": "Collection",
            "build": True, "poster": "tmdb", "sort": "release_asc", "schedule": "weekly", "exclude": []}
RESCAN_EVERY = 7 * 86400
RECHECK_NONE_AFTER = 90 * 86400   # movies with no franchise are looked at again now and then
WORKERS = 6

_lock = threading.Lock()
_job: dict = {"running": False}


# ---- settings (per library) -------------------------------------------------------------

def settings(lib_key: str) -> dict:
    all_ = db.get_setting("franchises") or {}
    return {**DEFAULTS, **(all_.get(str(lib_key)) or {})}


def save_settings(lib_key: str, values: dict) -> dict:
    cur = settings(lib_key)
    for k in ("enabled", "build"):
        if k in values:
            cur[k] = bool(values[k])
    if "min_items" in values:
        cur["min_items"] = max(1, min(int(values["min_items"] or 2), 20))
    for k in ("remove_prefix", "remove_suffix"):
        if k in values:
            cur[k] = str(values[k] or "").strip()[:40]
    if values.get("poster") in ("tmdb", "mediux", "mosaic", "title", "none"):
        cur["poster"] = values["poster"]
    if values.get("sort") in SORTS:
        cur["sort"] = values["sort"]
    if values.get("schedule") in rules.SCHEDULES:
        cur["schedule"] = values["schedule"]
    all_ = db.get_setting("franchises") or {}
    all_[str(lib_key)] = cur
    db.set_setting("franchises", all_)
    return cur


def _exclude(lib_key: str, fid: str):
    all_ = db.get_setting("franchises") or {}
    cur = {**DEFAULTS, **(all_.get(str(lib_key)) or {})}
    if str(fid) not in cur["exclude"]:
        cur["exclude"] = cur["exclude"] + [str(fid)]
    all_[str(lib_key)] = cur
    db.set_setting("franchises", all_)


def unexclude(lib_key: str, fid: str):
    all_ = db.get_setting("franchises") or {}
    cur = {**DEFAULTS, **(all_.get(str(lib_key)) or {})}
    cur["exclude"] = [x for x in cur["exclude"] if x != str(fid)]
    all_[str(lib_key)] = cur
    db.set_setting("franchises", all_)


def forgot(rule: dict):
    """Called when a collection is deleted: an automatic franchise stays gone."""
    auto = rule.get("auto") or {}
    if auto.get("kind") == "franchise":
        _exclude(rule.get("library"), auto.get("id"))


def clean_name(name: str, s: dict) -> str:
    out = (name or "").strip()
    pre, suf = s.get("remove_prefix") or "", s.get("remove_suffix") or ""
    if pre and out.lower().startswith(pre.lower() + " ") and len(out) > len(pre) + 1:
        out = out[len(pre):].strip()
    if suf and out.lower().endswith(" " + suf.lower()) and len(out) > len(suf) + 1:
        out = out[: -len(suf)].strip()
    return out or name


# ---- movie -> franchise lookups, remembered on disk ---------------------------------------

_memo: Optional[dict] = None


def _path():
    return config.CONFIG_DIR / "cache" / "tmdb_franchises.json"


def _load() -> dict:
    global _memo
    if _memo is None:
        try:
            _memo = json.loads(_path().read_text())
        except (OSError, ValueError):
            _memo = {}
    return _memo


def _save():
    try:
        p = _path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(_memo or {}, separators=(",", ":")))
        os.replace(tmp, p)
    except OSError:
        pass


def lookup(tmdb_ids: list[str], key: str, progress=None, client: Optional[httpx.Client] = None) -> dict:
    """tmdb movie id -> [franchise id or None, franchise name]. Only unknown movies hit TMDB."""
    memo = _load()
    now = time.time()
    todo = [m for m in tmdb_ids
            if m not in memo or (memo[m][0] is None and now - memo[m][2] > RECHECK_NONE_AFTER)]
    if todo:
        own = client is None
        c = client or external._tmdb_client(key)
        done = [0]

        def one(mid):
            for attempt in range(3):
                try:
                    r = c.get(f"/movie/{mid}")
                except httpx.HTTPError:
                    time.sleep(1 + attempt)
                    continue
                if r.status_code == 429:
                    time.sleep(2 + attempt * 2)
                    continue
                if r.status_code == 401:
                    raise external.SourceError("TMDB rejected the API key. Check it in Settings.")
                if r.status_code == 404:
                    return mid, [None, None, now]
                if r.status_code >= 400:
                    return mid, None
                col = r.json().get("belongs_to_collection") or {}
                return mid, [str(col["id"]) if col.get("id") else None, col.get("name"), now]
            return mid, None

        try:
            with ThreadPoolExecutor(max_workers=WORKERS) as pool:
                for i, (mid, val) in enumerate(pool.map(one, todo), 1):
                    if val is not None:
                        memo[mid] = val
                    done[0] = i
                    if progress and (i % 25 == 0 or i == len(todo)):
                        progress(i, len(todo))
                    if i % 500 == 0:
                        _save()
        finally:
            if own:
                c.close()
            _save()
    return {m: memo.get(m, [None, None, 0]) for m in tmdb_ids}


# ---- the scan -------------------------------------------------------------------------------

def found(backend, lib_key: str, progress=None) -> list[dict]:
    """Franchises in this library with how many of their movies you own, biggest first."""
    key = rules.settings_dict().get("tmdb_key") or ""
    if not key and not backend.demo:
        raise external.SourceError("Franchise collections need a TMDB API key (Settings → List services).")
    items = [i for i in backend.all_items(lib_key) if i.tmdb]
    if backend.demo:
        mapping = _demo_mapping(items)
    else:
        mapping = lookup(sorted({i.tmdb for i in items}), key, progress)
    groups: dict = {}
    for it in items:
        fid, name = (mapping.get(it.tmdb) or [None, None])[:2]
        if fid:
            g = groups.setdefault(fid, {"id": fid, "name": name or f"Franchise {fid}", "owned": 0, "titles": []})
            g["owned"] += 1
            if len(g["titles"]) < 4:
                g["titles"].append(it.title)
    return sorted(groups.values(), key=lambda g: (-g["owned"], g["name"]))


def _demo_mapping(items) -> dict:
    """The demo library has no real TMDB data: group movies by the first word of their title."""
    out = {}
    for it in items:
        word = (it.title.split() or ["?"])[0]
        out[it.tmdb] = [str(zlib.crc32(word.encode()) % 100000), f"{word} Collection", 0]
    return out


def _mediux_poster(backend, tmdb_collection_id: str) -> dict:
    """The most downloaded MediUX set's poster, or TMDB's artwork when MediUX has none."""
    if backend.demo:
        return {"style": "tmdb"}
    from . import poster_service
    from .sources import mediux
    try:
        sets = mediux.collection_sets(tmdb_collection_id, limit=1, most_downloaded=True)
        if sets:
            pid = poster_service.save_from_url(sets[0]["image"])
            return {"style": "mediux", "upload_id": pid, "mediux_set": sets[0]["id"],
                    "credit": sets[0]["creator"], "source_url": sets[0]["url"]}
    except Exception as e:
        log.info("MediUX poster for franchise %s skipped: %s", tmdb_collection_id, e)
    return {"style": "tmdb"}


def make_rule(lib_key: str, f: dict, s: dict) -> dict:
    return {"name": clean_name(f["name"], s), "library": str(lib_key),
            "sources": [{"type": "tmdb", "list": "collection", "id": f["id"]}],
            "sort": s["sort"], "schedule": s["schedule"], "mode": "sync",
            "poster": {"style": "tmdb" if s["poster"] == "mediux" else s["poster"]} if s["poster"] != "none" else {},
            "draft": not s["build"], "auto": {"kind": "franchise", "id": f["id"]}}


def apply(backend, lib_key: str, progress=None, take_over: bool = False) -> dict:
    """Scan and add collections for new franchises. Returns a summary.

    take_over: also use names that are already in Plex, made by something else. Otherwise those stay drafts."""
    s = settings(lib_key)
    groups = found(backend, lib_key, progress)
    have_ids = set()
    names = set()
    for row in db.list_collections():
        r = row["rule"]
        if str(r.get("library")) != str(lib_key):
            continue
        names.add(r["name"].lower())
        if (r.get("auto") or {}).get("kind") == "franchise":
            have_ids.add(str(r["auto"]["id"]))
    added, skipped = [], []
    excluded = set(map(str, s["exclude"]))
    for f in groups:
        if f["owned"] < s["min_items"] or f["id"] in have_ids or f["id"] in excluded:
            continue
        rule = rules.normalize({**make_rule(lib_key, f, s), "take_over": take_over})
        if rule["name"].lower() in names:
            skipped.append(rule["name"])
            continue
        if s["poster"] == "mediux":
            rule["poster"] = _mediux_poster(backend, f["id"])
        row = db.add_collection(rule)
        names.add(rule["name"].lower())
        added.append(row["id"])
    if added:
        rules.push_sort_titles(rules.place_new_last(lib_key, added), backend)
    held = 0
    if added and s["build"]:
        held = sum(r.get("status") == "held" for r in rules.run_many(added, backend))
    s_all = db.get_setting("franchises") or {}
    cur = {**DEFAULTS, **(s_all.get(str(lib_key)) or {})}
    cur.update(last_scan=time.time(), last_found=sum(1 for f in groups if f["owned"] >= s["min_items"]))
    s_all[str(lib_key)] = cur
    db.set_setting("franchises", s_all)
    return {"added": len(added), "held": held, "skipped": skipped,
            "franchises": sum(1 for f in groups if f["owned"] >= s["min_items"])}


# ---- background job and schedule ---------------------------------------------------------------

def job() -> dict:
    return dict(_job)


def preview(backend, lib_key: str, progress=None) -> dict:
    s = settings(lib_key)
    groups = found(backend, lib_key, progress)
    have = {}
    for row in db.list_collections():
        r = row["rule"]
        if str(r.get("library")) == str(lib_key) and (r.get("auto") or {}).get("kind") == "franchise":
            have[str(r["auto"]["id"])] = row["id"]
    excluded = set(map(str, s["exclude"]))
    rows = []
    for f in groups:
        if f["owned"] < s["min_items"]:
            continue
        rows.append({**f, "display": clean_name(f["name"], s),
                     "state": "made" if f["id"] in have else "excluded" if f["id"] in excluded else "new",
                     "collection_id": have.get(f["id"])})
    return {"franchises": rows, "movies_checked": len([1 for i in backend.all_items(lib_key) if i.tmdb])}


def start_job(backend, lib_key: str, do_apply: bool = True, take_over: bool = False) -> dict:
    with _lock:
        if _job.get("running"):
            return dict(_job)
        _job.clear()
        _job.update(running=True, lib=str(lib_key), done=0, total=0, started=time.time(), result=None, error=None,
                    mode="apply" if do_apply else "preview")

    def progress(i, n):
        _job.update(done=i, total=n)

    def run():
        try:
            _job["result"] = apply(backend, lib_key, progress, take_over) if do_apply else preview(backend, lib_key, progress)
        except Exception as e:
            _job["error"] = external.friendly_error(e)
            log.warning("Franchise scan failed: %s", e)
        finally:
            _job.update(running=False, finished=time.time())
    threading.Thread(target=run, daemon=True, name="franchises").start()
    return dict(_job)


def due(backend) -> list[str]:
    out = []
    for lib_key, s in (db.get_setting("franchises") or {}).items():
        if s.get("enabled") and time.time() - float(s.get("last_scan") or 0) >= RESCAN_EVERY:
            if backend.library(lib_key) is not None:
                out.append(lib_key)
    return out
