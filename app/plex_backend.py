"""Real Plex backend built on python-plexapi."""
from __future__ import annotations

import logging
import re
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import Callable, Optional

import requests
from plexapi.exceptions import BadRequest, NotFound, PlexApiException
from plexapi.server import PlexServer

from . import config, networks, progress
from .backend import Backend
from .media import Item, Library, clean_filters, matches

log = logging.getLogger("shelfwise.plex")

ADD_AT_ONCE = 50           # titles per request when filling a collection
WRITE_TIMEOUT = 120        # seconds to let Plex finish a change
CONNECT_TIMEOUT = 5        # seconds to get through to Plex at all
AWAY_FOR = 10              # seconds to leave Plex alone after it couldn't be reached
BUSY_WAITS = (3, 10, 30)   # seconds to wait before trying a change again


class PlexBusy(Exception):
    """Plex kept failing or not answering, even after waiting."""


class PlexAway(requests.ConnectTimeout):
    """Not asked, because Plex couldn't be reached a moment ago."""


def is_busy(e: Exception) -> bool:
    """Whether Plex answered with a server error or took too long, so waiting may help."""
    if isinstance(e, requests.HTTPError):
        return e.response is not None and e.response.status_code >= 500
    return isinstance(e, requests.Timeout) or (isinstance(e, BadRequest) and str(e).startswith("(5"))


def error_text(e: Exception) -> str:
    """A build error in plain words, without the long request address Plex errors come with."""
    if isinstance(e, requests.ConnectionError) or isinstance(e.__cause__, requests.ConnectionError):
        return "Couldn't reach Plex. Check that it's running."
    if isinstance(e, PlexBusy) or is_busy(e):
        return "Plex was too busy to finish. What went through is kept, and the next build does the rest."
    if isinstance(e, PlexApiException):
        return f"Plex answered with an error: {str(e).split(';')[0][:200]}"
    return f"{e.__class__.__name__}: {e}"


class _Turns:
    """A lock that lets everyone in, in the order they came. With a plain lock, a build moving
    hundreds of titles could keep the others waiting until it's done."""

    def __init__(self):
        self._cond = threading.Condition()
        self._next = self._now = 0

    def __enter__(self):
        with self._cond:
            mine = self._next
            self._next += 1
            while self._now != mine:
                self._cond.wait()

    def __exit__(self, *exc):
        with self._cond:
            self._now += 1
            self._cond.notify_all()


_turns = _Turns()  # shared by every connection to Plex


class PlexSession(requests.Session):
    """Sends changes to Plex one at a time. Plex can only save one at once, and answers with an error
    or not at all when a big one has to wait for others. Reading still happens side by side.

    When the machine Plex runs on is off, every request would wait for an answer that never comes, and a
    page needs dozens. So after one couldn't get through, reads fail right away for a few seconds."""

    def __init__(self):
        super().__init__()
        self._away_until = 0.0
        self._away_lock = threading.Lock()

    def request(self, method, url, even_if_away=False, **kwargs):
        if method.upper() in ("GET", "HEAD", "OPTIONS"):
            with self._away_lock:
                if self._away_until and not even_if_away:
                    if time.time() < self._away_until:
                        raise PlexAway("Plex can't be reached")
                    self._away_until = time.time() + AWAY_FOR  # this one looks again; others don't wait for it
            return self._send(method, url, **kwargs)
        kwargs["timeout"] = max(kwargs.get("timeout") or 0, WRITE_TIMEOUT)
        with _turns:
            return self._send(method, url, **kwargs)

    def _send(self, method, url, **kwargs):
        t = kwargs.get("timeout")
        if isinstance(t, (int, float)):
            kwargs["timeout"] = (min(t, CONNECT_TIMEOUT), t)
        started = time.time()
        try:
            r = super().request(method, url, **kwargs)
        except requests.ConnectionError as e:
            # Only when it took a while: a Plex that's restarting says no at once, and is back soon.
            no_way_in = isinstance(e, requests.ConnectTimeout) or "NewConnectionError" in str(e)
            self._away_until = time.time() + AWAY_FOR if no_way_in and time.time() - started >= 1 else 0.0
            raise
        except requests.RequestException:
            self._away_until = 0.0  # it got through, just not in time
            raise
        self._away_until = 0.0
        return r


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
        parts.append({"year>>": int(f["year_min"]) - 1})  # Plex only has "greater than" / "less than"
    if "year_max" in f:
        parts.append({"year<<": int(f["year_max"]) + 1})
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
        # a little lower, as Plex means "greater than"; search() then keeps exactly what was asked for
        parts.append({"audienceRating>>": max(0.0, round(float(f["min_rating"]) - 0.1, 2))})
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
        self.session = PlexSession()
        self._hubs: dict = {}
        self._hubs_lock = threading.Lock()
        self.server = PlexServer(self.url, token, session=self.session, timeout=timeout)

    def server_name(self) -> str:
        return self.server.friendlyName

    def reachable(self) -> bool:
        try:
            return self.session.get(f"{self.url}/identity", headers={"X-Plex-Token": self.token}, timeout=10,
                                    even_if_away=True).ok
        except Exception:
            return False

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

    # Networks: Plex lists the ones in a library with a ready-made address for the shows of each.
    def _network_paths(self, lib_key: str) -> Optional[dict[str, str]]:
        """{name: address}, or None if this library can't be filtered by network."""
        cache = self.__dict__.setdefault("_networks", {})
        hit = cache.get(str(lib_key))
        if hit and time.time() - hit[0] < 600:
            return hit[1]
        paths = None
        sec = self._section(lib_key)
        if sec.TYPE == "show":
            try:
                paths = {c.title: c.fastKey or f"/library/sections/{int(lib_key)}/all?network={c.key}"
                         for c in sec.listFilterChoices("network") if c.title}
            except NotFound:
                pass  # an older agent: no such filter
        cache[str(lib_key)] = (time.time(), paths)
        return paths

    def _network_rows(self, path: str, start: int = 0, size: int = 1000) -> dict:
        r = self.session.get(f"{self.url}{path}",
                             params={"type": 2, "X-Plex-Container-Start": start, "X-Plex-Container-Size": size},
                             headers={"X-Plex-Token": self.token, "Accept": "application/json"}, timeout=60)
        r.raise_for_status()
        return r.json().get("MediaContainer", {})

    def networks(self, lib_key: str) -> Optional[list[str]]:
        paths = self._network_paths(lib_key)
        return None if paths is None else sorted(paths, key=str.lower)

    def network_counts(self, lib_key: str) -> dict[str, int]:
        """One small question per network, so the answer is kept for a few hours."""
        cache = self.__dict__.setdefault("_network_counts", {})
        hit = cache.get(str(lib_key))
        if hit and time.time() - hit[0] < 6 * 3600:
            return hit[1]
        big = {networks.norm(n) for _, names in networks.MAJOR for n in names}
        paths = sorted((self._network_paths(lib_key) or {}).items(), key=lambda p: networks.norm(p[0]) not in big)[:300]

        def count(p):
            mc = self._network_rows(p[1], size=0)
            return p[0], int(mc.get("totalSize", mc.get("size", 0)))
        with ThreadPoolExecutor(max_workers=6) as pool:
            counts = dict(pool.map(count, paths))
        cache[str(lib_key)] = (time.time(), counts)
        return counts

    def network_keys(self, lib_key: str, names: list[str]) -> set[str]:
        wanted = {networks.norm(n) for n in names}
        keys: set = set()
        for name, path in (self._network_paths(lib_key) or {}).items():
            if networks.norm(name) not in wanted:
                continue
            start = 0
            while True:
                mc = self._network_rows(path, start)
                rows = mc.get("Metadata") or []
                keys.update(str(m.get("ratingKey")) for m in rows)
                start += len(rows)
                if not rows or start >= int(mc.get("totalSize", start)):
                    break
        return keys

    def invalidate(self, lib_key: Optional[str] = None):
        super().invalidate(lib_key)
        for cache in (self.__dict__.get("_networks", {}), self.__dict__.get("_network_counts", {})):
            cache.clear()

    def search(self, lib_key: str, filters: dict) -> list[Item]:
        found = self.only_networks(lib_key, self._search(lib_key, filters), filters)
        exact = {k: filters[k] for k in ("path_contains", "year_min", "year_max", "min_rating") if filters.get(k)}
        if exact:
            found = [i for i in found if matches(i, exact)]
        return found

    def _search(self, lib_key: str, filters: dict) -> list[Item]:
        sec = self._section(lib_key)
        if clean_filters(filters).get("studio"):
            # Plex refuses names it doesn't have, and a studio can be listed here under several
            want = {n.lower() for n in _as_list(clean_filters(filters)["studio"])}
            have = list(dict.fromkeys(i.studio for i in self.all_items(lib_key) if i.studio and i.studio.lower() in want))
            if not have:
                return []
            filters = {**filters, "studio": have}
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
        to_add: list[str] = []
        gone: list[str] = []
        stuck: list[str] = []

        if col is None:
            if not want:
                return {"status": "empty", "message": "Nothing matched, so no collection was created."}
            progress.report(35, "Adding titles")
            started = time.time()
            first = self._fetch(want[:ADD_AT_ONCE])
            half_made: list = []

            def already_there():
                # Plex can answer with an error and still make it; making it again would leave two
                half_made[:] = [c for c in [self._collection(lib_key, title)] if c is not None]
                return bool(half_made)

            col = self._patiently(title, lambda: sec.createCollection(title, items=first), already_there)
            have = {str(i.ratingKey) for i in first}
            if half_made:
                col = half_made[0]
                have = set(self.collection_keys_for(col))
            self._add(col, [k for k in want if k not in have])
            filled = time.time()
            progress.report(60)
            added = len(want)
            created = True
        else:
            created = False
            have = [str(i.ratingKey) for i in col.items()]
            have_set, want_set = set(have), set(want)
            to_add = [k for k in want if k not in have_set]
            to_remove = [k for k in have if k not in want_set] if mode == "sync" else []
            if to_add:
                progress.report(35, "Adding titles")
                self._add(col, to_add)
                added = len(to_add)
            if to_remove:
                progress.report(55, "Removing titles")
                removed, stuck = self._remove(col, to_remove, gone)
            progress.report(60)

        col.reload()
        if rule.get("summary") and col.summary != rule["summary"]:
            self._patiently(title, lambda: col.editSummary(rule["summary"]))
        if rule.get("sort_title") and col.titleSort != rule["sort_title"]:
            self._patiently(title, lambda: col.editSortTitle(rule["sort_title"]))
        if config.MANAGED_LABEL not in [l.tag for l in col.labels]:
            self._patiently(title, lambda: col.addLabel(config.MANAGED_LABEL))

        ordered = self._set_order(col, want) if rule.get("sort") else True
        if created:
            log.info("Created '%s': added %d titles in %.0f seconds, put them in order in %.0f seconds",
                     title, len(want), filled - started, time.time() - filled)

        mode = {"default": -1, "hide": 0, "hide_items": 1, "show_items": 2}.get(rule.get("collection_mode") or "")
        if mode is not None and getattr(col, "collectionMode", None) != mode:
            try:
                col.modeUpdate({-1: "default", 0: "hide", 1: "hideItems", 2: "showItems"}[mode])
            except Exception as e:
                log.warning("Could not set collection mode: %s", e)

        vis = rule.get("visibility") or {}
        home_new = False
        if any(k in vis for k in ("library", "home", "shared")):
            try:
                hub = col.visibility()
                is_now = {"library": bool(hub.promotedToRecommended), "home": bool(hub.promotedToOwnHome),
                          "shared": bool(hub.promotedToSharedHome)}
                if any(k in is_now and bool(v) != is_now[k] for k, v in vis.items()):
                    hub.updateVisibility(recommended=vis.get("library"), home=vis.get("home"),
                                         shared=vis.get("shared"))
                    home_new = bool(vis.get("home") or vis.get("shared")) and not (is_now["home"] or is_now["shared"])
            except Exception as e:  # older servers
                log.warning("Could not set visibility: %s", e)

        verb = "Created" if created else "Updated"
        msg = f"{verb}: {len(want)} items (+{added} / -{removed})"
        if stuck:
            n = len(stuck)
            msg += (f", couldn't remove {n} title{'s' if n > 1 else ''} (Plex refused; "
                    f"it may have been replaced or be in Plex's trash: {', '.join(stuck[:5])})")
        if not ordered:
            msg += ", couldn't finish the order (the next build does the rest)"
        return {"status": "ok", "message": msg,
                "added": added, "removed": removed, "total": len(want), "stuck": stuck,
                "created": created, "added_keys": to_add, "removed_keys": gone, "home_new": home_new}

    def _patiently(self, title: str, send: Callable, done: Optional[Callable] = None):
        """Make a change in Plex. If Plex is busy, wait and try again.

        done: checks whether the change went through after all, so it isn't made twice."""
        check = False  # don't send again until we could check
        for wait in (*BUSY_WAITS, None):
            try:
                if check and done():
                    return None
                check = False
                return send()
            except Exception as e:
                if not is_busy(e):
                    raise
                check = done is not None
                if wait is None:
                    raise PlexBusy(f"Plex stayed busy while building '{title}'") from e
                log.warning("Plex was busy while building '%s' (%s); trying again in %d seconds", title,
                            str(e).split(";")[0][:120], wait)
            time.sleep(wait)

    def _add(self, col, keys: list[str]):
        """Add titles in small groups, so other builds get a turn and no single request is huge."""
        for i in range(0, len(keys), ADD_AT_ONCE):
            left = self._fetch(keys[i:i + ADD_AT_ONCE])

            def all_in():
                have = set(self.collection_keys_for(col))
                left[:] = [o for o in left if str(o.ratingKey) not in have]
                return not left

            self._patiently(col.title, lambda: col.addItems(left), all_in)
            progress.report(0, lo=35, hi=55, done=i + ADD_AT_ONCE, total=len(keys))

    def _remove(self, col, keys: list[str], gone: Optional[list] = None) -> tuple[int, list[str]]:
        """Remove titles from a collection. If Plex refuses, retry once per title, then skip
        the ones it still won't remove so one broken entry doesn't fail the whole build.

        `gone` collects the keys that were removed."""
        gone = [] if gone is None else gone
        try:
            col.removeItems(self._fetch(keys))
            gone.extend(keys)
            return len(keys), []
        except Exception as e:
            log.warning("Removing %d titles from '%s' failed (%s); trying one at a time", len(keys), col.title, e)
        removed, stuck = 0, []
        for k in keys:
            ok = False
            for attempt in range(2):
                try:
                    current = {str(i.ratingKey) for i in col.items()} if attempt else None
                    if current is not None and k not in current:
                        ok = True  # already gone
                        break
                    self._remove_one(col, k)
                    ok = True
                    break
                except Exception as e:
                    last = e
            if ok:
                removed += 1
                gone.append(k)
            else:
                log.warning("Plex would not remove item %s from '%s': %s", k, col.title, last)
                stuck.append(self._label(k))
        return removed, stuck

    def _remove_one(self, col, key: str):
        """Remove by key straight away, so it works even if Plex can't load the title any more."""
        r = self.session.delete(f"{self.url}/library/collections/{col.ratingKey}/items/{key}",
                                headers={"X-Plex-Token": self.token}, timeout=30)
        r.raise_for_status()

    def _label(self, key: str) -> str:
        with self._cache_lock:
            libs = [v[1] for v in self._cache.values()]
        for items in libs:
            for i in items:
                if str(i.key) == key:
                    return f"{i.title} ({i.year})" if getattr(i, "year", None) else i.title
        return f"item {key}"

    def _set_order(self, col, want: list[str]) -> bool:
        """Put the collection in the order Shelfwise chose (custom sort). False if it couldn't finish.

        Only titles that are out of place are moved, one request each, so even big
        collections usually need few moves after the first build."""
        try:
            if getattr(col, "collectionSort", None) != 2:
                self._patiently(col.title, lambda: col.sortUpdate("custom"))
            current = self.collection_keys_for(col)
            moves = plan_moves(current, want)
            if not moves:
                return True
            log.info("Reordering '%s': moving %d of %d titles", col.title, len(moves), len(want))
            progress.report(62, "Putting titles in order")
            for n, (key, after) in enumerate(moves, 1):
                params = {"after": after} if after else {}
                self._patiently(col.title, lambda: self._move(col, key, params))
                if n % 5 == 0:
                    progress.report(0, lo=62, hi=88, done=n, total=len(moves))
        except Exception as e:
            log.warning("Could not reorder collection '%s': %s", getattr(col, "title", "?"), e)
            return False
        return True

    def _move(self, col, key: str, params: dict):
        r = self.session.put(f"{self.url}/library/collections/{col.ratingKey}/items/{key}/move",
                             params=params, headers={"X-Plex-Token": self.token}, timeout=30)
        r.raise_for_status()

    def collection_keys_for(self, col) -> list[str]:
        try:
            r = self.session.get(f"{self.url}/library/collections/{col.ratingKey}/children",
                                 headers={"X-Plex-Token": self.token, "Accept": "application/json"}, timeout=60)
            r.raise_for_status()
            return [str(m.get("ratingKey")) for m in r.json().get("MediaContainer", {}).get("Metadata") or []]
        except Exception:
            return [str(i.ratingKey) for i in col.items()]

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
            self._patiently(title, lambda: col.uploadPoster(filepath=tmp.name))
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

    def foreign(self, lib_key: str, names: list[str]) -> list[dict]:
        """Collections with these names that don't have the Shelfwise label."""
        by_name = {n.strip().lower(): n for n in names}
        if len(by_name) == 1:
            col = self._collection(lib_key, names[0])
            cols = [col] if col is not None else []
        else:
            cols = [c for c in self._section(lib_key).collections() if c.title.lower() in by_name]

        def look(c):
            c.reload()  # lists leave the labels out
            if config.MANAGED_LABEL in [l.tag for l in c.labels]:
                return None
            return {"name": by_name.get(c.title.lower(), c.title), "count": int(c.childCount or 0), "smart": bool(c.smart)}
        with ThreadPoolExecutor(max_workers=6) as pool:
            return [x for x in pool.map(look, cols) if x]

    def copy_of(self, lib_key: str, title: str) -> tuple[dict, Optional[bytes]]:
        """Everything a build changes, to put it back later."""
        col = self._collection(lib_key, title)
        col.reload()
        data = {"title": col.title, "keys": self.collection_keys_for(col), "summary": col.summary or "",
                "sort_title": col.titleSort or "", "order": getattr(col, "collectionSort", None),
                "mode": getattr(col, "collectionMode", None), "thumb": getattr(col, "thumb", None)}
        try:
            hub = col.visibility()
            data["visibility"] = {"library": bool(hub.promotedToRecommended), "home": bool(hub.promotedToOwnHome),
                                  "shared": bool(hub.promotedToSharedHome)}
        except Exception as e:  # older servers
            log.info("Couldn't read where '%s' is shown: %s", title, e)
        poster = None
        if data["thumb"]:
            try:
                poster = self.image(data["thumb"], 1000)[0]
            except Exception as e:
                log.warning("Couldn't save the poster of '%s': %s", title, e)
        return data, poster

    def put_back(self, lib_key: str, data: dict, poster: Optional[bytes]) -> int:
        """Make a collection like the saved copy again. Returns how many titles it has."""
        title = data["title"]
        custom = data.get("order") == 2
        items = [SimpleNamespace(key=k) for k in data["keys"]]
        modes = {-1: "default", 0: "hide", 1: "hide_items", 2: "show_items"}
        self.apply(lib_key, title, items, {
            "mode": "sync", "sort": "source" if custom else None, "sort_title": data.get("sort_title"),
            "collection_mode": modes.get(data.get("mode")), "visibility": data.get("visibility") or {}})
        col = self._collection(lib_key, title)
        if col is None:
            raise RuntimeError("None of its titles are in your library any more.")
        col.reload()
        if (col.summary or "") != data.get("summary", ""):
            self._patiently(title, lambda: col.editSummary(data.get("summary", "")))
        if not custom and getattr(col, "collectionSort", None) != data.get("order") and data.get("order") in (0, 1):
            self._patiently(title, lambda: col.sortUpdate(("release", "alpha")[data["order"]]))
        now = getattr(col, "thumb", None) or ""
        if poster and now != data.get("thumb") and "/composite/" not in now:  # Plex redraws composites itself
            self.upload_poster(lib_key, title, poster)
        self._patiently(title, lambda: col.removeLabel(config.MANAGED_LABEL))  # last: now it isn't ours
        return len(self.collection_keys_for(col))

    def plex_collections(self, lib_key: str) -> list[dict]:
        out = []
        for c in self._section(lib_key).collections():
            c._autoReload = False
            labels = [l.tag for l in (getattr(c, "labels", None) or [])]
            out.append({"key": str(c.ratingKey), "title": c.title, "count": c.childCount, "smart": bool(c.smart),
                        "thumb": getattr(c, "thumb", None), "managed": config.MANAGED_LABEL in labels})
        return out

    # ---- rows on the Home screen
    def _manage(self, lib_key: str, rest: str = "") -> str:
        return f"/hubs/sections/{int(lib_key)}/manage{rest}"

    def home_rows(self, lib_key: str) -> list[dict]:
        out = []
        for h in self.server.query(self._manage(lib_key)):
            a = h.attrib
            if not a.get("identifier"):
                continue
            col = re.fullmatch(r"custom\.collection\.\d+\.(\d+)", a["identifier"])
            out.append({"id": a["identifier"], "title": a.get("title") or a["identifier"], "key": col and col[1],
                        "library": a.get("promotedToRecommended") == "1", "home": a.get("promotedToOwnHome") == "1",
                        "shared": a.get("promotedToSharedHome") == "1"})
        return out

    def set_home_row(self, lib_key: str, row_id: str, title: str, vis: dict) -> None:
        params = {"promotedToRecommended": int(vis["library"]), "promotedToOwnHome": int(vis["home"]),
                  "promotedToSharedHome": int(vis["shared"])}
        col = re.fullmatch(r"custom\.collection\.\d+\.(\d+)", row_id)
        if col:  # adds the row if it isn't there yet
            path, method, params["metadataItemId"] = self._manage(lib_key), self.session.post, col[1]
        else:
            path, method = self._manage(lib_key, "/" + urllib.parse.quote(row_id)), self.session.put
        self._patiently(title, lambda: self.server.query(path, method=method, params=params))

    def move_home_row(self, lib_key: str, row_id: str, after: Optional[str]) -> None:
        # Not /manage/move, as Plex's documentation says: that one answers but does nothing.
        path = self._manage(lib_key, f"/{urllib.parse.quote(row_id)}/move")

        def put(after):
            self._patiently(row_id, lambda: self.server.query(path, method=self.session.put,
                                                              params={"after": after} if after else None))
        if after:
            return put(after)
        # Without `after` it would land above Continue Watching. Plex leaves that one out of its list, but does
        # accept its name here (found by Kometa, their #4131).
        try:
            put({"movie": "movie.inprogress", "show": "tv.ondeck"}.get(self._section(lib_key).type))
        except (BadRequest, NotFound) as e:
            log.info("Plex didn't take Continue Watching as a neighbor (%s); moving the row to the top", str(e)[:120])
            put(None)

    def plex_pass(self) -> Optional[bool]:
        return getattr(self.server, "myPlexSubscription", None)

    def _get_items(self, path: str, n: int, **params) -> dict:
        r = self.session.get(f"{self.url}{path}", params=params, timeout=20, headers={
            "X-Plex-Token": self.token, "Accept": "application/json", "X-Plex-Container-Start": "0",
            "X-Plex-Container-Size": str(n)})
        r.raise_for_status()
        return r.json().get("MediaContainer", {})

    def home_items(self, lib_key: Optional[str], row_id: str, n: int) -> list:
        def art(m):
            return m.get("grandparentThumb") if m.get("type") == "episode" else m.get("thumb")

        if row_id == "continue":
            return [art(m) for m in self._get_items("/hubs/continueWatching/items", n).get("Metadata") or []]
        col = re.fullmatch(r"custom\.collection\.\d+\.(\d+)", row_id)
        if col:
            return [art(m) for m in self._get_items(f"/library/collections/{col[1]}/children", n).get("Metadata") or []]
        for h in self._plex_hubs(lib_key):
            name = str(h.get("hubIdentifier") or "")
            if (name == row_id or name.startswith(row_id + ".")) and h.get("Metadata"):
                return [art(m) for m in h["Metadata"]]
        from . import home_screen
        return home_screen.guess(self, lib_key, row_id, n)

    def _plex_hubs(self, lib_key: str) -> list:
        """The rows Plex shows now, with what's in them. Kept for a minute, as the page asks row by row."""
        with self._hubs_lock:
            hit = self._hubs.get(str(lib_key))
            if not hit or time.time() - hit[0] > 60:
                hubs = []
                for path, params in (("/hubs/promoted", {"contentDirectoryID": lib_key, "pinnedContentDirectoryID": lib_key}),
                                     (f"/hubs/sections/{int(lib_key)}", {})):
                    try:
                        hubs += self._get_items(path, 50, count=12, **params).get("Hub") or []
                    except Exception as e:
                        log.info("Couldn't read %s: %s", path, e)
                hit = self._hubs[str(lib_key)] = (time.time(), hubs)
            return hit[1]


def plan_moves(current: list[str], want: list[str]) -> list[tuple[str, "str | None"]]:
    """The fewest moves that put `current` in `want` order: (key, after_key or None for first).

    Titles already in the right relative order (the longest run of them) stay put."""
    pos = {k: i for i, k in enumerate(want)}
    seq = [k for k in current if k in pos]
    # longest increasing subsequence of target positions, by patience sorting
    tails, tails_idx, prev = [], [], [None] * len(seq)
    import bisect
    for i, k in enumerate(seq):
        p = pos[k]
        j = bisect.bisect_left(tails, p)
        if j == len(tails):
            tails.append(p); tails_idx.append(i)
        else:
            tails[j] = p; tails_idx[j] = i
        prev[i] = tails_idx[j - 1] if j else None
    keep = set()
    i = tails_idx[-1] if tails_idx else None
    while i is not None:
        keep.add(seq[i]); i = prev[i]
    present = set(seq)
    moves = []
    for n, k in enumerate(want):
        if k in present and k not in keep:
            after = next((want[m] for m in range(n - 1, -1, -1) if want[m] in present), None)
            moves.append((k, after))
    return moves

