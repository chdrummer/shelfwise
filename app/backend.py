"""Backend interface shared by the real Plex backend and the demo backend."""
from __future__ import annotations

import dataclasses
import gzip
import json
import logging
import os
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Optional

from . import config, networks
from .media import Item, Library, clean_filters, matches

log = logging.getLogger("shelfwise")

CACHE_SECONDS = 300          # how old the in-memory copy may get before a background check
FULL_RELOAD_SECONDS = 6 * 3600  # a complete re-read now and then catches anything a quick check misses
CHANGE_MARGIN = 900          # look back a little further than needed, in case clocks differ
DISK_VERSION = 1
_ITEM_FIELDS = {f.name for f in dataclasses.fields(Item)}


class Backend:
    name = "base"
    demo = False

    def __init__(self):
        self._cache: dict = {}
        self._cache_lock = threading.Lock()
        self._loading: dict = {}
        self._refreshing: set = set()
        self._options: dict = {}
        self._sync: dict = {}  # lib_key -> {"checked": ts, "full": ts}
        self._need_full: set = set()

    # -- to implement -------------------------------------------------------
    def server_name(self) -> str: ...
    def libraries(self) -> list[Library]: ...
    def reachable(self) -> bool:
        """Whether the server answers right now."""
        return True
    def _fetch_all(self, lib_key: str) -> list[Item]: ...
    def collection_keys(self, lib_key: str, title: str) -> Optional[list[str]]: ...
    def apply(self, lib_key: str, title: str, items: list[Item], rule: dict) -> dict: ...
    def delete_collection(self, lib_key: str, title: str) -> bool: ...
    def set_sort_title(self, lib_key: str, title: str, sort_title: str) -> bool: ...
    def upload_poster(self, lib_key: str, title: str, data: bytes) -> bool: ...
    def collection_thumb(self, lib_key: str, title: str) -> Optional[str]: ...
    def set_visibility(self, lib_key: str, title: str, vis: dict) -> bool: ...
    def image(self, path: str, width: int = 300) -> tuple[bytes, str]: ...
    def plex_collections(self, lib_key: str) -> list[dict]: ...
    # Rows on the Home screen (see home_screen.py): {id, title, key (of a collection), library, home, shared}
    def home_rows(self, lib_key: str) -> list[dict]: ...
    def set_home_row(self, lib_key: str, row_id: str, title: str, vis: dict) -> None: ...
    # after=None: first, just below Continue Watching
    def move_home_row(self, lib_key: str, row_id: str, after: Optional[str]) -> None: ...
    def home_items(self, lib_key: Optional[str], row_id: str, n: int) -> list: ...
    def plex_pass(self) -> Optional[bool]:
        """Collections on Home need one. None: can't tell."""
        return None
    @staticmethod
    def home_id(lib_key: str, collection_key: str) -> str:
        """What Plex calls the row of a collection."""
        return f"custom.collection.{lib_key}.{collection_key}"
    # Collections Shelfwise didn't make (see originals.py)
    def foreign(self, lib_key: str, names: list[str]) -> list[dict]: ...
    def copy_of(self, lib_key: str, title: str) -> tuple[dict, Optional[bytes]]: ...
    def put_back(self, lib_key: str, data: dict, poster: Optional[bytes]) -> int: ...

    # Optional: lets the library be saved to disk and updated in small steps.
    def cache_id(self) -> Optional[str]:
        """A stable id for this server, or None to keep the library in memory only."""
        return None

    def _fetch_changes(self, lib_key: str, since: float) -> Optional[tuple[list[Item], int]]:
        """Items added or changed since `since`, plus the library's total count. None = not supported."""
        return None

    # -- shared helpers -----------------------------------------------------
    def library(self, lib_key: str) -> Optional[Library]:
        for lib in self.libraries():
            if str(lib.key) == str(lib_key) or lib.title == lib_key:
                return lib
        return None

    def library_sizes(self) -> dict[str, int]:
        """How many titles each library has, for the ones already loaded. Never reads from Plex."""
        with self._cache_lock:
            return {str(k): len(v[1]) for k, v in self._cache.items()}

    def all_items(self, lib_key: str, fresh: bool = False) -> list[Item]:
        """The whole library, cached in memory and on disk.

        A saved copy is returned at once and brought up to date in the background."""
        lib_key = str(lib_key)
        with self._cache_lock:
            hit = self._cache.get(lib_key)
        if hit is None and not fresh:
            hit = self._load_disk(lib_key)
            if hit is not None:
                self._refresh_async(lib_key)
                return hit[1]
        if hit and not fresh:
            if time.time() - hit[0] >= CACHE_SECONDS:
                self._refresh_async(lib_key)
            return hit[1]
        return self._load(lib_key)

    def _load(self, lib_key: str) -> list[Item]:
        # one loader per library at a time; others wait for its result
        with self._cache_lock:
            lock = self._loading.setdefault(lib_key, threading.Lock())
        with lock:
            with self._cache_lock:
                hit = self._cache.get(lib_key)
            if hit and time.time() - hit[0] < 5:
                return hit[1]
            items = self._update(lib_key, hit[1] if hit else None)
            with self._cache_lock:
                if items is not (hit[1] if hit else None):
                    self._options.pop(lib_key, None)
                self._cache[lib_key] = (time.time(), items)
            return items

    def _update(self, lib_key: str, prev: Optional[list[Item]]) -> list[Item]:
        """Bring the library up to date: a quick check for changes when possible, else a full read."""
        now = time.time()
        sync = self._sync.get(lib_key) or {}
        quick_ok = (prev is not None and lib_key not in self._need_full and sync.get("checked")
                    and now - sync.get("full", 0) < FULL_RELOAD_SECONDS)
        if quick_ok:
            try:
                res = self._fetch_changes(lib_key, sync["checked"] - CHANGE_MARGIN)
            except Exception as e:
                log.info("Quick library check failed (%s); reading it all", e)
                res = None
            if res is not None:
                changed, total = res
                if changed:
                    merged = {i.key: i for i in prev}
                    for it in changed:
                        merged[it.key] = it
                    items = list(merged.values())
                else:
                    items = prev
                if len(items) == total:  # nothing removed, so the merge is complete
                    self._sync[lib_key] = {"checked": now, "full": sync.get("full", now)}
                    if changed:
                        self._save_disk(lib_key, items)
                    return items
        items = self._fetch_all(lib_key)
        self._need_full.discard(lib_key)
        self._sync[lib_key] = {"checked": now, "full": now}
        self._save_disk(lib_key, items)
        return items

    def _refresh_async(self, lib_key: str):
        with self._cache_lock:
            if lib_key in self._refreshing:
                return
            self._refreshing.add(lib_key)

        def run():
            try:
                self._load(lib_key)
            except Exception as e:
                log.info("Background library refresh failed: %s", e)
            finally:
                with self._cache_lock:
                    self._refreshing.discard(lib_key)
        threading.Thread(target=run, daemon=True).start()

    # -- saved copy on disk -------------------------------------------------
    def _disk_path(self, lib_key: str) -> Optional[Path]:
        try:
            cid = self.cache_id()
        except Exception:
            cid = None
        if not cid:
            return None
        safe = "".join(c for c in f"{cid}-{lib_key}" if c.isalnum() or c in "-_")
        return Path(config.CONFIG_DIR) / "cache" / "library" / f"{safe}.json.gz"

    def _save_disk(self, lib_key: str, items: list[Item]):
        path = self._disk_path(lib_key)
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            sync = self._sync.get(lib_key) or {}
            data = {"version": DISK_VERSION, "checked": sync.get("checked"), "full": sync.get("full"),
                    "items": [dataclasses.asdict(i) for i in items]}
            tmp = path.with_suffix(".tmp")
            with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=5) as f:
                json.dump(data, f, separators=(",", ":"))
            os.replace(tmp, path)
        except Exception as e:
            log.warning("Couldn't save the library to disk: %s", e)

    def _load_disk(self, lib_key: str):
        path = self._disk_path(lib_key)
        if path is None or not path.exists():
            return None
        try:
            with gzip.open(path, "rt", encoding="utf-8") as f:
                data = json.load(f)
            if data.get("version") != DISK_VERSION:
                return None
            items = [Item(**{k: v for k, v in d.items() if k in _ITEM_FIELDS}) for d in data["items"]]
        except Exception as e:
            log.warning("Ignoring the saved library (%s)", e)
            return None
        with self._cache_lock:
            if lib_key in self._cache:  # loaded meanwhile
                return self._cache[lib_key]
            # timestamp 0 marks it stale, so it is checked against Plex right away
            hit = (0.0, items)
            self._cache[lib_key] = hit
            self._sync.setdefault(lib_key, {"checked": data.get("checked") or 0,
                                            "full": data.get("full") or 0})
        log.info("Loaded %d saved items for library %s", len(items), lib_key)
        return hit

    def warm(self, skip=()):
        """Load every library in the background so the first page view is fast."""
        skip = {str(k) for k in skip}

        def run():
            try:
                for lib in self.libraries():
                    if str(lib.key) in skip:
                        continue
                    try:
                        self.all_items(str(lib.key))
                    except Exception:
                        pass
            except Exception:
                pass
        threading.Thread(target=run, daemon=True).start()

    def invalidate(self, lib_key: Optional[str] = None):
        with self._cache_lock:
            if lib_key is None:
                self._need_full.update(self._cache.keys())
                self._cache.clear()
                self._options.clear()
            else:
                self._need_full.add(str(lib_key))
                self._cache.pop(str(lib_key), None)
                self._options.pop(str(lib_key), None)

    def search(self, lib_key: str, filters: dict) -> list[Item]:
        """Default: filter the cached library in Python. Plex overrides for accuracy."""
        return self.only_networks(lib_key, [i for i in self.all_items(lib_key) if matches(i, filters)], filters)

    # -- TV networks (see networks.py) ---------------------------------------
    def networks(self, lib_key: str) -> Optional[list[str]]:
        """The networks in a library, or None if it doesn't have them (movies, older TV agents)."""
        return sorted(self.network_counts(lib_key), key=str.lower) or None

    def network_counts(self, lib_key: str) -> dict[str, int]:
        return dict(Counter(i.network for i in self.all_items(lib_key) if i.network))

    def network_keys(self, lib_key: str, names: list[str]) -> set[str]:
        """The shows from any of these networks."""
        wanted = {networks.norm(n) for n in names}
        return {i.key for i in self.all_items(lib_key) if i.network and networks.norm(i.network) in wanted}

    def only_networks(self, lib_key: str, items: list[Item], filters: Optional[dict]) -> list[Item]:
        """Apply the network filter, if there is one. Raises if the library has no networks, so a
        collection never ends up with every show in it."""
        wanted = clean_filters(filters).get("network")
        if not wanted:
            return items
        if self.networks(lib_key) is None:
            from .sources.external import SourceError
            raise SourceError("Plex has no networks for this library. It needs to be a TV library that uses the "
                              "“Plex TV Series” agent.")
        names = wanted if isinstance(wanted, list) else str(wanted).split(",")
        keys = self.network_keys(lib_key, names)
        return [i for i in items if i.key in keys]

    def id_index(self, lib_key: str) -> dict:
        idx = {}
        for it in self.all_items(lib_key):
            if it.tmdb:
                idx[f"tmdb:{it.tmdb}"] = it
            if it.imdb:
                idx[f"imdb:{it.imdb}"] = it
            if it.tvdb:
                idx[f"tvdb:{it.tvdb}"] = it
        return idx

    def options(self, lib_key: str) -> dict:
        """Values for the editor's pickers, ranked by how common they are."""
        lib_key = str(lib_key)
        items = self.all_items(lib_key)
        with self._cache_lock:
            hit = self._options.get(lib_key)
        if hit and hit[0] is items:
            return hit[1]
        result = self._compute_options(items)
        try:
            result["networks"] = [{"name": n} for n in self.networks(lib_key) or []]
        except Exception as e:  # the rest of the editor works without them
            log.info("Couldn't read the networks: %s", e)
            return {**result, "networks": []}
        with self._cache_lock:
            self._options[lib_key] = (items, result)
        return result

    def _compute_options(self, items: list) -> dict:
        genres = Counter(g for i in items for g in i.genres)
        studios = Counter(i.studio for i in items if i.studio)
        decades = Counter((i.year // 10) * 10 for i in items if i.year)
        ratings = Counter(i.content_rating for i in items if i.content_rating)
        return {
            "count": len(items),
            "genres": [{"name": k, "count": v} for k, v in genres.most_common()],
            "studios": [{"name": k, "count": v} for k, v in studios.most_common(200)],
            "decades": [{"name": k, "count": v} for k, v in sorted(decades.items())],
            "content_ratings": [{"name": k, "count": v} for k, v in ratings.most_common()],
        }
