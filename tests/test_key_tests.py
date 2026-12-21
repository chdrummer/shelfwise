import httpx
import pytest

from app.sources import external


def fake_tmdb(status, payload=None):
    def handler(request):
        return httpx.Response(status, json=payload or {})
    return lambda key: httpx.Client(base_url="https://api.themoviedb.org/3", transport=httpx.MockTransport(handler))


def test_tmdb_ok_and_bad(monkeypatch):
    monkeypatch.setattr(external, "_tmdb_client", fake_tmdb(200, {"results": [{"title": "Heat"}]}))
    assert "Heat" in external.test_service("tmdb", "k")
    monkeypatch.setattr(external, "_tmdb_client", fake_tmdb(401))
    with pytest.raises(external.SourceError, match="isn't valid"):
        external.test_service("tmdb", "k")


def test_trakt_ok_bad_and_offline(monkeypatch):
    monkeypatch.setattr(external.httpx, "get", lambda *a, **k: httpx.Response(
        200, json=[{"watchers": 12, "movie": {"title": "Alien"}}], request=httpx.Request("GET", "https://x")))
    assert "Alien (12 watching)" in external.test_service("trakt", "id")
    monkeypatch.setattr(external.httpx, "get", lambda *a, **k: httpx.Response(403, request=httpx.Request("GET", "https://x")))
    with pytest.raises(external.SourceError, match="Client ID"):
        external.test_service("trakt", "id")

    def boom(*a, **k):
        raise httpx.ConnectError("no dns")
    monkeypatch.setattr(external.httpx, "get", boom)
    with pytest.raises(external.SourceError, match="Couldn't reach Trakt"):
        external.test_service("trakt", "id")


def test_api_uses_saved_key_when_masked(client, monkeypatch):
    seen = {}

    def fake(service, key):
        seen["key"] = key
        return "fine"
    with monkeypatch.context() as m:
        m.setattr(external, "test_service", fake)
        client.post("/api/settings", json={"tmdb_key": "abcdef1234567890abcdef1234567890"})
        masked = client.get("/api/settings").json()["tmdb_key"]
        r = client.post("/api/settings/test", json={"service": "tmdb", "key": masked}).json()
        assert r == {"ok": True, "message": "fine"} and seen["key"] == "abcdef1234567890abcdef1234567890"
    assert client.post("/api/settings/test", json={"service": "trakt", "key": ""}).json()["ok"] is False


def _resp(status, payload):
    return httpx.Response(status, json=payload, request=httpx.Request("GET", "https://api.mdblist.com/x"))


def test_mdblist_api(monkeypatch):
    calls = []

    def fake_get(url, params=None, **k):
        calls.append((url, params))
        if url.endswith("/lists/user"):
            return _resp(200, [{"id": 7, "name": "Cozy", "slug": "cozy", "user_name": "chd", "items": 12, "mediatype": "movie"}])
        if url.endswith("/user"):
            return _resp(200, {"username": "chd"})
        if url.endswith("/lists/chd/cozy/items"):
            return _resp(200, {"movies": [{"id": 949, "imdb_id": "tt0113277", "title": "Heat", "release_year": 1995, "mediatype": "movie"}],
                               "shows": [{"id": 1, "title": "Show", "mediatype": "show"}]})
        return _resp(404, {})
    monkeypatch.setattr(external.httpx, "get", fake_get)
    assert external.test_service("mdblist", "k") == "MDBList is working for chd: 1 of your lists found."
    lists = external.mdblist_lists("k")
    assert lists[0]["url"] == "https://mdblist.com/lists/chd/cozy" and lists[0]["mediatype"] == "movie"
    rows = external.mdblist({"url": "https://mdblist.com/lists/chd/cozy"}, "movie", "k")
    assert rows == [{"tmdb": "949", "imdb": "tt0113277", "tvdb": None, "title": "Heat", "year": 1995}]
    assert calls[-1][1]["apikey"] == "k"
    monkeypatch.setattr(external.httpx, "get", lambda *a, **k: _resp(401, {}))
    with pytest.raises(external.SourceError, match="isn't valid"):
        external.mdblist_lists("bad")


def test_mdblist_without_key_uses_public_json(monkeypatch):
    seen = {}

    def fake_get(url, **k):
        seen["url"] = url
        return _resp(200, [{"id": 5, "title": "X", "mediatype": "movie"}])
    monkeypatch.setattr(external.httpx, "get", fake_get)
    rows = external.mdblist({"url": "https://mdblist.com/lists/a/b"}, "movie", "")
    assert seen["url"] == "https://mdblist.com/lists/a/b/json" and rows[0]["tmdb"] == "5"


def test_ui_keys_are_not_saved(client):
    rule = {"name": "M", "library": "1", "sources": [{"type": "mdblist", "url": "https://mdblist.com/lists/a/b", "_mode": "chosen", "name": "B"}]}
    row = client.post("/api/collections", json={"rule": rule}).json()
    assert "_mode" not in row["rule"]["sources"][0] and row["rule"]["sources"][0]["name"] == "B"
    assert client.get("/api/mdblist/lists").status_code == 200  # demo sample lists
