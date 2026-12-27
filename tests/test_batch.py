import threading
import time

from app import batch, rules


def _wait(client, tries=100):
    for _ in range(tries):
        j = client.get("/api/job").json()
        if not j["running"]:
            return j
        time.sleep(0.05)
    raise AssertionError("still running")


def _rule(name, **kw):
    return {"name": name, "library": "1", "limit": 3, "sources": [{"type": "plex", "filters": {}}], **kw}


def test_bulk_builds_in_the_background_with_progress(client, monkeypatch):
    gate = threading.Event()
    real = rules.run_collection

    def slow(cid, *a, **kw):
        assert gate.wait(10)
        return real(cid, *a, **kw)
    monkeypatch.setattr(rules, "run_collection", slow)
    r = client.post("/api/collections/bulk", json={"rules": [_rule(f"P{i}") for i in range(6)],
                                                   "build": True, "background": True}).json()
    ids = [c["id"] for c in r["collections"]]
    assert r["created"] == 6 and r["results"] == [] and r["job"]["total"] == 6
    time.sleep(0.2)
    j = client.get("/api/job").json()
    assert j["running"] and j["active"] and j["waiting"]
    assert len(j["active"]) + len(j["waiting"]) == 6
    # more can be added while it runs, and nothing is queued twice
    more = client.post("/api/collections/bulk", json={"rules": [_rule("Later")], "build": True, "background": True}).json()
    assert more["job"]["total"] == 7
    assert batch.start(ids, None)["total"] == 7
    gate.set()
    j = _wait(client)
    assert (j["ok"], j["errors"], j["done"], j["total"], j["pct"]) == (7, 0, 7, 7, 100)
    assert set(j["results"]) == {str(i) for i in ids + [more["collections"][0]["id"]]}
    assert all(c["last_status"] == "ok" for c in client.get("/api/collections").json())


def test_one_failure_shows_on_that_collection_only(client, monkeypatch):
    real = rules.run_collection

    def flaky(cid, *a, **kw):
        if rules.db.get_collection(cid)["rule"]["name"] == "Bad":
            raise RuntimeError("Plex said no")
        return real(cid, *a, **kw)
    monkeypatch.setattr(rules, "run_collection", flaky)
    r = client.post("/api/collections/bulk", json={"rules": [_rule("Good"), _rule("Bad")],
                                                   "build": True, "background": True}).json()
    ids = {c["name"]: str(c["id"]) for c in r["collections"]}
    j = _wait(client)
    assert (j["ok"], j["errors"]) == (1, 1)
    assert j["results"][ids["Bad"]]["status"] == "error" and j["results"][ids["Good"]]["status"] == "ok"


def test_deleted_while_waiting_is_skipped(client):
    r = client.post("/api/collections/bulk", json={"rules": [_rule("Gone")]}).json()
    cid = r["collections"][0]["id"]
    client.delete(f"/api/collections/{cid}")
    from app import main
    batch.start([cid], main.backend())
    j = _wait(client)
    assert (j["done"], j["ok"], j["errors"]) == (1, 0, 0)


def test_build_all_in_the_background(client):
    client.post("/api/collections/bulk", json={"rules": [_rule("A"), _rule("B"), _rule("Off", enabled=False)]})
    assert client.post("/api/run-all", json={"background": True}).json()["total"] == 2
    j = _wait(client)
    assert (j["ok"], j["errors"]) == (2, 0)
    assert len(client.post("/api/run-all").json()) == 2  # without it, waits and returns every result
