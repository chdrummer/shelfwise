"""The Home screen page: which rows show on Plex's Home screen, for whom, and in which order.

Plex keeps one list of rows per library ("Manage Recommendations"): its own, like Recently Added, and
collections. Each can be shown in the library, on the owner's Home and on friends' Home. The order counts
for all three. Libraries can't be mixed: Plex shows one library's rows after the other's.

The order saved here is also kept by name in the setting `home_order`, so a collection that comes back
(next season, or made again) can return to its place."""
from __future__ import annotations

import logging
import threading
from typing import Optional

from . import db, seasons

log = logging.getLogger("shelfwise.home")

KEY = "home_order"
# Continue Watching belongs on top; it isn't ours to move. Plex usually leaves it out of the list.
ALWAYS_THERE = ("inprogress", "continuewatching", "ondeck")
_lock = threading.Lock()


def _ref(row: dict) -> str:
    """How a row is remembered. A collection gets a new id when it's made again, so those go by name."""
    return f"c:{row['title'].strip().lower()}" if row["key"] else f"p:{row['id']}"


def _fixed(row: dict) -> bool:
    return not row["key"] and any(w in row["id"].lower().replace(".", "") for w in ALWAYS_THERE)


def _on(row: dict) -> bool:
    return bool(row["home"] or row["shared"])


def _ours(lib_key: str) -> dict:
    """{name: saved collection} for one library, without drafts."""
    return {c["rule"]["name"].strip().lower(): c for c in db.list_collections()
            if str(c["rule"]["library"]) == str(lib_key) and not c["rule"].get("draft")}


def _describe(row: dict, cols: dict, ours: dict) -> dict:
    """A row as the page shows it."""
    out = {"id": row["id"], "title": row["title"], "collection": bool(row["key"]),
           "home": bool(row["home"]), "shared": bool(row["shared"]), "count": None, "poster": None, "season": None}
    if row["key"]:
        col = cols.get(row["key"]) or {}
        mine = ours.get(row["title"].strip().lower())
        out.update(count=col.get("count"), thumb=col.get("thumb"), cid=mine["id"] if mine else None)
        season = (mine["rule"].get("season") or {}) if mine else {}
        if season.get("enabled"):
            out["season"] = seasons.describe(season)
    return out


def _collections(b, lib_key: str) -> dict:
    return {str(c["key"]): c for c in b.plex_collections(lib_key)}


def page(b, libs: list) -> dict:
    out = []
    for lib in libs:
        rows = [r for r in b.home_rows(lib.key) if _on(r) and not _fixed(r)]
        cols = _collections(b, lib.key) if any(r["key"] for r in rows) else {}
        ours = _ours(lib.key)
        out.append({"key": str(lib.key), "title": lib.title, "type": lib.type,
                    "rows": [_describe(r, cols, ours) for r in rows]})
    return {"libraries": out, "plex_pass": b.plex_pass()}


def choices(b, lib_key: str) -> dict:
    """What can still be added: collections in Plex, and Plex's own rows that aren't on Home."""
    rows = {r["id"]: r for r in b.home_rows(lib_key)}
    ours = _ours(lib_key)
    cols = _collections(b, lib_key)
    free = []
    for key, c in cols.items():
        rid = b.home_id(lib_key, key)
        if not (rid in rows and _on(rows[rid])):
            free.append(_describe({"id": rid, "title": c["title"], "key": key, "home": False, "shared": False}, cols, ours))
    return {"collections": free,
            "plex": [_describe(r, cols, ours) for r in rows.values() if not r["key"] and not _on(r) and not _fixed(r)]}


def in_slots(all_ids: list, wanted: list) -> list:
    """`all_ids` with the ones in `wanted` in that order. The rest (rows that aren't on Home) stay where they are."""
    pick = iter(wanted)
    chosen = set(wanted)
    return [next(pick) if i in chosen else i for i in all_ids]


def save(b, lib_key: str, rows: list, removed: list) -> dict:
    """Make Plex's rows like the page: `rows` in order as {id, home, shared}, and `removed` ids off Home."""
    from .plex_backend import error_text, plan_moves
    with _lock:
        now = {r["id"]: r for r in b.home_rows(lib_key)}
        cols = _collections(b, lib_key)
        titles = {b.home_id(lib_key, k): c["title"] for k, c in cols.items()} | {i: r["title"] for i, r in now.items()}
        ours, failed, changed, why = _ours(lib_key), [], 0, None
        want = [(str(r["id"]), {"home": bool(r.get("home")), "shared": bool(r.get("shared"))}) for r in rows]
        off = {"home": False, "shared": False}
        order = []
        for rid, vis in want + [(str(i), off) for i in removed]:
            had = now.get(rid)
            title = titles.get(rid)
            if title is None:  # deleted in Plex since the page was opened
                if vis != off:
                    failed.append("one that's no longer in Plex")
                continue
            library = bool(had and had["library"])
            if vis != ({k: bool(had[k]) for k in off} if had else off):
                try:
                    b.set_home_row(lib_key, rid, title, {"library": library, **vis})
                    changed += 1
                except Exception as e:
                    log.warning("Couldn't change where '%s' shows: %s", title, e)
                    failed.append(title)
                    why = why or error_text(e)
                    continue
            if vis != off:
                order.append(rid)
            mine = ours.get(title.strip().lower()) if (had or {}).get("key", True) else None
            if mine:
                _keep_in_rule(mine, vis, library, vis != ({k: bool(had[k]) for k in off} if had else off))
        moved = 0
        after = b.home_rows(lib_key)
        ids = [r["id"] for r in after if not _fixed(r)]
        order = [i for i in order if i in ids]
        want = in_slots(ids, order)
        try:
            if order:
                ids, moved = _below_continue(b, lib_key, after, want[0])
            for rid, prev in plan_moves(ids, want):
                b.move_home_row(lib_key, rid, prev)
                moved += 1
        except Exception as e:
            log.warning("Couldn't finish the order of the Home rows: %s", e)
            failed.append("the order of the rows")
            why = why or error_text(e)
        by_id = {r["id"]: r for r in after}
        was = [_ref(r) for r in now.values() if _on(r)]
        _remember(lib_key, [_ref(by_id[i]) for i in order], set(was))
        if changed or moved:
            log.info("Home screen of library %s: %d rows changed, %d moved", lib_key, changed, moved)
        return {"changed": changed, "moved": moved, "failed": failed, "why": why}


def _below_continue(b, lib_key: str, rows: list, first: str) -> tuple[list, int]:
    """Put `first` right below Continue Watching, and whatever was above that after it: (new order, moves).

    Continue Watching is usually missing from Plex's list, so we can't see if a row is above it."""
    ids = [r["id"] for r in rows]
    own = [r["id"] for r in rows if _fixed(r)]
    if own and ids[:len(own)] == own:  # it's in the list, and on top
        return ids[len(own):], 0
    b.move_home_row(lib_key, first, own[-1] if own else None)
    now = [r["id"] for r in b.home_rows(lib_key) if not _fixed(r)]
    above = now[:now.index(first)]
    for rid in reversed(above):
        b.move_home_row(lib_key, rid, first)
    return [first, *above, *now[len(above) + 1:]], len(above) + (now != [i for i in ids if i not in own])


def _keep_in_rule(row: dict, vis: dict, library: bool, touched: bool):
    """Builds set where a collection shows, if its rule says so. Make the rule agree with the page."""
    rule = row["rule"]
    old, season = rule.get("visibility") or {}, rule.get("season") or {}
    new = {**rule}
    if touched or old and any(bool(old.get(k)) != v for k, v in vis.items()):
        new["visibility"] = {"library": bool(old.get("library", library)), **vis}
    if touched and season.get("enabled") and season.get("pin", True):  # pinned while it's in season
        season = {k: v for k, v in season.items() if k != "pin_to"}
        new["season"] = {**season, "pin": vis["home"] or vis["shared"]}
        if vis["home"] != vis["shared"]:
            new["season"]["pin_to"] = "me" if vis["home"] else "friends"
    if new != rule:
        db.update_collection(row["id"], new)


# ---- remembering the order --------------------------------------------------------------------

def _saved(lib_key: str) -> list:
    return list((db.get_setting(KEY) or {}).get(str(lib_key)) or [])


def _store(lib_key: str, refs: list):
    db.set_setting(KEY, {**(db.get_setting(KEY) or {}), str(lib_key): refs})


def _remember(lib_key: str, refs: list, was_on: set):
    """Save the order. Ones that weren't on the page (out of season) keep their place after the same neighbor."""
    out, prev = list(refs), None
    for r in _saved(lib_key):
        if r not in out and r not in was_on:
            out.insert(out.index(prev) + 1 if prev in out else 0, r)
        if r in out:
            prev = r
    _store(lib_key, out)


def renamed(lib_key: str, old: str, new: str):
    refs, was, now = _saved(lib_key), f"c:{old.strip().lower()}", f"c:{new.strip().lower()}"
    if was in refs and was != now:
        _store(lib_key, [now if r == was else r for r in refs if r != now])


def back_in_place(b, lib_key: str, title: str) -> Optional[bool]:
    """A collection just came (back) on Home, where Plex puts it last. Move it to its saved place.

    None: it has no saved place."""
    ref = f"c:{title.strip().lower()}"
    refs = _saved(lib_key)
    if ref not in refs:
        return None
    with _lock:
        rows = b.home_rows(lib_key)
        me = next((r for r in rows if r["key"] and _ref(r) == ref), None)
        if me is None:
            return None
        rest = [r for r in rows if r is not me]
        there = {_ref(r): n for n, r in enumerate(rest) if _on(r)}
        at = refs.index(ref)
        before = next((there[r] for r in reversed(refs[:at]) if r in there), None)
        following = next((there[r] for r in refs[at + 1:] if r in there), None)
        if before is None and following is None:
            return None
        spot = before + 1 if before is not None else following
        if rows.index(me) == spot:
            return False
        b.move_home_row(lib_key, me["id"], rest[spot - 1]["id"] if spot else None)
        log.info("Put '%s' back in its place on the Home screen", title)
        return True


# ---- the preview ------------------------------------------------------------------------------

def items(b, lib_key: Optional[str], row_id: str, n: int = 12) -> list:
    """Posters for one row of the preview; empty if we can't tell what Plex would show."""
    try:
        return [t for t in b.home_items(lib_key, row_id, n) if t][:n]
    except Exception as e:
        log.info("Couldn't read the row %s: %s", row_id, e)
        return []


def guess(b, lib_key: str, row_id: str, n: int) -> list:
    """The best match from our own copy of the library, for Plex's rows that it doesn't show us."""
    name = row_id.lower()
    lib = b.all_items(lib_key)
    if "recentlyadded" in name:
        lib = sorted(lib, key=lambda i: i.added_at or 0, reverse=True)
    elif "recentlyreleased" in name or "recentlyaired" in name or "newest" in name:
        lib = sorted(lib, key=lambda i: i.released or f"{i.year or 0}", reverse=True)
    elif "unwatched" in name:
        lib = sorted((i for i in lib if not i.watched), key=lambda i: i.rating or 0, reverse=True)
    elif "toprated" in name:
        lib = sorted(lib, key=lambda i: i.rating or 0, reverse=True)
    else:
        return []
    return [i.thumb for i in lib[:n]]
