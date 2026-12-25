"""Real Plex backend built on python-plexapi."""
from __future__ import annotations

import logging
import re
import time
import urllib.parse
from typing import Optional

import requests
from plexapi.exceptions import BadRequest, NotFound
from plexapi.server import PlexServer

from . import config
from .backend import Backend
from .media import Item, Library, clean_filters, matches

log = logging.getLogger("shelfwise.plex")

RETRY_WAITS = (1, 3, 6)  # seconds between tries when Plex hiccups (it answers 500 now and then in a long run of removals)
ADD_BATCH = 100         # titles per "add" request, to keep the address short
GIVE_UP_AFTER = 4       # failures in a row before we stop trying the rest


def _is_hiccup(e: Exception) -> bool:
    """Server errors and dropped connections are worth another try; refusals (4xx) aren't."""
    if isinstance(e, (requests.ConnectionError, requests.Timeout)):
        return True
    return isinstance(e, BadRequest) and bool(re.match(r"\(5\d\d\)", str(e)))


def _retry(fn, waits=None):
    for wait in RETRY_WAITS if waits is None else waits:
        try:
            return fn()
        except Exception as e:
            if not _is_hiccup(e):
                raise
            log.warning("Plex had a problem (%s); trying again in %ss", e, wait)
            time.sleep(wait)
    return fn()


def _name_some(titles: list) -> str:
    shown = ", ".join(titles[:3])
    return f"{shown} and {len(titles) - 3} more" if len(titles) > 3 else shown


def _to_item(p) -> Item:
    p._autoReload = False  # never trigger one request per item
    ids = {}
    for g in getattr(p, "guids", None) or []:
        scheme, _, val = (g.id or "").partition("://")
        if scheme and val:
            ids[scheme] = val
    added = getattr(p, "addedAt", None)
    if p.type == "show":
        leaf = getattr(p, "leafCount", 0) or 0
        watched = leaf > 0 and (getattr(p, "viewedLeafCount", 0) or 0) >= leaf
    else:
        watched = bool(getattr(p, "viewCount", 0))
    return Item(
        key=str(p.ratingKey),
        title=p.title,
        year=getattr(p, "year", None),
        type=p.type,
        thumb=getattr(p, "thumb", None),
        tmdb=ids.get("tmdb"),
        imdb=ids.get("imdb"),
        tvdb=ids.get("tvdb"),
        genres=[t.tag for t in (getattr(p, "genres", None) or [])],
        studio=getattr(p, "studio", None),
        content_rating=getattr(p, "contentRating", None),
        rating=getattr(p, "audienceRating", None) or getattr(p, "rating", None),
        added_at=added.timestamp() if added else None,
        watched=watched,
        actors=[t.tag for t in (getattr(p, "roles", None) or [])],
        directors=[t.tag for t in (getattr(p, "directors", None) or [])],
        released=(lambda d: d.strftime("%Y-%m-%d") if d else None)(getattr(p, "originallyAvailableAt", None)),
    )


def _tags(m: dict, key: str) -> list:
    return [t.get("tag") for t in (m.get(key) or []) if t.get("tag")]


def _json_item(m: dict) -> Item:
    ids = {}
    for g in m.get("Guid") or []:
        scheme, _, val = str(g.get("id", "")).partition("://")
        if scheme and val:
            ids[scheme] = val
    if m.get("type") == "show":
        leaf = int(m.get("leafCount") or 0)
        watched = leaf > 0 and int(m.get("viewedLeafCount") or 0) >= leaf
    else:
        watched = bool(m.get("viewCount"))
    rating = m.get("audienceRating") or m.get("rating")
    return Item(
        key=str(m.get("ratingKey")), title=m.get("title") or "?", year=m.get("year"),
        type=m.get("type") or "movie", thumb=m.get("thumb"),
        tmdb=ids.get("tmdb"), imdb=ids.get("imdb"), tvdb=ids.get("tvdb"),
        genres=_tags(m, "Genre"), studio=m.get("studio"), content_rating=m.get("contentRating"),
        rating=float(rating) if rating is not None else None,
        added_at=float(m["addedAt"]) if m.get("addedAt") else None, watched=watched,
        actors=_tags(m, "Role"), directors=_tags(m, "Director"),
        released=m.get("originallyAvailableAt"),
        collections=_tags(m, "Collection"),
        paths=[p.get("file") for md in (m.get("Media") or []) for p in (md.get("Part") or []) if p.get("file")],
    )


def _as_list(v):
    if isinstance(v, (list, tuple)):
        return [x for x in v if str(x).strip()]
    return [s.strip() for s in str(v).split(",") if s.strip()]


def plex_filters(f: dict) -> dict:
    """Translate Shelfwise filters into a python-plexapi advanced filter."""
    f = clean_filters(f)
    parts = []
    if "genres" in f:
        g = _as_list(f["genres"])
        if f.get("genre_mode") == "all":
            parts.extend({"genre": x} for x in g)
        else:
            parts.append({"genre": g})
    if "year_min" in f:
        parts.append({"year>>=": int(f["year_min"])})
    if "year_max" in f:
        parts.append({"year<<=": int(f["year_max"])})
    if "decade" in f:
        parts.append({"decade": int(f["decade"])})
    for ours, theirs in (("studio", "studio"), ("actor", "actor"), ("director", "director"),
                         ("content_rating", "contentRating")):
        if ours in f:
            parts.append({theirs: _as_list(f[ours])})
    if f.get("unwatched"):
        parts.append({"unwatched": True})
    if f.get("watched"):
        parts.append({"unwatched": False})
    if "added_within_days" in f:
        parts.append({"addedAt>>": f"{int(f['added_within_days'])}d"})
    if "min_rating" in f:
        parts.append({"audienceRating>>=": float(f["min_rating"])})
    if f.get("title_contains"):
        parts.append({"title": str(f["title_contains"])})
    if f.get("audio_language"):
        parts.append({"audioLanguage": _as_list(f["audio_language"])})
    if f.get("collection"):
        parts.append({"collection": _as_list(f["collection"])})
    # path_contains has no Plex filter; it is applied afterwards in Python.
    if not parts:
        return {}
    return {"and": parts}


class PlexBackend(Backend):
    name = "plex"

    def __init__(self, url: str, token: str, timeout: int = 30):
        super().__init__()
        self.url = url.rstrip("/")
        self.token = token
        self.session = requests.Session()
        self.server = PlexServer(self.url, token, session=self.session, timeout=timeout)

    def server_name(self) -> str:
        return self.server.friendlyName

    def libraries(self) -> list[Library]:
        return [Library(key=str(s.key), title=s.title, type=s.type)
                for s in self.server.library.sections() if s.type in ("movie", "show")]

    def _section(self, lib_key: str):
        return self.server.library.sectionByID(int(lib_key))

    def _fetch_all(self, lib_key: str) -> list[Item]:
        try:
            return self._fetch_all_json(lib_key)
        except Exception as e:  # fall back to python-plexapi (slower, but proven)
            log.warning("Fast library load failed (%s); using the slow path", e)
            sec = self._section(lib_key)
            return [_to_item(p) for p in sec.search(libtype=sec.TYPE, includeGuids=True)]

    def cache_id(self) -> Optional[str]:
        return getattr(self.server, "machineIdentifier", None)

    def _libtype(self, lib_key: str) -> int:
        types = self.__dict__.setdefault("_libtypes", {})
        if lib_key not in types:
            types[lib_key] = 2 if self._section(lib_key).TYPE == "show" else 1
        return types[lib_key]

    def _page_json(self, lib_key: str, extra: Optional[dict] = None) -> tuple[list[Item], Optional[int]]:
        """Read library rows as JSON in pages. Much faster than building plexapi objects."""
        out, start, page, total = [], 0, 1000, None
        while True:
            params = {"type": self._libtype(lib_key), "includeGuids": 1,
                      "X-Plex-Container-Start": start, "X-Plex-Container-Size": page}
            params.update(extra or {})
            r = self.session.get(
                f"{self.url}/library/sections/{int(lib_key)}/all", params=params,
                headers={"X-Plex-Token": self.token, "Accept": "application/json"}, timeout=60)
            r.raise_for_status()
            mc = r.json().get("MediaContainer", {})
            rows = mc.get("Metadata") or []
            out.extend(_json_item(m) for m in rows)
            start += len(rows)
            total = mc.get("totalSize")
            if not rows or len(rows) < page or (total is not None and start >= int(total)):
                break
        return out, (int(total) if total is not None else None)

    def _fetch_all_json(self, lib_key: str) -> list[Item]:
        return self._page_json(lib_key)[0]

    def _library_size(self, lib_key: str) -> int:
        r = self.session.get(
            f"{self.url}/library/sections/{int(lib_key)}/all",
            params={"type": self._libtype(lib_key), "X-Plex-Container-Start": 0, "X-Plex-Container-Size": 0},
            headers={"X-Plex-Token": self.token, "Accept": "application/json"}, timeout=30)
        r.raise_for_status()
        mc = r.json().get("MediaContainer", {})
        return int(mc.get("totalSize", mc.get("size", 0)))

    def _fetch_changes(self, lib_key: str, since: float):
        """Only what Plex says changed (edited, added or watched) since `since`, plus the total count."""
        since = int(since)
        found: dict = {}
        # Plex's "after" operator is ">>=": the key is "updatedAt>>", then "=", then the value.
        for field in ("updatedAt", "lastViewedAt"):
            try:
                items, _ = self._page_json(lib_key, {f"{field}>>": since})
            except Exception:
                if field == "updatedAt":
                    raise
                continue  # watched changes then wait for the next full read
            for it in items:
                found[it.key] = it
        return list(found.values()), self._library_size(lib_key)

    def search(self, lib_key: str, filters: dict) -> list[Item]:
        found = self._search(lib_key, filters)
        if filters.get("path_contains"):
            found = [i for i in found if matches(i, {"path_contains": filters["path_contains"]})]
        return found

    def _search(self, lib_key: str, filters: dict) -> list[Item]:
        sec = self._section(lib_key)
        adv = plex_filters(filters)
        if not adv:
            return self.all_items(lib_key)
        try:
            return self._search_json(lib_key, sec, adv)
        except (BadRequest, NotFound):
            pass
        except Exception as e:
            log.warning("Fast search failed (%s); using the slow path", e)
        try:
            return [_to_item(p) for p in sec.search(libtype=sec.TYPE, filters=adv, includeGuids=True)]
        except (BadRequest, NotFound) as e:
            # e.g. an actor name Plex doesn't know: fall back to Python filtering.
            log.warning("Plex search failed (%s); filtering locally", e)
            return [i for i in self.all_items(lib_key) if matches(i, filters)]

    def _fetch(self, keys: list[str]) -> list:
        out = []
        for i in range(0, len(keys), 100):  # keep URLs short
            out.extend(self.server.fetchItems([int(k) for k in keys[i:i + 100]]))
        return out

    def _search_json(self, lib_key: str, sec, adv: dict) -> list[Item]:
        """Let Plex do the filtering, read results as JSON and reuse cached items where we can."""
        key = sec._buildSearchKey(libtype=sec.TYPE, filters=adv)  # validates names, raises BadRequest
        cached = {i.key: i for i in self.all_items(lib_key)}
        out, start, page = [], 0, 1000
        while True:
            r = self.session.get(
                f"{self.url}{key}", params={"includeGuids": 1, "X-Plex-Container-Start": start,
                                            "X-Plex-Container-Size": page},
                headers={"X-Plex-Token": self.token, "Accept": "application/json"}, timeout=60)
            r.raise_for_status()
            mc = r.json().get("MediaContainer", {})
            rows = mc.get("Metadata") or []
            for m in rows:
                k = str(m.get("ratingKey"))
                out.append(cached.get(k) or _json_item(m))
            start += len(rows)
            total = mc.get("totalSize")
            if not rows or len(rows) < page or (total is not None and start >= int(total)):
                break
        return out

    def _collection(self, lib_key: str, title: str):
        sec = self._section(lib_key)
        try:
            return sec.collection(title)
        except NotFound:
            return None

    def collection_keys(self, lib_key: str, title: str) -> Optional[list[str]]:
        col = self._collection(lib_key, title)
        if col is None:
            return None
        try:
            r = self.session.get(f"{self.url}/library/collections/{col.ratingKey}/children",
                                 headers={"X-Plex-Token": self.token, "Accept": "application/json"}, timeout=30)
            r.raise_for_status()
            return [str(m.get("ratingKey")) for m in r.json().get("MediaContainer", {}).get("Metadata") or []]
        except Exception:
            return [str(i.ratingKey) for i in col.items()]

    def apply(self, lib_key: str, title: str, items: list[Item], rule: dict) -> dict:
        sec = self._section(lib_key)
        want = [str(i.key) for i in items]
        col = self._collection(lib_key, title)
        mode = rule.get("mode", "sync")
        added = removed = 0
        not_added, not_removed, notes = [], [], []

        if col is None:
            if not want:
                return {"status": "empty", "message": "Nothing matched, so no collection was created."}
            objs = self._fetch(want)
            col = sec.createCollection(title, items=objs)
            added = len(objs)
            created = True
        else:
            created = False
            # Before the titles, so trouble with one title can't stop it.
            self._apply_visibility(col, rule, notes)
            current = col.items()
            have_set, want_set = {str(i.ratingKey) for i in current}, set(want)
            to_add = [k for k in want if k not in have_set]
            to_remove = [i for i in current if str(i.ratingKey) not in want_set] if mode == "sync" else []
            if to_add:
                not_added = self._add_titles(col, self._fetch(to_add))
                added = len(to_add) - len(not_added)
            if to_remove:
                not_removed = self._remove_titles(col, to_remove)
                removed = len(to_remove) - len(not_removed)
            if not want and to_remove and not not_removed:
                try:
                    col.reload()
                except NotFound:  # Plex drops a collection when its last title goes
                    return {"status": "empty", "message": "Nothing matches any more, so the collection is gone from Plex.",
                            "added": 0, "removed": removed, "total": 0}

        col.reload()
        if rule.get("summary") and col.summary != rule["summary"]:
            col.editSummary(rule["summary"])
        if rule.get("sort_title") and col.titleSort != rule["sort_title"]:
            col.editSortTitle(rule["sort_title"])
        if config.MANAGED_LABEL not in [l.tag for l in col.labels]:
            col.addLabel(config.MANAGED_LABEL)

        if rule.get("sort"):
            self._set_order(col, want)

        mode = {"default": -1, "hide": 0, "hide_items": 1, "show_items": 2}.get(rule.get("collection_mode") or "")
        if mode is not None and getattr(col, "collectionMode", None) != mode:
            try:
                col.modeUpdate({-1: "default", 0: "hide", 1: "hideItems", 2: "showItems"}[mode])
            except Exception as e:
                log.warning("Could not set collection mode: %s", e)

        if created:
            self._apply_visibility(col, rule, notes)

        if not_added:
            notes.append(f"Plex wouldn't add {_name_some(not_added)}")
        if not_removed:
            notes.append(f"Plex wouldn't remove {_name_some(not_removed)}")
        if not_added or not_removed:
            notes.append("it's tried again on the next rebuild")
        total = len(want) - len(not_added) + len(not_removed)
        verb = "Created" if created else "Updated"
        message = f"{verb}: {total} items (+{added} / -{removed})"
        if notes:
            message += ". " + "; ".join(notes)
        # Nothing went through and we stopped trying: that's a failed build, not a stubborn title or two.
        failed = len(not_added) + len(not_removed) >= GIVE_UP_AFTER and not (added or removed)
        return {"status": "error" if failed else "ok", "message": message,
                "added": added, "removed": removed, "total": total}

    def _apply_visibility(self, col, rule: dict, notes: list):
        vis = rule.get("visibility") or {}
        if not any(k in vis for k in ("library", "home", "shared")):
            return
        try:
            _retry(lambda: col.visibility().updateVisibility(
                recommended=vis.get("library"), home=vis.get("home"), shared=vis.get("shared")))
        except Exception as e:
            log.warning("Could not set visibility: %s", e)
            notes.append("Plex didn't accept the “Show on” setting")

    def _add_titles(self, col, objs: list) -> list[str]:
        """Add titles in batches. Returns the names of any Plex wouldn't take."""
        failed, in_a_row = [], 0
        for n in range(0, len(objs), ADD_BATCH):
            batch = objs[n:n + ADD_BATCH]
            try:
                _retry(lambda: col.addItems(batch))
                in_a_row = 0
                continue
            except Exception as e:
                log.warning("Couldn't add %d titles to %s at once: %s", len(batch), col.title, e)
            for obj in batch:  # one bad title shouldn't cost the others
                if in_a_row >= GIVE_UP_AFTER:
                    failed.append(obj.title)
                    continue
                try:
                    col.addItems([obj])
                    in_a_row = 0
                except Exception as e:
                    log.warning("Couldn't add %s to %s: %s", obj.title, col.title, e)
                    failed.append(obj.title)
                    in_a_row += 1
        return failed

    def _remove_titles(self, col, objs: list) -> list[str]:
        """Remove titles one by one (Plex has no batch call). Returns the names of any left behind."""
        failed, in_a_row = [], 0
        for obj in objs:
            if in_a_row >= GIVE_UP_AFTER:
                failed.append(obj)
                continue
            try:
                _retry(lambda: col.removeItems([obj]))
                in_a_row = 0
            except NotFound:
                in_a_row = 0  # already gone
            except Exception as e:
                log.warning("Couldn't remove %s from %s: %s", obj.title, col.title, e)
                failed.append(obj)
                in_a_row += 1
        if failed:
            try:  # Plex sometimes reports an error after doing the work
                fresh = self.server.fetchItem(col.ratingKey)  # col remembers its old list
                left = {str(i.ratingKey) for i in fresh.items()}
                failed = [o for o in failed if str(o.ratingKey) in left]
            except Exception as e:
                log.warning("Couldn't re-check %s: %s", col.title, e)
        return [o.title for o in failed]

    def _set_order(self, col, want: list[str]):
        """Put the collection in the order Shelfwise chose (custom sort)."""
        if len(want) > 300:
            return  # one request per item: skip for very large collections
        try:
            if col.collectionSort != 2:
                col.sortUpdate("custom")
            current = [str(i.ratingKey) for i in col.items()]
            if current[: len(want)] == want:
                return
            by_key = {str(i.ratingKey): i for i in col.items()}
            prev = None
            for k in want:
                obj = by_key.get(k)
                if obj is None:
                    continue
                col.moveItem(obj, after=prev)
                prev = obj
        except Exception as e:
            log.warning("Could not reorder collection: %s", e)

    def set_sort_title(self, lib_key: str, title: str, sort_title: str) -> bool:
        col = self._collection(lib_key, title)
        if col is None:
            return False
        if col.titleSort != sort_title:
            col.editSortTitle(sort_title)
        return True

    def set_visibility(self, lib_key: str, title: str, vis: dict) -> bool:
        col = self._collection(lib_key, title)
        if col is None:
            return False
        col.visibility().updateVisibility(recommended=vis.get("library"), home=vis.get("home"),
                                          shared=vis.get("shared"))
        return True

    def get_visibility(self, lib_key: str, title: str) -> Optional[dict]:
        col = self._collection(lib_key, title)
        if col is None:
            return None
        hub = col.visibility()
        return {"library": bool(hub.promotedToRecommended), "home": bool(hub.promotedToOwnHome),
                "shared": bool(hub.promotedToSharedHome)}

    def collection_thumb(self, lib_key: str, title: str) -> Optional[str]:
        col = self._collection(lib_key, title)
        return getattr(col, "thumb", None) if col is not None else None

    def upload_poster(self, lib_key: str, title: str, data: bytes) -> bool:
        import tempfile
        col = self._collection(lib_key, title)
        if col is None:
            return False
        with tempfile.NamedTemporaryFile(suffix=".jpg") as tmp:
            tmp.write(data)
            tmp.flush()
            col.uploadPoster(filepath=tmp.name)
        try:
            col.lockPoster()  # so Plex doesn't swap it back
        except Exception:
            pass
        return True

    def delete_collection(self, lib_key: str, title: str) -> bool:
        col = self._collection(lib_key, title)
        if col is None:
            return False
        col.delete()
        return True

    def image(self, path: str, width: int = 300) -> tuple[bytes, str]:
        q = urllib.parse.urlencode({"width": width, "height": int(width * 1.5), "minSize": 1, "upscale": 1,
                                    "url": path})
        r = self.session.get(f"{self.url}/photo/:/transcode?{q}",
                             headers={"X-Plex-Token": self.token}, timeout=15)
        r.raise_for_status()
        return r.content, r.headers.get("Content-Type", "image/jpeg")

    def plex_collections(self, lib_key: str) -> list[dict]:
        out = []
        for c in self._section(lib_key).collections():
            c._autoReload = False
            labels = [l.tag for l in (getattr(c, "labels", None) or [])]
            out.append({"title": c.title, "count": c.childCount, "smart": bool(c.smart),
                        "managed": config.MANAGED_LABEL in labels})
        return out
