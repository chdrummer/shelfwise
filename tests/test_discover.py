import httpx

from app.sources import external


def test_discover_builds_tmdb_query(monkeypatch):
    seen = []

    def handler(req: httpx.Request):
        p = req.url.path.replace("/3", "", 1)
        q = dict(req.url.params)
        seen.append((p, q))
        if p == "/search/keyword":
            ids = {"time travel": 4379, "biography": 5565}
            name = q["query"]
            return httpx.Response(200, json={"results": [{"id": ids.get(name, 1), "name": name}]})
        if p == "/search/company":
            return httpx.Response(200, json={"results": [{"id": 3, "name": "Pixar"}, {"id": 99, "name": "Pixar Canada"}]})
        if p == "/discover/movie":
            page = int(q["page"])
            return httpx.Response(200, json={"total_pages": 3, "results": [
                {"id": page * 100 + i, "title": f"M{page}{i}", "release_date": "2001-01-01"} for i in range(20)]})
        return httpx.Response(404)

    monkeypatch.setattr(external, "_tmdb_client", lambda key: httpx.Client(
        base_url="https://api.themoviedb.org/3", transport=httpx.MockTransport(handler)))
    external._name_cache.clear()
    src = {"type": "tmdb", "list": "discover", "genres": ["Sci-Fi", "biography"], "without_genres": ["documentary"],
           "keywords": ["time-travel"], "companies": ["Pixar"], "date_from": "2010-01-01", "date_to": "2019-12-31",
           "min_rating": 5, "min_votes": 100, "language": "en", "sort": "rating", "limit": 45}
    rows = external.tmdb(src, "movie", "k")
    assert len(rows) == 45
    q = [q for p, q in seen if p == "/discover/movie"][0]
    assert q["with_genres"] == "878" and q["without_genres"] == "99"
    assert q["with_keywords"] == "4379|5565"          # time travel + biography (IMDb-only genre)
    assert q["with_companies"] == "3"                  # exact name match only
    assert q["primary_release_date.gte"] == "2010-01-01" and q["vote_count.gte"] == "100"
    assert q["sort_by"] == "vote_average.desc" and q["with_original_language"] == "en"
    assert external.describe(src).startswith("TMDB search · Sci-Fi, biography")


def test_kometa_imdb_search_mapping():
    from app.kometa_import import convert_collection
    c = convert_collection("Top Rated of 2024", {"imdb_search": {
        "type": "movie,tv_movie", "language": "en", "release.after": "2024-01-01", "release.before": "2024-12-31",
        "votes.gte": 1000, "sort_by": "rating.desc", "limit": 500}, "limit": 250}, {})
    s = c["rule"]["sources"][0]
    assert s == {"type": "tmdb", "list": "discover", "language": "en", "date_from": "2024-01-01",
                 "date_to": "2024-12-31", "min_votes": 100, "sort": "rating", "limit": 500}
    assert c["status"] == "partial" and c["rule"]["limit"] == 250
    aw = convert_collection("Oscar Winners", {"imdb_search": {"event.winning": "oscar_picture"}}, {})
    assert aw["status"] == "ready"
    assert aw["rule"]["sources"] == [{"type": "imdb", "mode": "search",
                                      "search": {"event.winning": "oscar_picture", "limit": 250}}]
