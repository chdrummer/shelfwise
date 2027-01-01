"""Collection rules: validation, resolving to library items, previewing and building."""
from __future__ import annotations

import logging
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Optional

from . import changes, db, originals
from .backend import Backend
from .media import OLD_SORTS, SORTS, Item, clean_filters, matches, sort_items
from .sources import external

log = logging.getLogger("shelfwise.rules")

SCHEDULES = {"manual": None, "6h": 6 * 3600, "daily": 86400, "weekly": 7 * 86400}
SOURCE_TYPES = ("plex", "tmdb", "trakt", "mdblist", "imdb", "letterboxd", "items")

_run_locks: dict = {}         # one build per collection at a time
_run_locks_guard = threading.Lock()
_arr_lock = threading.Lock()  # Radarr/Sonarr adds go one at a time, so shared titles aren't sent twice


def _lock_for(cid: int) -> threading.Lock:
    with _run_locks_guard:
        return _run_locks.setdefault(cid, threading.Lock())


class RuleError(ValueError):
    pass


def normalize(rule: dict) -> dict:
    """Validate a rule and fill defaults. Raises RuleError with a friendly message."""
    r = dict(rule or {})
    r["name"] = str(r.get("name") or "").strip()
    if not r["name"]:
        raise RuleError("Give the collection a name.")
    if not r.get("library"):
        raise RuleError("Pick a library.")
    r["library"] = str(r["library"])
    sources = r.get("sources") or []
    if not sources:
        raise RuleError("Add at least one source.")
    clean = []
    for s in sources:
        s = {k: v for k, v in dict(s).items() if not str(k).startswith("_")}  # drop UI-only keys
        if s.get("type") not in SOURCE_TYPES:
            raise RuleError(f"Unknown source type: {s.get('type')}")
        if s["type"] == "plex":
            s["filters"] = clean_filters(s.get("filters"))
        clean.append(s)
    r["sources"] = clean
    r["filters"] = clean_filters(r.get("filters"))
    r["sort"] = OLD_SORTS.get(r.get("sort"), r.get("sort"))
    if r["sort"] not in SORTS:
        r["sort"] = None
    try:
        r["limit"] = int(r["limit"]) if r.get("limit") not in (None, "", 0, "0") else None
    except (TypeError, ValueError):
        raise RuleError("Limit must be a number.")
    r["mode"] = r.get("mode") if r.get("mode") in ("sync", "append") else "sync"
    r["schedule"] = r.get("schedule") if r.get("schedule") in SCHEDULES else "daily"
    r["enabled"] = bool(r.get("enabled", True))
    r["summary"] = str(r.get("summary") or "").strip()
    r["sort_title"] = str(r.get("sort_title") or "").strip()
    vis = r.get("visibility") or {}
    r["visibility"] = {k: bool(vis[k]) for k in ("library", "home", "shared") if k in vis}
    r["draft"] = bool(r.get("draft", False))
    from . import seasons
    r["season"] = seasons.normalize(r.get("season"))
    a = r.get("arr") or {}
    r["arr"] = {"add_missing": bool(a.get("add_missing"))}
    try:
        r["arr"]["max"] = max(1, min(200, int(a.get("max") or 10)))
    except (TypeError, ValueError):
        r["arr"]["max"] = 10
    for k in ("quality_profile_id", "root_folder"):
        if a.get(k) not in (None, ""):
            r["arr"][k] = a[k]
    if a.get("search") is not None:
        r["arr"]["search"] = bool(a["search"])
    r["collection_mode"] = r.get("collection_mode") if r.get("collection_mode") in (
        "hide", "hide_items", "show_items", "default") else None
    p = r.get("poster") or {}
    r["poster"] = {k: p[k] for k in ("style", "color", "font", "text", "subtitle", "upload_id", "show_title", "source_url", "mediux_set", "credit")
                   if p.get(k) not in (None, "")}
    if not r["poster"].get("style"):
        r["poster"]["style"] = "none"
    auto = r.get("auto")
    if isinstance(auto, dict) and auto.get("kind") and auto.get("id") is not None:
        r["auto"] = {"kind": str(auto["kind"]), "id": str(auto["id"])}  # made by an automatic group
    else:
        r.pop("auto", None)
    here = originals.spot(r)
    if r.get("built_as") != here:  # never built, or renamed since
        r.pop("built_as", None)
    if r.get("take_over") in (True, here):
        r["take_over"] = here
    else:
        r.pop("take_over", None)
    return r


@dataclass
class Resolution:
    items: list = field(default_factory=list)       # list[Item], final order
    missing: list = field(default_factory=list)     # external entries not in the library
    warnings: list = field(default_factory=list)
    sources: list = field(default_factory=list)     # per-source summary
    incomplete: list = field(default_factory=list)  # lists that failed or came back empty


def resolve(rule: dict, backend: Backend, settings: dict, seed: Optional[str] = None) -> Resolution:
    """seed: what a Random sort shuffles with. Builds pass a new one each time; previews use today's."""
    rule = normalize(rule)
    lib = backend.library(rule["library"])
    if lib is None:
        raise RuleError("That library no longer exists on your Plex server.")
    res = Resolution()
    seen: dict = {}
    from . import progress
    for si, s in enumerate(rule["sources"]):
        progress.report(0, "Reading lists", lo=3, hi=28, done=si, total=len(rule["sources"]))
        label = external.describe(s)
        try:
            if s["type"] == "plex":
                found = backend.search(lib.key, s.get("filters", {}))
                missing = []
            elif s["type"] == "items":
                all_by_key = {i.key: i for i in backend.all_items(lib.key)}
                found = [all_by_key[k] for k in s.get("keys", []) if k in all_by_key]
                missing = []
            else:
                if backend.demo:
                    rows = backend.external_sample(lib.key, s)
                else:
                    rows = external.fetch(s, lib.type, settings)
                if not rows:
                    # an outage can look like an empty list, so it never counts as "remove everything"
                    raise external.SourceError(
                        f"The list came back empty (no {'shows' if lib.type == 'show' else 'movies'} on it).")
                idx = backend.id_index(lib.key)
                found, missing = [], []
                for row in rows:
                    hit = None
                    for scheme in ("tmdb", "imdb", "tvdb"):
                        if row.get(scheme) and f"{scheme}:{row[scheme]}" in idx:
                            hit = idx[f"{scheme}:{row[scheme]}"]
                            break
                    if hit:
                        found.append(hit)
                    else:
                        missing.append(row)
            res.sources.append({"label": label, "found": len(found), "missing": len(missing)})
            for it in found:
                seen.setdefault(it.key, it)
            res.missing.extend(missing)
        except Exception as e:
            if not isinstance(e, external.SourceError):  # network trouble etc.
                log.exception("Source failed")
            why = external.friendly_error(e)
            res.incomplete.append(label)
            res.warnings.append(f"{label}: {why}")
            res.sources.append({"label": label, "found": 0, "missing": 0, "error": why})

    if len(rule["sources"]) > 1 and any(s["type"] == "plex" and not s.get("filters") for s in rule["sources"]):
        res.warnings.append("“Your library” has no filters, so every title in the library is included. "
                            "Add a filter to it or remove it.")
    items = list(seen.values())
    if rule["filters"]:
        items = backend.only_networks(lib.key, [i for i in items if matches(i, rule["filters"])], rule["filters"])
    items = sort_items(items, rule["sort"], seed=seed or rule["name"], fresh=seed is not None)
    if rule["limit"]:
        items = items[: rule["limit"]]
    res.items = items
    return res


_memo: dict = {}
_memo_lock = threading.Lock()
MEMO_SECONDS = 45


def resolve_cached(rule: dict, backend: Backend, settings: dict) -> Resolution:
    """Same as resolve(), but reuses a result from the last 45 seconds (the preview and the
    poster preview ask for the same thing at once)."""
    import json
    rule = normalize(rule)
    key = json.dumps({k: rule.get(k) for k in ("library", "sources", "filters", "sort", "limit", "name")},
                     sort_keys=True, default=str) + f"|{id(backend)}"
    now = time.time()
    with _memo_lock:
        for k in [k for k, v in _memo.items() if now - v[0] > MEMO_SECONDS]:
            _memo.pop(k, None)
        hit = _memo.get(key)
        if hit:
            return hit[1]
    res = resolve(rule, backend, settings)
    with _memo_lock:
        _memo[key] = (time.time(), res)
    return res


def preview(rule: dict, backend: Backend, settings: dict) -> dict:
    rule = normalize(rule)
    res = resolve_cached(rule, backend, settings)
    existing = backend.collection_keys(rule["library"], rule["name"])
    want = [i.key for i in res.items]
    if existing is None:
        to_add, to_remove = want, []
    else:
        have = set(existing)
        to_add = [k for k in want if k not in have]
        to_remove = [k for k in existing if k not in set(want)] if rule["mode"] == "sync" else []
        if existing and res.incomplete and rule["mode"] == "sync":  # same as a build: see _apply_incomplete
            to_remove = []
            if rule["limit"]:
                to_add = []
    return {
        "name": rule["name"],
        "total": len(res.items),
        "items": [i.card() for i in res.items],
        "missing": res.missing[:200],
        "missing_count": len(res.missing),
        "warnings": res.warnings,
        "sources": res.sources,
        "exists": existing is not None,
        "theirs": existing is not None and originals.someone_elses(rule, backend) is not None,
        "existing_count": len(existing) if existing is not None else 0,
        "to_add": len(to_add),
        "to_remove": len(to_remove),
        "added_keys": to_add[:500],
    }


DEFAULT_POSTER_STYLES = ("none", "mosaic", "spotlight", "title")


def default_poster() -> dict:
    """The poster look new collections start with (Settings > Posters)."""
    import json
    try:
        p = json.loads(db.get_setting("default_poster") or "{}")
    except ValueError:
        p = {}
    return clean_default_poster(p)


def clean_default_poster(p: dict) -> dict:
    p = p if isinstance(p, dict) else {}
    out = {"style": p.get("style") if p.get("style") in DEFAULT_POSTER_STYLES else "none"}
    if out["style"] != "none":
        out["color"] = str(p.get("color") or "auto")[:20]
        out["font"] = str(p.get("font") or "bold")[:20]
        if p.get("subtitle"):
            out["subtitle"] = str(p["subtitle"])[:80]
    return out


def settings_dict() -> dict:
    return {"tmdb_key": db.get_setting("tmdb_key", ""),
            "trakt_client_id": db.get_setting("trakt_client_id", ""),
            "mdblist_key": db.get_setting("mdblist_key", ""),
            "watch_region": db.get_setting("watch_region") or "US"}


def _apply_incomplete(rule: dict, res: Resolution, backend: Backend) -> Optional[dict]:
    """A list failed or came back empty, so we can't tell what should leave the collection.

    Add what the other lists have, but remove nothing. With a maximum, adding without removing would
    go over it, so the collection is left as it was. None: not in Plex yet, so build it normally."""
    existing = backend.collection_keys(rule["library"], rule["name"])
    if not existing:
        return None
    if rule["limit"]:
        return {"status": "error", "message": "Left as it was, because a list couldn't be read: "
                                              + "; ".join(res.warnings)}
    result = backend.apply(rule["library"], rule["name"], res.items, {**rule, "mode": "append"})
    if result.get("status") == "ok":
        total = len(set(existing) | {str(i.key) for i in res.items})
        result["total"] = total
        result["message"] = (f"Updated: {total} items (+{result.get('added', 0)} / -0), nothing removed because "
                             f"a list couldn't be read ({'; '.join(res.warnings)})")
    return result


def run_collection(cid: int, backend: Backend, send_missing: bool = True, since: Optional[float] = None) -> dict:
    """Build/update one collection in Plex and record the result.

    send_missing=False: don't send missing titles to Radarr/Sonarr this time.
    since: skip it if something else built it after this time (it may have waited for its turn)."""
    from . import progress
    from .logs import clean
    with _lock_for(cid), progress.building(cid):
        row = db.get_collection(cid)
        if row is None:
            raise RuleError("Collection not found.")
        if since is not None and (row["last_run"] or 0) > since:
            return {"status": "skipped", "message": "Already built"}
        incomplete, items = False, []
        try:
            rule = normalize(row["rule"])
            from . import seasons
            on = seasons.in_season(rule["season"])
            stop, note = originals.check(cid, rule, backend, making=on)
            if stop or not on:
                result = stop or _off_season(rule, backend)
                if note:
                    result["message"] += f", {note}"
                db.record_run(cid, result["status"], result["message"])
                return result
            if rule["season"]["enabled"] and rule["season"]["pin"]:
                # in season: pin it to Home screens (and Friends' Home, unless the Home screen page says otherwise)
                who = rule["season"].get("pin_to")
                rule["visibility"] = {**rule["visibility"], "home": who != "friends", "shared": who != "me"}
            progress.report(3, "Reading lists")
            # Random order: a new shuffle every build, not one per day
            res = resolve(rule, backend, settings_dict(), seed=f"{rule['name']}-{time.time_ns()}")
            incomplete, items = bool(res.incomplete), res.items
            progress.report(30, "Updating Plex")
            if res.warnings and not res.items:
                result = {"status": "error", "message": "; ".join(res.warnings)}
            else:
                kept = _apply_incomplete(rule, res, backend) if res.incomplete and rule["mode"] == "sync" else None
                result = kept or backend.apply(rule["library"], rule["name"], res.items, rule)
                if res.warnings and not kept:
                    result["message"] += " (warnings: " + "; ".join(res.warnings) + ")"
                if result.get("status") == "empty":
                    originals.not_made(cid)
                if note:
                    result["message"] += f", {note}"
                if result.pop("home_new", False):
                    from . import home_screen
                    try:
                        home_screen.back_in_place(backend, rule["library"], rule["name"])
                    except Exception as e:  # the collection itself is fine
                        log.warning("Couldn't put '%s' back in its place on Home: %s", rule["name"], e)
                progress.report(90)
                if send_missing and result.get("status") == "ok" and rule["arr"]["add_missing"] and res.missing:
                    progress.report(90, "Sending to Radarr/Sonarr")
                    from . import arr
                    lib = backend.library(rule["library"])
                    try:
                        with _arr_lock:
                            sent = arr.add_missing(lib.type if lib else "movie", res.missing,
                                                   rule["arr"])
                        result["message"] += f", {arr.summary(sent)}"
                        from . import notify
                        notify.sent_to_arr(sent["service"], sent["added"])
                    except arr.ArrError as e:
                        result["message"] += f" ({e})"
                if result.get("status") == "ok" and not kept:  # a poster from half a list would be wrong
                    progress.report(93, "Making the poster")
                    from . import poster_service
                    try:
                        note = poster_service.apply(cid, rule, backend, settings_dict(), res.items)
                        if note:
                            result["message"] += f", {note}"
                    except Exception as e:
                        log.warning("Poster failed: %s", e)
                        from .plex_backend import error_text, is_busy, PlexBusy
                        why = "Plex was too busy" if isinstance(e, PlexBusy) or is_busy(e) else error_text(e)
                        result["message"] += f" (poster failed: {why})"
                if rule.get("draft"):
                    originals.no_draft(cid)
        except Exception as e:
            log.exception("Run failed")
            from .plex_backend import error_text
            result = {"status": "error", "message": error_text(e)}
        result["message"] = clean(result["message"])  # never keep a key or token in the build history
        at = db.record_run(cid, result["status"], result["message"], failed=result["status"] == "error" or incomplete)
        try:
            changes.save(cid, at, _round["at"] or at, result, items, row["rule"]["library"], backend)
        except Exception:  # the build itself is fine
            log.exception("Couldn't save what the build changed")
        return result


def put_back(cid: int, backend: Backend) -> dict:
    """Undo a take-over: Plex gets the original again, and ours becomes a draft."""
    with _lock_for(cid):
        saved = originals.load(cid)
        if not db.get_collection(cid) or not saved:
            raise RuleError("There's no saved original for this collection.")
        data, poster = saved
        n = backend.put_back(data["library"], data, poster)
        from . import poster_service
        poster_service.forget(cid)
        originals.gave_back(cid)
        lost = len(data["keys"]) - n
        message = f"Restored the original “{data['title']}” with {n} title{'' if n == 1 else 's'}" + (
            f" ({lost} no longer in your library)" if lost else "")
        db.record_run(cid, "ok", message)
        return {"status": "ok", "message": message}


_in_line: Counter = Counter()  # ids given to run_many or run_one that haven't finished yet
_in_line_lock = threading.Lock()
# Since the line was last empty, for "Building 4 of 12". `at` is when it started: builds that ran together
# share it (see changes.py). A nightly build can be two lines right after each other; that's one round.
_round = {"done": 0, "total": 0, "at": 0.0, "end": 0.0}


def _join_line(ids: list):
    with _in_line_lock:
        if not _in_line:
            _round.update(done=0, total=0)
            if time.time() - _round["end"] > 1:
                _round["at"] = time.time()
        _in_line.update(ids)
        _round["total"] += len(ids)


def _leave_line(cid):
    with _in_line_lock:
        _in_line[cid] -= 1
        if _in_line[cid] <= 0:
            del _in_line[cid]
        _round["done"] += 1
        _round["end"] = time.time()


def round_status() -> dict:
    """{"done", "total"} of everything building or waiting; both 0 when nothing is."""
    with _in_line_lock:
        return {k: _round[k] if _in_line else 0 for k in ("done", "total")}


def run_one(cid: int, backend: Backend) -> dict:
    """run_collection for a build someone asked for, counted in the top bar."""
    _join_line([cid])
    try:
        return run_collection(cid, backend)
    finally:
        _leave_line(cid)


def in_progress() -> set[int]:
    """Collections being built now, or waiting in line for it."""
    from . import progress
    with _in_line_lock:
        return set(_in_line) | {int(cid) for cid in progress.snapshot()}


def run_many(ids: list, backend: Backend, workers: Optional[int] = None,
             on_start=None, on_done=None, send_missing: bool = True, since: Optional[float] = None) -> list[dict]:
    """Build several collections, a few at a time. Results come back in the order of `ids`."""
    from concurrent.futures import ThreadPoolExecutor
    from . import config
    workers = workers or config.BUILD_WORKERS

    def one(cid):
        if on_start:
            on_start(cid)
        try:
            extra = {} if send_missing else {"send_missing": False}
            if since is not None:
                extra["since"] = since
            res = run_collection(cid, backend, **extra)
        except Exception as e:
            res = {"status": "error", "message": f"{e.__class__.__name__}: {e}"}
        finally:
            _leave_line(cid)
        if on_done:
            on_done(cid, res)
        return res

    _join_line(ids)
    if workers <= 1 or len(ids) <= 1:
        return [one(c) for c in ids]
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="build") as pool:
        return list(pool.map(one, ids))


def position_sort_title(position: int, name: str) -> str:
    """Sort title that puts a collection at a fixed spot above A–Z collections in Plex."""
    return f"!{position:03d} {name}"


_ARRANGED = re.compile(r"^!\d{3} ")


def place_new_last(lib_key: str, new_ids: list) -> list:
    """New collections go to the end of a library someone has arranged.

    Arrange numbers collections ("!001 Name"). New ones take the next numbers, so nothing already
    arranged has to move. Any without a number sit below the numbered ones in Plex, so they get
    theirs first; otherwise a new one would land above them. Sort titles someone typed are kept.
    Saves the new sort titles and returns [(library, name, sort_title)] for collections already in
    Plex, whose sort titles still need changing there. Libraries never arranged are left A–Z.
    """
    new_ids = [int(i) for i in new_ids]
    rows = [c for c in db.list_collections() if str(c["rule"]["library"]) == str(lib_key)]
    title_of = lambda c: c["rule"].get("sort_title") or ""
    arranged = sorted((c for c in rows if c["id"] not in new_ids and _ARRANGED.match(title_of(c))),
                      key=lambda c: title_of(c).lower())
    if not arranged:
        return []
    # no sort title, or the one the Decades starter pack comes with
    loose = {c["id"]: c for c in rows if not title_of(c) or title_of(c).startswith("!decade ")}
    fresh = [loose[i] for i in new_ids if i in loose]
    if not fresh:
        return []
    older = sorted((c for i, c in loose.items() if i not in new_ids),
                   key=lambda c: (title_of(c) or c["rule"]["name"]).lower())
    todo, start = older + fresh, int(title_of(arranged[-1])[1:4]) + 1
    if start + len(todo) - 1 > 999:  # three digits: close the gaps deleted collections left
        todo, start = arranged + todo, 1
    changes = []
    for pos, row in enumerate(todo, start=start):
        rule = dict(row["rule"])
        title = position_sort_title(pos, rule["name"])
        if rule.get("sort_title") == title:
            continue
        rule["sort_title"], rule["position"] = title, pos
        db.update_collection(row["id"], rule)
        if row["id"] not in new_ids and not rule.get("draft") and row.get("last_run"):
            changes.append((rule["library"], rule["name"], title))
    return changes


def push_sort_titles(changes: list, backend: Backend):
    """Change sort titles in Plex in the background (a big library can have hundreds)."""
    if not changes:
        return

    def run():
        for lib, name, title in changes:
            try:
                backend.set_sort_title(lib, name, title)
            except Exception as e:  # a failed one keeps its old spot until the next Arrange
                log.info("Couldn't move %s in Plex: %s", name, e)
    threading.Thread(target=run, daemon=True, name="sort-titles").start()


def _off_season(rule: dict, backend: Backend) -> dict:
    """Out of season: hide, remove or leave the collection, as the rule says."""
    from . import seasons
    s = rule["season"]
    back = seasons.next_start(s)
    when = f"back {back.strftime('%b')} {back.day}" if back else "out of season"
    action = s["outside"]
    try:
        if action == "delete":
            note = "removed from Plex" if backend.delete_collection(rule["library"], rule["name"]) else None
        elif action == "hide":
            hidden = backend.set_visibility(rule["library"], rule["name"],
                                            {"library": False, "home": False, "shared": False})
            note = "hidden from Home" if hidden else None
        else:
            note = "left as is"
    except Exception as e:
        log.warning("Off-season step failed: %s", e)
        return {"status": "error", "message": f"Off season, but couldn't update Plex: {e}"}
    span = seasons.describe(s)
    msg = f"Off season ({span}): {note}, {when}" if note else f"Waiting for its season ({span})"
    return {"status": "offseason", "message": msg}


RETRY_AFTER = (15 * 60, 3600, 3 * 3600)  # waits after the 1st, 2nd and 3rd failure in a row


def _retry_due(row: dict, now: float) -> bool:
    """Whether a build that failed (or couldn't read a list) should be tried again now.

    After three retries in a row fail, it waits for its normal time again."""
    fails = row.get("fails") or 0
    return 0 < fails <= len(RETRY_AFTER) and now - (row["last_run"] or 0) >= RETRY_AFTER[fails - 1]


def due_builds(now: Optional[float] = None) -> list[tuple[int, bool]]:
    """Collections to build now: [(id, send missing titles to Radarr/Sonarr?)]."""
    from . import schedule, seasons
    now = now or time.time()
    plan = schedule.settings()
    out = []
    for row in db.list_collections():
        rule = row["rule"]
        if not rule.get("enabled", True) or rule.get("draft"):
            continue
        # A build that got through apart from one list has already sent its titles; don't send more on the retry.
        again = (row["id"], row["last_status"] == "error")
        season = rule.get("season") or {}
        if season.get("enabled"):
            live = seasons.in_season(season)
            was_off = row["last_status"] == "offseason"
            if row["last_run"] is not None and live == was_off:  # season just started or ended: act today
                # if the last try failed, keep to the retry times instead of trying every few minutes
                if not row["fails"] or _retry_due(row, now) or row["last_run"] < schedule.last_slot("daily", now, plan):
                    out.append((row["id"], True))
                continue
            if not live:
                continue  # stays off; nothing to rebuild
            if _retry_due(row, now):  # also when it only builds by hand: its season start must not be missed
                out.append(again)
                continue
        if rule.get("schedule", "daily") not in SCHEDULES or SCHEDULES[rule.get("schedule", "daily")] is None:
            continue
        slot = schedule.last_slot(rule.get("schedule", "daily"), now, plan)
        # due once the set time has passed and it hasn't built since (catches up after downtime, once)
        if row["last_run"] is None or row["last_run"] < slot:
            out.append((row["id"], True))
        elif _retry_due(row, now):
            out.append(again)
    return out


def due_collections(now: Optional[float] = None) -> list[int]:
    return [cid for cid, _ in due_builds(now)]


def mark_built_before():
    """Once: collections that older versions built are ours, whatever labels they have now."""
    if db.get_setting("built_as_added"):
        return
    for row in db.list_collections():
        if row["last_run"] and not row["rule"].get("draft"):
            db.update_collection(row["id"], {**row["rule"], "built_as": originals.spot(row["rule"])})
    db.set_setting("built_as_added", 1)


def replace_year_sorts():
    """Once: collections sorted by year alone go by the full release date."""
    if db.get_setting("year_sorts_replaced"):
        return
    for row in db.list_collections():
        new = OLD_SORTS.get(row["rule"].get("sort"))
        if new:
            db.update_collection(row["id"], {**row["rule"], "sort": new})
    db.set_setting("year_sorts_replaced", 1)


def upgrade_saved_rules() -> int:
    """One-time changes to collections made by older versions. Returns how many changed."""
    mark_built_before()
    replace_year_sorts()
    from . import studios
    n = studios.widen_saved()
    if n:
        log.info("%d studio collections now look for every name their studio goes by", n)
    if db.get_setting("rules_upgraded"):
        return 0
    n = 0
    for row in db.list_collections():
        hit = False
        for src in row["rule"].get("sources") or []:
            # keyword sources were saved with a limit of 50 that the editor never showed
            if src.get("type") == "tmdb" and src.get("list") == "keyword" and src.get("limit") == 50:
                src["limit"] = external.TMDB_DEFAULT_LIMIT["keyword"]
                hit = True
        if hit:
            db.update_collection(row["id"], row["rule"])
            n += 1
    db.set_setting("rules_upgraded", 1)
    return n
