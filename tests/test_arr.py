import json

import httpx
import pytest

from app import arr, db


def radarr_transport(state):
    def handler(req: httpx.Request):
        p = req.url.path.replace("/api/v3", "")
        state.setdefault("calls", []).append((req.method, p))
        if req.headers.get("X-Api-Key") != "key":
            return httpx.Response(401)
        if p == "/system/status":
            return httpx.Response(200, json={"version": "5.14.0"})
        if p == "/qualityprofile":
            return httpx.Response(200, json=[{"id": 4, "name": "HD-1080p"}])
        if p == "/rootfolder":
            return httpx.Response(200, json=[{"path": "/movies", "freeSpace": 1}])
        if p == "/tag" and req.method == "GET":
            return httpx.Response(200, json=[])
        if p == "/tag":
            return httpx.Response(201, json={"id": 9, "label": "shelfwise"})
        if p == "/movie" and req.method == "GET":
            return httpx.Response(200, json=[{"tmdbId": 949}])
        if p == "/movie/lookup/tmdb":
            t = int(req.url.params["tmdbId"])
            if t == 404:
                return httpx.Response(404)
            return httpx.Response(200, json={"tmdbId": t, "title": f"Movie {t}", "year": 2001})
        if p == "/movie" and req.method == "POST":
            state.setdefault("added", []).append(json.loads(req.content))
            return httpx.Response(201, json={"id": 1})
        return httpx.Response(404)
    return httpx.MockTransport(handler)


@pytest.fixture
def setup_radarr(client):
    arr.save_settings("radarr", {"url": "radarr:7878", "api_key": "key", "quality_profile_id": 4,
                                 "root_folder": "/movies"})
    return client


def test_test_and_settings(setup_radarr):
    s = arr.public_settings("radarr")
    assert s["url"] == "http://radarr:7878" and "…" not in s["url"] and s["configured"]
    r = arr.test("radarr", transport=radarr_transport({}))
    assert r["ok"] and r["quality_profiles"] == [{"id": 4, "name": "HD-1080p"}]
    with pytest.raises(arr.ArrError, match="API key"):
        arr.test("radarr", api_key="wrong-key-123456", transport=radarr_transport({}))


def test_add_missing_skips_existing_and_caps(setup_radarr):
    state = {}
    rows = [{"tmdb": "949", "title": "Heat", "year": 1995},          # already in Radarr
            {"tmdb": "100", "title": "A", "year": 2000},
            {"tmdb": "100", "title": "A", "year": 2000},             # duplicate row
            {"tmdb": "404", "title": "Gone", "year": 1990},          # lookup fails
            {"tmdb": "101", "title": "B", "year": 2001},
            {"tmdb": "102", "title": "C", "year": 2002}]
    out = arr.add_missing("movie", rows, {"max": 2}, transport=radarr_transport(state))
    assert out["added"] == ["A (2000)", "B (2001)"]
    assert out["existing"] == ["Heat (1995)"] and out["skipped"] == 1 and len(out["failed"]) == 1
    sent = state["added"][0]
    assert sent["qualityProfileId"] == 4 and sent["rootFolderPath"] == "/movies" and sent["tags"] == [9]
    assert sent["addOptions"] == {"searchForMovie": True}
    assert "sent 2 to Radarr" in arr.summary(out)


def test_not_configured(client):
    with pytest.raises(arr.ArrError, match="Set up Radarr"):
        arr.add_missing("movie", [{"tmdb": "1", "title": "x"}])


def test_sonarr_lookup_by_tvdb(client):
    arr.save_settings("sonarr", {"url": "http://sonarr:8989", "api_key": "key", "quality_profile_id": 1,
                                 "root_folder": "/tv", "monitor": "firstSeason"})
    state = {}

    def handler(req):
        p = req.url.path.replace("/api/v3", "")
        if p == "/tag" and req.method == "GET":
            return httpx.Response(200, json=[{"id": 3, "label": "shelfwise"}])
        if p == "/series" and req.method == "GET":
            return httpx.Response(200, json=[])
        if p == "/series/lookup":
            assert req.url.params["term"] == "tvdb:81189"
            return httpx.Response(200, json=[{"tvdbId": 81189, "title": "Breaking Bad", "year": 2008}])
        if p == "/series" and req.method == "POST":
            state["body"] = json.loads(req.content)
            return httpx.Response(201, json={"id": 5})
        return httpx.Response(404)
    out = arr.add_missing("show", [{"tvdb": "81189", "title": "Breaking Bad", "year": 2008}],
                          transport=httpx.MockTransport(handler))
    assert out["added"] == ["Breaking Bad (2008)"]
    assert state["body"]["addOptions"]["monitor"] == "firstSeason" and state["body"]["tags"] == [3]


def test_api_endpoints(setup_radarr):
    c = setup_radarr
    st = c.get("/api/status").json()
    assert st["has_radarr"] and not st["has_sonarr"]
    s = c.get("/api/arr/settings").json()
    assert s["radarr"]["configured"] and s["radarr"]["api_key"] == "set"
    # saving the masked key back keeps the real one
    c.post("/api/arr/settings", json={"service": "radarr", "values": {"api_key": s["radarr"]["api_key"], "tag": "lists"}})
    assert db.get_setting("radarr")["api_key"] == "key"
    r = c.post("/api/arr/test", json={"service": "radarr"}).json()
    assert r["ok"] is False  # no real Radarr here
    rule = {"name": "X", "library": "1", "sources": [{"type": "tmdb", "list": "popular"}],
            "arr": {"add_missing": True, "max": "500"}}
    assert c.post("/api/preview", json=rule).status_code == 200
    from app import rules
    assert rules.normalize(rule)["arr"]["max"] == 200


def test_kometa_maps_add_missing():
    from app.kometa_import import convert_collection
    c = convert_collection("T", {"tmdb_popular": 20, "radarr_add_missing": True}, {})
    assert c["rule"]["arr"]["add_missing"] is True and c["status"] == "ready"
