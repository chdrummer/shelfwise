"""Streaming services through TMDB Discover (data by JustWatch)."""
from app.kometa_import import convert_collection
from app.sources import external


def _capture():
    calls = []

    def get(path, **params):
        calls.append((path, params))
        return {"results": [{"id": 1, "title": "A", "release_date": "2020-01-01"}], "total_pages": 1}
    return get, calls


def test_discover_with_streaming_services():
    get, calls = _capture()
    external._discover(get, {"providers": [8, 337], "region": "ca", "monetization": ["flatrate", "ads", "bogus"],
                             "genres": ["Horror"], "sort": "rating"}, "movie", 20)
    path, p = calls[0]
    assert path == "/discover/movie"
    assert p["with_watch_providers"] == "8|337" and p["watch_region"] == "CA"
    assert p["with_watch_monetization_types"] == "flatrate|ads"
    assert p["with_genres"] and p["sort_by"].startswith("vote_average")


def test_discover_passes_kometa_params_safely():
    get, calls = _capture()
    external._discover(get, {"params": {"with_runtime.gte": 90, "with_original_language": "ko", "include_video": False,
                                        "api_key": "steal", "page": 9, "bad key": "x"}}, "movie", 20)
    p = calls[0][1]
    assert p["with_runtime.gte"] == "90" and p["with_original_language"] == "ko" and p["include_video"] == "false"
    assert "api_key" not in p and p["page"] == 1 and "bad key" not in p


def test_describe_credits_justwatch():
    d = external.describe({"type": "tmdb", "list": "discover", "providers": [8], "provider_names": ["Netflix"]})
    assert "Netflix" in d and "JustWatch" in d


def test_kometa_tmdb_discover_import():
    c = convert_collection("Netflix Horror", {"tmdb_discover": {
        "with_watch_providers": "8|9", "watch_region": "us", "with_genres": 27, "sort_by": "popularity.desc", "limit": 300}}, {})
    src = c["rule"]["sources"][0]
    assert src == {"type": "tmdb", "list": "discover", "limit": 300, "providers": [8, 9], "region": "US",
                   "monetization": ["flatrate"], "params": {"with_genres": 27, "sort_by": "popularity.desc"}}
    assert c["status"] == "ready"


def test_providers_and_pack_in_demo(client):
    r = client.get("/api/tmdb/providers?media=movie").json()
    assert r["providers"][0]["name"] == "Netflix" and "JustWatch" in r["credit"]
    libs = client.get("/api/libraries").json()
    lib = next(l for l in libs if l["type"] == "movie")["key"]
    packs = {p["id"]: p for p in client.get(f"/api/starter-packs/{lib}").json()}
    names = [r["name"] for r in packs["streaming"]["rules"]]
    assert names[:3] == ["On Netflix", "On Prime Video", "On Disney+"]
    src = packs["streaming"]["rules"][0]["sources"][0]
    assert src["providers"] == [1] and src["region"] == "US"
    client.post("/api/settings", json={"watch_region": "ca"})
    assert client.get("/api/settings").json()["watch_region"] == "CA"
    client.post("/api/settings", json={"watch_region": "US"})
