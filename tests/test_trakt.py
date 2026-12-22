"""Trakt sign-in, personal lists and charts, with Trakt faked."""
import json
import time

import httpx
import pytest

from app import db
from app.kometa_import import convert_collection
from app.sources import external, trakt_auth


@pytest.fixture
def creds(client):
    db.set_setting("trakt_client_id", "cid")
    db.set_setting("trakt_client_secret", "secret")
    db.set_setting("trakt_auth", None)
    trakt_auth._pending.clear()
    yield
    db.set_setting("trakt_auth", None)


def test_device_sign_in(creds):
    state = {"polls": 0}

    def handler(req):
        body = json.loads(req.content) if req.content else {}
        if req.url.path == "/oauth/device/code":
            assert body == {"client_id": "cid"}
            return httpx.Response(200, json={"device_code": "dev", "user_code": "ABCD1234",
                                             "verification_url": "https://trakt.tv/activate",
                                             "expires_in": 600, "interval": 0})
        if req.url.path == "/oauth/device/token":
            assert body == {"code": "dev", "client_id": "cid", "client_secret": "secret"}
            state["polls"] += 1
            if state["polls"] == 1:
                return httpx.Response(400)
            return httpx.Response(200, json={"access_token": "tok", "refresh_token": "ref",
                                             "expires_in": 86400, "created_at": time.time()})
        if req.url.path == "/users/settings":
            assert req.headers["Authorization"] == "Bearer tok"
            return httpx.Response(200, json={"user": {"username": "brandon"}})
        return httpx.Response(404)

    c = httpx.Client(transport=httpx.MockTransport(handler))
    info = trakt_auth.start(client=c)
    assert info["code"] == "ABCD1234"
    assert trakt_auth.poll(client=c)["state"] == "waiting"
    trakt_auth._pending["next"] = 0
    done = trakt_auth.poll(client=c)
    assert done["state"] == "done" and done["user"] == "brandon"
    assert trakt_auth.token() == "tok"


def test_token_refresh(creds):
    db.set_setting("trakt_auth", {"access_token": "old", "refresh_token": "ref", "expires_at": time.time() + 60,
                                  "lifetime": 86400, "user": "brandon"})

    def handler(req):
        body = json.loads(req.content)
        assert req.url.path == "/oauth/token" and body["grant_type"] == "refresh_token"
        assert body["refresh_token"] == "ref" and body["client_secret"] == "secret"
        return httpx.Response(200, json={"access_token": "new", "refresh_token": "ref2", "expires_in": 86400,
                                         "created_at": time.time()})

    assert trakt_auth.token(client=httpx.Client(transport=httpx.MockTransport(handler))) == "new"
    assert db.get_setting("trakt_auth")["user"] == "brandon"


def test_missing_secret(client):
    db.set_setting("trakt_client_id", "cid")
    db.set_setting("trakt_client_secret", None)
    with pytest.raises(trakt_auth.TraktAuthError, match="Client Secret"):
        trakt_auth.start()


def _movie(i):
    return {"title": f"Film {i}", "year": 2000 + i, "ids": {"tmdb": i, "imdb": f"tt{i:07d}"}}


def test_personal_and_chart_sources(creds, monkeypatch):
    db.set_setting("trakt_auth", {"access_token": "tok", "expires_at": time.time() + 86400, "lifetime": 86400})
    calls = []

    def fake_get(url, headers=None, params=None, timeout=None):
        calls.append((url, dict(params or {}), headers.get("Authorization")))
        if "recommendations" in url:
            return httpx.Response(200, json=[_movie(1), _movie(2)], request=httpx.Request("GET", url))
        if "watchlist" in url:
            return httpx.Response(200, json=[{"movie": _movie(3)}], request=httpx.Request("GET", url))
        return httpx.Response(200, json=[{"user_count": 9, "movie": _movie(4)}], request=httpx.Request("GET", url))

    monkeypatch.setattr(external.httpx, "get", fake_get)
    rows = external.trakt({"personal": "recommendations", "limit": 10}, "movie", "cid")
    assert [r["tmdb"] for r in rows] == ["1", "2"] and calls[-1][2] == "Bearer tok"
    rows = external.trakt({"personal": "watchlist"}, "movie", "cid")
    assert rows[0]["imdb"] == "tt0000003" and calls[-1][0].endswith("/sync/watchlist/movies/rank")
    rows = external.trakt({"chart": "recommended/daily", "limit": 5,
                           "filters": {"countries": ["us", "gb"], "languages": ["en"]}}, "movie", "cid")
    assert rows[0]["title"] == "Film 4"
    assert calls[-1][0].endswith("/movies/recommended/daily")
    assert calls[-1][1] == {"limit": 5, "countries": "us,gb", "languages": "en"} and calls[-1][2] is None


def test_personal_needs_sign_in(creds):
    with pytest.raises(external.SourceError, match="sign in to Trakt"):
        external.trakt({"personal": "watchlist"}, "movie", "cid")


def test_kometa_trakt_import():
    c = convert_collection("Suggested", {"trakt_chart": [
        {"chart": "recommended", "countries": "us, gb", "languages": "en", "limit": 5, "time_period": "daily"},
        {"chart": "watched", "limit": 10}]}, {})
    assert c["status"] == "ready", c["notes"]
    assert c["rule"]["sources"] == [
        {"type": "trakt", "chart": "recommended/daily", "limit": 5,
         "filters": {"countries": ["us", "gb"], "languages": ["en"]}},
        {"type": "trakt", "chart": "watched/weekly", "limit": 10}]
    p = convert_collection("Mine", {"trakt_recommendations": 30, "trakt_watchlist": "me",
                                    "trakt_userlist": {"userlist": "watchlist", "user": "someone"}}, {})
    assert p["rule"]["sources"] == [
        {"type": "trakt", "personal": "recommendations", "limit": 30},
        {"type": "trakt", "personal": "watchlist"},
        {"type": "trakt", "url": "https://trakt.tv/users/someone/watchlist"}]
    assert p["status"] == "ready"
