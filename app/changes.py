"""What each build added to a collection and took out, to look at afterwards.

Builds that run together (a nightly build, a batch) share a `round`, the time it started, so the page
can show everything that changed in one go. Only builds that changed something are kept: the last
KEEP per collection. A new collection keeps its size, not its whole list."""
from __future__ import annotations

import json
import logging

from . import db

log = logging.getLogger("shelfwise.changes")

KEEP = 10     # builds per collection
ROUNDS = 30
TITLES = 200  # titles kept per build, each way; the counts are always right


def save(cid: int, at: float, round_: float, result: dict, items: list, lib_key: str, backend) -> None:
    """Keep what this build did. `at` is the collection's last_run, `items` what should be in it now."""
    added, removed = result.pop("added_keys", []), result.pop("removed_keys", [])
    new = bool(result.pop("created", False))
    if result.get("status") != "ok":
        return
    changed = bool(new or added or removed)
    db.count_build(round_, changed, ROUNDS)
    if not changed:
        return
    known = {i.key: i for i in items}
    if removed:
        known = {**{i.key: i for i in backend.all_items(lib_key)}, **known}

    def titles(keys):
        rows = [[k, known[k].title, known[k].year] if k in known else [k, "", None] for k in keys]
        return json.dumps(rows[:TITLES])
    db.add_change(cid, at, round_, int(result.get("total") or 0), new, len(added), len(removed),
                  titles([] if new else added), titles(removed), KEEP)
    result["change"] = {"new": new, "added": len(added), "removed": len(removed)}


def for_collection(cid: int, backend) -> list[dict]:
    """The kept builds of one collection, newest first, with posters where Plex still has the title."""
    rows = db.changes(cid)
    row = db.get_collection(cid)
    thumbs: dict = {}
    if rows and row and backend is not None:
        try:
            thumbs = {i.key: i.thumb for i in backend.all_items(row["rule"]["library"])}
        except Exception as e:  # Plex is away: titles without posters will do
            log.info("No posters for the changes: %s", e)

    def full(titles):
        return [{"title": t, "year": y, "thumb": thumbs.get(k)} for k, t, y in json.loads(titles)]
    return [{**_brief(r), "at": r["at"], "added_items": full(r["added"]), "removed_items": full(r["removed"])} for r in rows]


def rounds() -> list[dict]:
    """Builds that ran together, newest first, with the collections that changed. The newest is always
    there; older ones only if something changed."""
    by_round: dict = {}
    for r in db.changes():
        some = lambda titles: [t for _, t, _ in json.loads(titles)[:2] if t]
        by_round.setdefault(r["round"], []).append({
            **_brief(r), "collection_id": r["collection_id"], "name": json.loads(r["rule"])["name"],
            "some_added": some(r["added"]), "some_removed": some(r["removed"])})
    out = []
    for i, r in enumerate(db.rounds()):
        rows = sorted(by_round.get(r["at"], []), key=lambda x: x["name"].lower())
        if rows or i == 0:
            out.append({"at": r["at"], "built": r["built"], "same": max(0, r["built"] - r["changed"]), "collections": rows})
    return out


def _brief(r) -> dict:
    return {"id": r["id"], "total": r["total"], "new": bool(r["new"]), "added": r["n_added"], "removed": r["n_removed"]}
