"""A fake Plex server so the UI can be tried without touching a real library."""
from __future__ import annotations

import hashlib
import html
import random
import time
from typing import Optional

from .backend import Backend
from .media import Item, Library

ADJ = ["Silent", "Crimson", "Last", "Midnight", "Broken", "Golden", "Hidden", "Electric", "Lost",
       "Savage", "Frozen", "Burning", "Distant", "Iron", "Velvet", "Wild", "Hollow", "Neon",
       "Quiet", "Endless", "Paper", "Glass", "Northern", "Lucky"]
NOUN = ["Horizon", "Harbor", "Empire", "Garden", "Signal", "Kingdom", "Road", "River", "Witness",
        "Machine", "Summer", "Frontier", "Echo", "Circus", "Orchard", "Station", "Mirror",
        "Heist", "Tide", "Protocol", "Lantern", "Canyon", "Parade", "Saint"]
GENRES = ["Action", "Comedy", "Drama", "Horror", "Science Fiction", "Thriller", "Romance",
          "Animation", "Family", "Documentary", "Crime", "Fantasy", "Adventure", "Mystery"]
STUDIOS = ["A24", "Warner Bros.", "Universal Pictures", "Paramount", "Neon", "Pixar",
           "Studio Ghibli", "Lionsgate", "Focus Features", "Blumhouse"]
ACTORS = ["Ava Stone", "Marcus Lee", "Priya Shah", "Tom Avery", "Lena Ortiz", "Jonah Pike",
          "Grace Kim", "Owen Hart", "Nadia Cole", "Sam Rivers"]
DIRECTORS = ["R. Okafor", "J. Lindqvist", "M. Tanaka", "S. Moreau", "D. Alvarez"]
RATINGS = ["G", "PG", "PG-13", "R", "NR"]
SHOW_RATINGS = ["TV-PG", "TV-14", "TV-MA", "TV-Y7"]


def _make(lib_type: str, n: int, seed: int) -> list[Item]:
    rnd = random.Random(seed)
    now = time.time()
    used, items = set(), []
    while len(items) < n:
        title = f"The {rnd.choice(ADJ)} {rnd.choice(NOUN)}" if rnd.random() < 0.3 else \
            f"{rnd.choice(ADJ)} {rnd.choice(NOUN)}"
        if title in used:
            continue
        used.add(title)
        k = len(items) + (1000 if lib_type == "movie" else 5000)
        year = rnd.randint(1972, 2026)
        items.append(Item(
            key=str(k), title=title, year=year, type=lib_type,
            thumb=f"/demo/poster/{k}",
            tmdb=str(10000 + k), imdb=f"tt{9000000 + k}", tvdb=str(70000 + k) if lib_type == "show" else None,
            genres=rnd.sample(GENRES, rnd.randint(1, 3)),
            studio=rnd.choice(STUDIOS),
            content_rating=rnd.choice(RATINGS if lib_type == "movie" else SHOW_RATINGS),
            rating=round(rnd.uniform(4.5, 9.4), 1),
            added_at=now - rnd.randint(0, 900) * 86400,
            watched=rnd.random() < 0.4,
            actors=rnd.sample(ACTORS, 3),
            directors=[rnd.choice(DIRECTORS)],
        ))
    return items


class DemoBackend(Backend):
    name = "demo"
    demo = True

    def __init__(self):
        super().__init__()
        self._libs = [Library("1", "Movies", "movie"), Library("2", "TV Shows", "show")]
        self._items = {"1": _make("movie", 220, 7), "2": _make("show", 60, 11)}
        self._collections: dict = {}  # (lib, title) -> list of keys
        self._sort_titles: dict = {}

    def server_name(self) -> str:
        return "Demo Server"

    def libraries(self):
        return list(self._libs)

    def _fetch_all(self, lib_key):
        return list(self._items.get(str(lib_key), []))

    def collection_keys(self, lib_key, title) -> Optional[list[str]]:
        v = self._collections.get((str(lib_key), title))
        return list(v) if v is not None else None

    def apply(self, lib_key, title, items, rule):
        want = [i.key for i in items]
        have = self._collections.get((str(lib_key), title))
        if have is None and not want:
            return {"status": "empty", "message": "Nothing matched, so no collection was created."}
        have = have or []
        if rule.get("mode", "sync") == "sync":
            added = len(set(want) - set(have))
            removed = len(set(have) - set(want))
            new = want
        else:
            new = have + [k for k in want if k not in have]
            added, removed = len(new) - len(have), 0
        created = (str(lib_key), title) not in self._collections
        self._collections[(str(lib_key), title)] = new
        verb = "Created" if created else "Updated"
        return {"status": "ok", "message": f"{verb}: {len(new)} items (+{added} / -{removed})",
                "added": added, "removed": removed, "total": len(new)}

    def set_sort_title(self, lib_key, title, sort_title):
        if (str(lib_key), title) not in self._collections:
            return False
        self._sort_titles[(str(lib_key), title)] = sort_title
        return True

    def delete_collection(self, lib_key, title):
        return self._collections.pop((str(lib_key), title), None) is not None

    def image(self, path):
        key = path.rsplit("/", 1)[-1]
        item = next((i for lst in self._items.values() for i in lst if i.key == key), None)
        title = item.title if item else "Poster"
        hue = int(hashlib.md5(title.encode()).hexdigest()[:2], 16) * 360 // 256
        words = title.split()
        lines = "".join(
            f'<text x="150" y="{300 + n * 38}" text-anchor="middle">{html.escape(w)}</text>'
            for n, w in enumerate(words))
        svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="300" height="450" viewBox="0 0 300 450">
<defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1">
<stop offset="0" stop-color="hsl({hue},55%,42%)"/><stop offset="1" stop-color="hsl({(hue + 40) % 360},60%,14%)"/>
</linearGradient></defs><rect width="300" height="450" fill="url(#g)"/>
<circle cx="150" cy="150" r="70" fill="hsla({(hue + 180) % 360},70%,70%,.25)"/>
<g font-family="Georgia,serif" font-size="32" fill="#fff">{lines}</g>
<text x="150" y="425" text-anchor="middle" font-family="sans-serif" font-size="16" fill="#ffffffaa">{item.year if item else ""}</text>
</svg>"""
        return svg.encode(), "image/svg+xml"

    def plex_collections(self, lib_key):
        return [{"title": t, "count": len(v), "smart": False, "managed": True,
                 "sort_title": self._sort_titles.get((lk, t), t)}
                for (lk, t), v in self._collections.items() if lk == str(lib_key)]

    def external_sample(self, lib_key: str, source: dict) -> list[dict]:
        """Pretend list from TMDB/Trakt/MDBList: some owned titles, some missing."""
        seed = repr(sorted(source.items()))
        rnd = random.Random(seed)
        lib = self._items.get(str(lib_key), [])
        owned = rnd.sample(lib, min(len(lib), rnd.randint(14, 26)))
        out = [{"tmdb": i.tmdb, "imdb": i.imdb, "title": i.title, "year": i.year} for i in owned]
        for n in range(rnd.randint(3, 8)):
            out.insert(rnd.randint(0, len(out)), {
                "tmdb": str(900000 + rnd.randint(0, 99999)), "imdb": None,
                "title": f"{rnd.choice(ADJ)} {rnd.choice(NOUN)} {rnd.choice(['II', 'Rising', 'Returns', ''])}".strip(),
                "year": rnd.randint(1980, 2026)})
        return out
