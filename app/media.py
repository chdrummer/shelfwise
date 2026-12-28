"""Shared media types and the in-Python version of Shelfwise filters."""
from __future__ import annotations

import random
import time
from dataclasses import dataclass, field, asdict
from typing import Optional

# Filter keys Shelfwise understands (used by the editor, the resolver and Kometa import).
FILTER_KEYS = [
    "genres", "genre_mode", "year_min", "year_max", "decade", "studio", "network", "actor",
    "director", "content_rating", "unwatched", "watched", "added_within_days",
    "min_rating", "title_contains", "audio_language", "collection", "path_contains",
]

SORTS = {
    "title": "Title (A–Z)",
    "year_desc": "Newest release first",
    "year_asc": "Oldest release first",
    "release_desc": "Newest release date first",
    "release_asc": "Oldest release date first",
    "added_desc": "Recently added first",
    "rating_desc": "Highest rated first",
    "random": "Random",
    "source": "Source order",
}


@dataclass
class Library:
    key: str
    title: str
    type: str  # "movie" or "show"

    def to_dict(self):
        return asdict(self)


@dataclass
class Item:
    key: str                       # Plex ratingKey
    title: str
    year: Optional[int] = None
    type: str = "movie"
    thumb: Optional[str] = None
    tmdb: Optional[str] = None
    imdb: Optional[str] = None
    tvdb: Optional[str] = None
    genres: list = field(default_factory=list)
    studio: Optional[str] = None
    network: Optional[str] = None      # only in demo mode: Plex leaves it out of its lists
    content_rating: Optional[str] = None
    rating: Optional[float] = None
    added_at: Optional[float] = None   # epoch seconds
    watched: bool = False
    actors: list = field(default_factory=list)
    directors: list = field(default_factory=list)
    released: Optional[str] = None     # "YYYY-MM-DD"
    collections: list = field(default_factory=list)
    paths: list = field(default_factory=list)

    def card(self) -> dict:
        return {"key": self.key, "title": self.title, "year": self.year,
                "thumb": self.thumb, "rating": self.rating}


def _lower_list(v) -> list:
    if v is None or v == "":
        return []
    if isinstance(v, (list, tuple, set)):
        return [str(x).strip().lower() for x in v if str(x).strip()]
    return [s.strip().lower() for s in str(v).split(",") if s.strip()]


def clean_filters(f: Optional[dict]) -> dict:
    """Drop empty values so 'no filter' really means no filter."""
    out = {}
    for k, v in (f or {}).items():
        if k not in FILTER_KEYS:
            continue
        if v in (None, "", [], False) and k not in ("genre_mode",):
            continue
        out[k] = v
    if "genres" not in out:
        out.pop("genre_mode", None)
    return out


def matches(item: Item, f: dict, now: Optional[float] = None) -> bool:
    """Evaluate Shelfwise filters against an item in Python."""
    f = clean_filters(f)
    now = now or time.time()
    genres = _lower_list(f.get("genres"))
    if genres:
        have = {g.lower() for g in item.genres}
        if f.get("genre_mode") == "all":
            if not all(g in have for g in genres):
                return False
        elif not any(g in have for g in genres):
            return False
    if "year_min" in f and (item.year is None or item.year < int(f["year_min"])):
        return False
    if "year_max" in f and (item.year is None or item.year > int(f["year_max"])):
        return False
    if "decade" in f:
        d = int(f["decade"])
        if item.year is None or not (d <= item.year <= d + 9):
            return False
    studios = _lower_list(f.get("studio"))
    if studios and (item.studio or "").lower() not in studios:
        return False
    actors = _lower_list(f.get("actor"))
    if actors and not any(a.lower() in actors for a in item.actors):
        return False
    directors = _lower_list(f.get("director"))
    if directors and not any(d.lower() in directors for d in item.directors):
        return False
    ratings = _lower_list(f.get("content_rating"))
    if ratings and (item.content_rating or "").lower() not in ratings:
        return False
    if f.get("unwatched") and item.watched:
        return False
    if f.get("watched") and not item.watched:
        return False
    if "added_within_days" in f:
        if item.added_at is None or item.added_at < now - int(f["added_within_days"]) * 86400:
            return False
    if "min_rating" in f and (item.rating is None or item.rating < float(f["min_rating"])):
        return False
    if f.get("title_contains") and str(f["title_contains"]).lower() not in item.title.lower():
        return False
    cols = _lower_list(f.get("collection"))
    if cols and not any(c.lower() in cols for c in item.collections):
        return False
    paths = _lower_list(f.get("path_contains"))
    if paths and not any(p in fp.lower() for p in paths for fp in item.paths):
        return False
    # audio_language needs media details only Plex has; it is applied by Plex's own search.
    # network isn't in the item either: use Backend.only_networks() as well.
    return True


def sort_items(items: list, sort: Optional[str], seed: Optional[str] = None, fresh: bool = False) -> list:
    if not sort or sort == "source":
        return list(items)
    if sort == "title":
        return sorted(items, key=lambda i: i.title.lower().removeprefix("the "))
    if sort == "year_desc":
        return sorted(items, key=lambda i: i.year or 0, reverse=True)
    if sort == "year_asc":
        return sorted(items, key=lambda i: i.year or 9999)
    if sort in ("release_desc", "release_asc"):
        key = lambda i: i.released or (f"{i.year}-12-31" if i.year else "")
        return sorted(items, key=key, reverse=sort == "release_desc")
    if sort == "added_desc":
        return sorted(items, key=lambda i: i.added_at or 0, reverse=True)
    if sort == "rating_desc":
        return sorted(items, key=lambda i: i.rating or 0, reverse=True)
    if sort == "random":
        out = list(items)
        # fresh: the seed is already unique (a build). Otherwise the same shuffle all day (previews).
        random.Random(seed if fresh else f"{seed}-{time.strftime('%Y-%m-%d')}").shuffle(out)
        return out
    return list(items)
