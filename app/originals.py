"""Collections that were in Plex before Shelfwise.

Shelfwise finds its collections in Plex by name, so a new one can have the same name as one made by
Kometa or by hand. Those are never changed without permission: the build stops ("held") and the
collection becomes a draft. With permission, the original is saved first, so it can be put back.

Two fields on a rule keep track, both holding `spot(rule)`, so they stop counting after a rename:
  built_as   the collection in Plex under this name is ours
  take_over  permission to take over the one that's there now (used up by the next build)
Collections with the Shelfwise label also count as ours."""
from __future__ import annotations

import json
import logging
import time
from typing import Optional

from . import config, db

log = logging.getLogger("shelfwise.originals")


def spot(rule: dict) -> str:
    return f"{rule['library']}|{str(rule['name']).strip().lower()}"


def someone_elses(rule: dict, backend) -> Optional[dict]:
    """The collection in Plex with this name if Shelfwise didn't make it: {name, count, smart}."""
    if rule.get("built_as") == spot(rule):
        return None
    found = backend.foreign(rule["library"], [rule["name"]])
    return found[0] if found else None


def find(rules_: list, backend) -> list[dict]:
    """The same for several at once: [{library, name, count, smart}]."""
    by_lib: dict = {}
    for r in rules_:
        if r.get("built_as") != spot(r):
            by_lib.setdefault(str(r["library"]), []).append(r["name"])
    return [{"library": lib, **c} for lib, names in by_lib.items() for c in backend.foreign(lib, names)]


def _change(cid: int, **fields):
    """Change fields of the saved rule; None removes one."""
    row = db.get_collection(cid)
    if not row:
        return
    rule = {k: v for k, v in {**row["rule"], **fields}.items() if not (k in fields and v is None)}
    if rule != row["rule"]:
        db.update_collection(cid, rule)


def allow(ids: list):
    """Permission to take over whatever has the names of these collections."""
    for cid in ids:
        row = db.get_collection(cid)
        if row and row["rule"].get("built_as") != spot(row["rule"]):
            _change(cid, take_over=spot(row["rule"]))


def not_made(cid: int):
    """The build had nothing to put in, so there's no collection of ours in Plex after all."""
    _change(cid, built_as=None)


def no_draft(cid: int):
    _change(cid, draft=False)


def gave_back(cid: int):
    _change(cid, draft=True, built_as=None, take_over=None)
    forget(cid)


def check(cid: int, rule: dict, backend, making: bool = True) -> tuple[Optional[dict], str]:
    """Before a build changes anything. Returns (result that ends the build, note for the message).

    Marks the collection as ours before the first change, so a build that fails halfway isn't
    mistaken for someone else's collection when it's tried again."""
    here = spot(rule)
    if rule.get("built_as") == here:
        return None, ""
    theirs = someone_elses(rule, backend)
    if theirs is None:
        if making:
            _change(cid, built_as=here, take_over=None)
        return None, ""
    name, n = rule["name"], theirs["count"]
    if theirs["smart"] or rule.get("take_over") != here:
        _change(cid, draft=True, take_over=None)
        why = (f"“{name}” is a smart collection in Plex, which Shelfwise can't change. Give yours another name."
               if theirs["smart"] else
               f"“{name}” is already in Plex ({n} title{'' if n == 1 else 's'}) and Shelfwise didn't make it, "
               "so it was left alone. Build it again to choose what happens.")
        return {"status": "held", "message": why}, ""
    save(cid, rule, backend)
    _change(cid, built_as=here, take_over=None)
    return None, "took over the one that was in Plex, and saved the original"


# ---- the saved originals ----------------------------------------------------------------------

def _folder():
    d = config.CONFIG_DIR / "originals"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _paths(cid: int):
    return _folder() / f"{int(cid)}.json", _folder() / f"{int(cid)}.jpg"


def save(cid: int, rule: dict, backend):
    data, poster = backend.copy_of(rule["library"], rule["name"])
    info, image = _paths(cid)
    if poster:
        image.write_bytes(poster)
    else:
        image.unlink(missing_ok=True)
    info.write_text(json.dumps({"library": rule["library"], "saved": time.time(), **data}), encoding="utf-8")
    log.info("Saved the original '%s' (%d titles) before taking it over", data["title"], len(data["keys"]))


def load(cid: int) -> Optional[tuple[dict, Optional[bytes]]]:
    info, image = _paths(cid)
    try:
        return json.loads(info.read_text(encoding="utf-8")), image.read_bytes() if image.exists() else None
    except (OSError, ValueError):
        return None


def saved_ids() -> set[int]:
    return {int(p.stem) for p in _folder().glob("*.json") if p.stem.isdigit()}


def forget(cid: int):
    for p in _paths(cid):
        p.unlink(missing_ok=True)
