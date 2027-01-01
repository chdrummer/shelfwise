"""A fake Plex server so the UI can be tried without touching a real library."""
from __future__ import annotations

import itertools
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
        self._col_keys: dict = {}     # (lib, title) -> a number like Plex's
        self._numbers = itertools.count(9000)
        own = (("recentlyadded", "Recently Added", 1), ("recentlyreleased", "Recently Released", 0),
               ("topunwatched", "Top Unwatched", 1), ("recentlyviewed", "Recently Viewed", 0))
        self._home: dict = {l.key: [{"id": f"{l.type.replace('show', 'tv')}.{i}", "title": f"{t} {l.title}", "key": None,
                                     "library": True, "home": bool(on), "shared": bool(on)} for i, t, on in own]
                            for l in self._libs}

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
        home_new = bool(vis) and self._show(lib_key, title, vis)
        verb = "Created" if created else "Updated"
        return {"status": "ok", "message": f"{verb}: {len(new)} items (+{added} / -{removed})",
                "added": added, "removed": removed, "total": len(new),
                "created": created, "added_keys": [] if created else plus, "removed_keys": minus,
                "home_new": home_new}

    def set_sort_title(self, lib_key, title, sort_title):
        if (str(lib_key), title) not in self._collections:
            return False
        self._sort_titles[(str(lib_key), title)] = sort_title
        return True

    def set_visibility(self, lib_key, title, vis):
        if (str(lib_key), title) not in self._collections:
            return False
        self._show(lib_key, title, vis)
        return True

    def _key(self, lib_key, title) -> str:
        k = (str(lib_key), title)
        if k not in self._col_keys:
            self._col_keys[k] = str(next(self._numbers))
        return self._col_keys[k]

    def _show(self, lib_key, title, vis) -> bool:
        """Set where a collection shows. True if it's new on Home."""
        self._visibility[(str(lib_key), title)] = {**self._visibility.get((str(lib_key), title), {}), **vis}
        rows, rid = self._home[str(lib_key)], self.home_id(lib_key, self._key(lib_key, title))
        row = next((r for r in rows if r["id"] == rid), None)
        if row is None:
            row = {"id": rid, "title": title, "key": self._key(lib_key, title), "library": False, "home": False, "shared": False}
            rows.append(row)
        was = row["home"] or row["shared"]
        row.update({k: bool(v) for k, v in vis.items() if k in ("library", "home", "shared")})
        return (row["home"] or row["shared"]) and not was

    def home_rows(self, lib_key):
        return [dict(r) for r in self._home[str(lib_key)]]

    def set_home_row(self, lib_key, row_id, title, vis):
        row = next((r for r in self._home[str(lib_key)] if r["id"] == row_id), None)
        if row is None or row["key"]:
            self._show(lib_key, title, vis)
        else:
            row.update(vis)

    def move_home_row(self, lib_key, row_id, after):
        rows = self._home[str(lib_key)]
        row = next(r for r in rows if r["id"] == row_id)
        rows.remove(row)
        rows.insert(next(n for n, r in enumerate(rows) if r["id"] == after) + 1 if after else 0, row)

    def home_items(self, lib_key, row_id, n):
        if row_id == "continue":
            return [i.thumb for k in ("1", "2") for i in self._items[k][3:9]]
        col = next((c for c, k in self._col_keys.items() if row_id == self.home_id(c[0], k)), None)
        if col:
            return [f"/demo/poster/{k}" for k in self._collections.get(col, [])[:n]]
        from . import home_screen
        return home_screen.guess(self, lib_key, row_id, n)

    def plex_pass(self):
        return True

    def collection_thumb(self, lib_key, title):
        return None

    def upload_poster(self, lib_key, title, data):
        if (str(lib_key), title) not in self._collections:
            return False
        self._posters[(str(lib_key), title)] = data
        return True

    def delete_collection(self, lib_key, title):
        k = (str(lib_key), title)
        gone = self._col_keys.pop(k, None)  # made again, it gets a new one
        self._home[k[0]] = [r for r in self._home[k[0]] if not r["key"] or r["key"] != gone]
        self._visibility.pop(k, None)
        return self._collections.pop(k, None) is not None

    def image(self, path, width: int = 300):
        """Made-up posters, drawn with Pillow so poster generation works in demo mode."""
        import io

        from . import demo_posters

        key = path.rsplit("/", 1)[-1]
        item = next((i for lst in self._items.values() for i in lst if i.key == key), None)
        img = demo_posters.draw(item.title, item.year, item.actors) if item else demo_posters.draw("Poster", "", [])
        if width != img.width:
            img = img.resize((width, int(width * 1.5)))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=88)
        return buf.getvalue(), "image/jpeg"

    def plex_collections(self, lib_key):
        return [{"key": self._key(lk, t), "thumb": None, "title": t, "count": len(v), "smart": False, "managed": True,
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
        if source.get("companies"):  # a studio's own films
            names = {c.lower() for c in source["companies"]}
            lib = [i for i in lib if (i.studio or "").lower() in names]
        owned = rnd.sample(lib, min(len(lib), rnd.randint(14, 26)))
        out = [{"tmdb": i.tmdb, "imdb": i.imdb, "title": i.title, "year": i.year} for i in owned]
        for n in range(rnd.randint(3, 8)):
            out.insert(rnd.randint(0, len(out)), {
                "tmdb": str(900000 + rnd.randint(0, 99999)), "imdb": None,
                "title": f"{rnd.choice(ADJ)} {rnd.choice(NOUN)} {rnd.choice(['II', 'Rising', 'Returns', ''])}".strip(),
                "year": rnd.randint(1980, 2026)})
        return out
