"""A fake Plex server so the UI can be tried without touching a real library."""
from __future__ import annotations

import hashlib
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
NETWORKS = ["HBO", "NBC", "BBC One", "BBC Two", "Netflix", "FX", "[adult swim]", "Local TV", "AMC"]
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
            network=NETWORKS[k % len(NETWORKS)] if lib_type == "show" else None,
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
        self._posters: dict = {}
        self._visibility: dict = {}
        self._not_ours: set = set()  # made outside Shelfwise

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
            new = want
        else:
            new = have + [k for k in want if k not in have]
        plus, minus = [k for k in new if k not in have], [k for k in have if k not in new]
        added, removed = len(plus), len(minus)
        created = (str(lib_key), title) not in self._collections
        self._collections[(str(lib_key), title)] = new
        vis = rule.get("visibility") or {}
        if vis:
            self._visibility[(str(lib_key), title)] = {**self._visibility.get((str(lib_key), title), {}), **vis}
        verb = "Created" if created else "Updated"
        return {"status": "ok", "message": f"{verb}: {len(new)} items (+{added} / -{removed})",
                "added": added, "removed": removed, "total": len(new),
                "created": created, "added_keys": [] if created else plus, "removed_keys": minus}

    def set_sort_title(self, lib_key, title, sort_title):
        if (str(lib_key), title) not in self._collections:
            return False
        self._sort_titles[(str(lib_key), title)] = sort_title
        return True

    def set_visibility(self, lib_key, title, vis):
        if (str(lib_key), title) not in self._collections:
            return False
        self._visibility[(str(lib_key), title)] = dict(vis)
        return True

    def collection_thumb(self, lib_key, title):
        return None

    def upload_poster(self, lib_key, title, data):
        if (str(lib_key), title) not in self._collections:
            return False
        self._posters[(str(lib_key), title)] = data
        return True

    def delete_collection(self, lib_key, title):
        return self._collections.pop((str(lib_key), title), None) is not None

    def image(self, path, width: int = 300):
        """Pretend posters, drawn with Pillow so poster generation works in demo mode."""
        import colorsys
        import io as _io

        from PIL import Image, ImageDraw

        from . import posters

        key = path.rsplit("/", 1)[-1]
        item = next((i for lst in self._items.values() for i in lst if i.key == key), None)
        title = item.title if item else "Poster"
        hue = int(hashlib.md5(title.encode()).hexdigest()[:2], 16) / 256
        top = tuple(int(c * 255) for c in colorsys.hls_to_rgb(hue, 0.45, 0.55))
        bot = tuple(int(c * 255) for c in colorsys.hls_to_rgb((hue + 0.1) % 1, 0.12, 0.6))
        w, h = 400, 600
        img = posters.gradient(w, h, top, bot)
        d = ImageDraw.Draw(img)
        acc = tuple(int(c * 255) for c in colorsys.hls_to_rgb((hue + 0.5) % 1, 0.7, 0.7))
        r = 95 + int(hashlib.md5(title.encode()).hexdigest()[2:4], 16) % 40
        d.ellipse([w // 2 - r, 190 - r, w // 2 + r, 190 + r], fill=acc)
        f = posters.font("classic", 44)
        y = 360
        for word in title.split():
            d.text(((w - f.getlength(word)) / 2, y), word, font=f, fill=(255, 255, 255))
            y += 52
        if item:
            sf = posters.font("modern", 22)
            d.text(((w - sf.getlength(str(item.year))) / 2, h - 50), str(item.year), font=sf, fill=(230, 230, 230))
        img = img.resize((width, int(width * 1.5)))
        buf = _io.BytesIO()
        img.save(buf, "JPEG", quality=85)
        return buf.getvalue(), "image/jpeg"

    def plex_collections(self, lib_key):
        return [{"title": t, "count": len(v), "smart": False, "managed": True,
                 "sort_title": self._sort_titles.get((lk, t), t),
                 "has_poster": (lk, t) in self._posters,
                 "visibility": self._visibility.get((lk, t), {})}
                for (lk, t), v in self._collections.items() if lk == str(lib_key)]

    def foreign(self, lib_key, names):
        names = {n.lower(): n for n in names}
        return [{"name": names[t.lower()], "count": len(self._collections[(lk, t)]), "smart": False}
                for lk, t in sorted(self._not_ours)
                if lk == str(lib_key) and t.lower() in names and (lk, t) in self._collections]

    def copy_of(self, lib_key, title):
        k = (str(lib_key), title)
        self._not_ours.discard(k)
        return {"title": title, "keys": list(self._collections[k])}, self._posters.get(k)

    def put_back(self, lib_key, data, poster):
        k = (str(lib_key), data["title"])
        self._collections[k] = list(data["keys"])
        self._not_ours.add(k)
        if poster:
            self._posters[k] = poster
        return len(data["keys"])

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
