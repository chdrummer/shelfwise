"""The Universes pack and the MDBList links it needs."""
import httpx
import pytest

from app import main, starter_packs
from app.sources import external

ROWS = [{"id": 1, "title": "Iron Man", "mediatype": "movie"}, {"id": 2, "title": "Loki", "mediatype": "show"}]


@pytest.fixture
def mdb(monkeypatch):
    seen = []

    def get(url, params=None, **kw):
        seen.append((url, dict(params or {})))
        answer = ROWS
        if url.endswith("/lists/system/mcu"):
            answer = [{"id": 237107, "user_name": "system"}]
        elif url.endswith("/lists/system/nope"):
            answer = []
        return httpx.Response(200, json=answer, request=httpx.Request("GET", url))
    monkeypatch.setattr(external.httpx, "get", get)
    return seen


def _titles(url, media="movie", key="k"):
    return [r["title"] for r in external.mdblist({"url": url}, media, key)]


@pytest.mark.parametrize("url", ["https://mdblist.com/franchises/mcu", "https://mdblist.com/franchises/MCU/?sort=score",
                                 "https://mdblist.com/lists/system/mcu"])
def test_franchise(mdb, url):
    assert _titles(url) == ["Iron Man"] and _titles(url, "show") == ["Loki"]
    assert [u for u, _ in mdb[:2]] == ["https://api.mdblist.com/lists/system/mcu", "https://api.mdblist.com/lists/237107/items"]


def test_other_links(mdb):
    _titles("https://mdblist.com/lists/k0meta/external/15110")
    _titles("https://mdblist.com/lists/official/shows/popular", "show")
    _titles("https://mdblist.com/lists/official/movies/popular", key="")
    assert [u for u, _ in mdb] == ["https://api.mdblist.com/external/lists/15110/items", "https://api.mdblist.com/lists/official/popular/items",
                                   "https://mdblist.com/lists/official/movies/popular/json"]
    assert mdb[1][1]["mediatype"] == "show"


def test_problems_in_plain_words(mdb):
    with pytest.raises(external.SourceError, match="couldn't find that franchise"):
        _titles("https://mdblist.com/franchises/nope")
    for url in ("https://mdblist.com/franchises/mcu", "https://mdblist.com/lists/a/external/5"):
        with pytest.raises(external.SourceError, match="needs an API key"):
            _titles(url, key="")


def test_pack(client):
    b = main.backend()
    libs = {x.type: x.key for x in b.libraries()}
    packs = lambda t: {p["id"]: p for p in starter_packs.packs(b, libs[t], {})}["universes"]
    movies, shows = [r["name"] for r in packs("movie")["rules"]], [r["name"] for r in packs("show")["rules"]]
    assert movies[:2] == shows[:2] == ["Marvel Cinematic Universe", "Star Wars Universe"]
    assert "Batman" in movies and "Batman" not in shows and "Breaking Bad Universe" in shows
    assert len(set(movies)) == len(movies) and packs("movie")["needs"] is None  # demo
    b.demo = False
    try:
        assert "MDBList" in packs("movie")["needs"]
    finally:
        b.demo = True
    r = client.post("/api/preview", json=packs("movie")["rules"][0]).json()
    assert r["total"] > 0
