"""Backend interface shared by the real Plex backend and the demo backend."""
from __future__ import annotations

import threading
import time
from collections import Counter
from typing import Optional

from .media import Item, Library, matches

CACHE_SECONDS = 600


class Backend:
    name = "base"
    demo = False

    def __init__(self):
        self._cache: dict = {}
        self._cache_lock = threading.Lock()

    # -- to implement -------------------------------------------------------
    def server_name(self) -> str: ...
    def libraries(self) -> list[Library]: ...
    def _fetch_all(self, lib_key: str) -> list[Item]: ...
    def collection_keys(self, lib_key: str, title: str) -> Optional[list[str]]: ...
    def apply(self, lib_key: str, title: str, items: list[Item], rule: dict) -> dict: ...
    def delete_collection(self, lib_key: str, title: str) -> bool: ...
    def set_sort_title(self, lib_key: str, title: str, sort_title: str) -> bool: ...
    def upload_poster(self, lib_key: str, title: str, data: bytes) -> bool: ...
    def collection_thumb(self, lib_key: str, title: str) -> Optional[str]: ...
    def image(self, path: str, width: int = 300) -> tuple[bytes, str]: ...
    def plex_collections(self, lib_key: str) -> list[dict]: ...

    # -- shared helpers -----------------------------------------------------
    def library(self, lib_key: str) -> Optional[Library]:
        for lib in self.libraries():
            if str(lib.key) == str(lib_key) or lib.title == lib_key:
                return lib
        return None

    def all_items(self, lib_key: str, fresh: bool = False) -> list[Item]:
        with self._cache_lock:
            hit = self._cache.get(lib_key)
            if hit and not fresh and time.time() - hit[0] < CACHE_SECONDS:
                return hit[1]
        items = self._fetch_all(lib_key)
        with self._cache_lock:
            self._cache[lib_key] = (time.time(), items)
        return items

    def invalidate(self, lib_key: Optional[str] = None):
        with self._cache_lock:
            if lib_key is None:
                self._cache.clear()
            else:
                self._cache.pop(lib_key, None)

    def search(self, lib_key: str, filters: dict) -> list[Item]:
        """Default: filter the cached library in Python. Plex overrides for accuracy."""
        return [i for i in self.all_items(lib_key) if matches(i, filters)]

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
        items = self.all_items(lib_key)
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
