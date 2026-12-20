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
