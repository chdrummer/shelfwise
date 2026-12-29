"""Radarr/Sonarr import webhooks."""
import time

from app import db, webhooks


def _backend(client):
    from app.main import backend
    return backend()


def test_parse_events():
    assert webhooks.parse({"eventType": "Test", "movie": {}})["test"]
    assert webhooks.parse({"eventType": "Grab", "movie": {"tmdbId": 1}}) is None
    m = webhooks.parse({"eventType": "Download", "isUpgrade": True,
                        "movie": {"tmdbId": 603, "imdbId": "tt0133093", "title": "The Matrix", "year": 1999}})
    assert m == {"kind": "movie", "ids": {"tmdb": "603", "imdb": "tt0133093"}, "title": "The Matrix",
                 "year": 1999, "app": "Radarr", "upgrade": True}
    s = webhooks.parse({"eventType": "Download", "series": {"tvdbId": 81189, "title": "Breaking Bad", "tmdbId": 0}})
    assert s["kind"] == "show" and s["ids"] == {"tvdb": "81189"} and s["app"] == "Sonarr"


def test_token_and_endpoint(client):
    info = client.get("/api/webhooks").json()
    path = info["path"]
    assert client.post("/api/webhook/wrong", json={"eventType": "Test"}).status_code == 404
    r = client.post(path, json={"eventType": "Test", "movie": {}})
    assert r.status_code == 200
    assert client.get("/api/webhooks").json()["history"][0]["result"] == "Connected"
    new = client.post("/api/webhooks/token").json()["path"]
    assert new != path and client.post(path, json={"eventType": "Test"}).status_code == 404


def test_import_rebuilds_only_matching_collections(client):
    b = _backend(client)
    lib = next(l for l in b.libraries() if l.type == "movie")
    items = b.all_items(lib.key)
    target = next(i for i in items if i.tmdb and i.genres)
    genre = target.genres[0]
    other = next(g for i in items for g in i.genres if g not in target.genres)
    a = client.post("/api/collections", json={"rule": {"name": "Has it", "library": lib.key,
        "sources": [{"type": "plex", "filters": {"genres": [genre]}}]}}).json()
    o = client.post("/api/collections", json={"rule": {"name": "Other", "library": lib.key,
        "sources": [{"type": "plex", "filters": {"genres": [other]}}],
        }}).json()
    webhooks._pending.clear()
    r = client.post(client.get("/api/webhooks").json()["path"],
                    json={"eventType": "Download", "movie": {"tmdbId": int(target.tmdb), "title": target.title}})
    assert r.json()["queued"]
    # a second import of the same title just joins the first
    client.post(client.get("/api/webhooks").json()["path"],
                json={"eventType": "Download", "movie": {"tmdbId": int(target.tmdb), "title": target.title}})
    assert len(webhooks.pending()) == 1
    assert webhooks.process_due(b, now=time.time() + 3600) == 1
    assert db.get_collection(a["id"])["last_run"] is not None
    assert db.get_collection(o["id"])["last_run"] is None
    assert "Has it" in webhooks.history()[0]["result"]


def test_not_in_plex_yet_retries_then_gives_up(client):
    b = _backend(client)
    webhooks._pending.clear()
    webhooks.receive({"eventType": "Download", "movie": {"tmdbId": 99999999, "title": "Not Yet"}})
    now = time.time() + 120
    for _ in range(len(webhooks.RETRY_AFTER)):
        webhooks.process_due(b, now=now)
        assert webhooks.pending() and webhooks.pending()[0]["title"] == "Not Yet"
        now += 3600
    webhooks.process_due(b, now=now)
    assert not webhooks.pending()
    assert "never showed" in webhooks.history()[0]["result"]


def test_webhook_skips_ui_password(client, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "AUTH_PASSWORD", "pw")
    path = webhooks.token()
    assert client.get("/api/webhooks").status_code == 401
    assert client.post(f"/api/webhook/{path}", json={"eventType": "Test"}).status_code == 200


def test_upgrades_are_skipped_but_new_imports_are_not(client):
    webhooks._pending.clear()
    movie = {"tmdbId": 603, "title": "The Matrix"}
    before = webhooks.history()
    for payload in ({"movie": movie}, {"series": {"tvdbId": 81189, "title": "Breaking Bad"}}):
        r = webhooks.receive({"eventType": "Download", "isUpgrade": True, **payload})
        assert r["queued"] is False and "upgrade" in r["note"]
    assert webhooks.pending() == [] and webhooks.history() == before
    assert webhooks.receive({"eventType": "Download", "isUpgrade": False, "movie": movie})["queued"]
    assert webhooks.receive({"eventType": "Download", "series": {"tvdbId": 81189, "title": "Breaking Bad"}})["queued"]
    # an upgrade right after a new import doesn't cancel or delay that import
    due = [p["due"] for p in webhooks.pending()]
    webhooks.receive({"eventType": "Download", "isUpgrade": True, "movie": movie})
    assert [p["due"] for p in webhooks.pending()] == due
    webhooks._pending.clear()
