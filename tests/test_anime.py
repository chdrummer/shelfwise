"""The Anime starter pack."""
from app import rules, starter_packs
from app.media import Library
from app.sources import external


def _anime(client, lib):
    return next(p for p in client.get(f"/api/starter-packs/{lib}").json() if p["id"] == "anime")


def test_one_pack_for_movies_and_one_for_shows(client):
    libs = {l["type"]: l["key"] for l in client.get("/api/libraries").json()}
    names = {t: [r["name"] for r in _anime(client, k)["rules"]] for t, k in libs.items()}
    assert names == {"movie": ["Anime Movies", "Popular Anime Movies", "Top Rated Anime Movies"],
                     "show": ["Anime Shows", "Popular Anime Shows", "Top Rated Anime Shows"]}
    for k in libs.values():
        made = client.post("/api/collections/bulk", json={"rules": _anime(client, k)["rules"], "build": True}).json()
        assert len(made["collections"]) == 3


def test_what_tmdb_is_asked(monkeypatch):
    asked = []

    def get(path, **params):
        asked.append((path, params))
        if path == "/search/keyword":
            return {"results": [{"id": 5, "name": "anime music"}, {"id": 210024, "name": "Anime"}]}
        return {"results": [{"id": 129, "title": "Spirited Away", "release_date": "2001-07-20"}], "total_pages": 1}
    monkeypatch.setattr(external, "_name_cache", {})
    pack = starter_packs._anime_pack(Library("1", "Movies", "movie"), {"genres": []}, "Movies", True)
    src = pack["rules"][2]["sources"][0]
    assert [r["title"] for r in external._discover(get, src, "movie", src["limit"])] == ["Spirited Away"]
    path, q = asked[-1]
    assert path == "/discover/movie" and q["with_genres"] == "16" and q["with_keywords"] == "210024"
    assert q["with_original_language"] == "ja" and q["sort_by"] == "vote_average.desc" and q["vote_count.gte"] == 100


def test_plex_anime_genre_counts_too_and_a_key_is_needed():
    lib = Library("2", "TV", "show")
    pack = starter_packs._anime_pack(lib, {"genres": [{"name": "Animation", "count": 9}, {"name": "Anime", "count": 3}]}, "Shows", False)
    assert "TMDB API key" in pack["needs"]
    first = rules.normalize(pack["rules"][0])["sources"]
    assert first[0] == {"type": "plex", "filters": {"genres": ["Anime"]}} and first[1]["language"] == "ja"
    assert all(len(r["sources"]) == 1 for r in pack["rules"][1:])
