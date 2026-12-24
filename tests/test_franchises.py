"""Automatic franchise collections."""
import time

import httpx

from app import config, db, franchises


def _wait(client):
    for _ in range(200):
        j = client.get("/api/franchises/job").json()
        if not j["running"]:
            return j
        time.sleep(0.05)
    raise AssertionError("job never finished")


def test_clean_name():
    s = {"remove_prefix": "The", "remove_suffix": "Collection"}
    assert franchises.clean_name("The Lord of the Rings Collection", s) == "Lord of the Rings"
    assert franchises.clean_name("Collection", s) == "Collection"
    assert franchises.clean_name("Theodore Collection", s) == "Theodore"


def test_lookup_remembers_movies(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(franchises, "_memo", None)
    calls = []

    def handler(req):
        mid = req.url.path.rsplit("/", 1)[-1]
        calls.append(mid)
        if mid == "3":
            return httpx.Response(404)
        col = {"id": 10, "name": "Star Wars Collection"} if mid in ("1", "2") else None
        return httpx.Response(200, json={"id": int(mid), "belongs_to_collection": col})

    c = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.themoviedb.org/3")
    out = franchises.lookup(["1", "2", "3", "4"], "k", client=c)
    assert out["1"][:2] == ["10", "Star Wars Collection"] and out["4"][0] is None and out["3"][0] is None
    assert (tmp_path / "cache" / "tmdb_franchises.json").exists()
    calls.clear()
    monkeypatch.setattr(franchises, "_memo", None)  # as after a restart
    franchises.lookup(["1", "2", "3", "4", "5"], "k", client=c)
    assert calls == ["5"]


def test_preview_apply_and_delete_keeps_it_gone(client):
    libs = client.get("/api/libraries").json()
    lib = next(l for l in libs if l["type"] == "movie")["key"]
    client.post(f"/api/franchises/{lib}/settings", json={"min_items": 2, "build": False, "remove_suffix": "Collection"})
    client.post(f"/api/franchises/{lib}/scan", json={"apply": False})
    j = _wait(client)
    rows = j["result"]["franchises"]
    assert rows and all(r["owned"] >= 2 and r["state"] == "new" for r in rows)
    assert not rows[0]["display"].endswith("Collection")

    client.post(f"/api/franchises/{lib}/scan", json={"apply": True})
    j = _wait(client)
    assert j["result"]["added"] == len(rows)
    made = [c for c in client.get("/api/collections").json() if (c["rule"].get("auto") or {}).get("kind") == "franchise"]
    assert len(made) == len(rows) and all(c["rule"]["draft"] for c in made)
    assert made[0]["rule"]["sources"][0] == {"type": "tmdb", "list": "collection", "id": made[0]["rule"]["auto"]["id"]}

    # delete one: it doesn't come back on the next scan, until you bring it back
    gone = made[0]
    client.delete(f"/api/collections/{gone['id']}")
    client.post(f"/api/franchises/{lib}/scan", json={"apply": True})
    assert _wait(client)["result"]["added"] == 0
    client.post(f"/api/franchises/{lib}/scan", json={"apply": False})
    states = {r["id"]: r["state"] for r in _wait(client)["result"]["franchises"]}
    assert states[gone["rule"]["auto"]["id"]] == "excluded"
    client.post(f"/api/franchises/{lib}/include/{gone['rule']['auto']['id']}")
    client.post(f"/api/franchises/{lib}/scan", json={"apply": True})
    assert _wait(client)["result"]["added"] == 1


def test_weekly_check_is_due_only_when_on(client):
    from app.main import backend
    b = backend()
    lib = next(l for l in b.libraries() if l.type == "movie").key
    db.set_setting("franchises", {lib: {"enabled": False}})
    assert franchises.due(b) == []
    db.set_setting("franchises", {lib: {"enabled": True, "last_scan": time.time() - 8 * 86400}})
    assert franchises.due(b) == [lib]
    db.set_setting("franchises", {lib: {"enabled": True, "last_scan": time.time()}})
    assert franchises.due(b) == []
