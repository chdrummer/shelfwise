def test_end_to_end_demo(client):
    st = client.get("/api/status").json()
    assert st["connected"] and st["demo"]
    libs = client.get("/api/libraries").json()
    lib = libs[0]["key"]
    rule = {"name": "80s", "library": lib, "sources": [{"type": "plex", "filters": {"decade": 1980}}]}
    p = client.post("/api/preview", json=rule).json()
    assert p["total"] > 0 and not p["exists"] and p["to_add"] == p["total"]
    row = client.post("/api/collections", json={"rule": rule, "build": True}).json()
    assert row["result"]["status"] == "ok"
    p2 = client.post("/api/preview", json=rule).json()
    assert p2["exists"] and p2["to_add"] == 0 and p2["to_remove"] == 0
    # narrowing the rule shows removals in the preview
    narrow = dict(rule, limit=3)
    p3 = client.post("/api/preview", json=narrow).json()
    assert p3["to_remove"] == p2["total"] - 3
    # duplicates are refused
    assert client.post("/api/collections", json={"rule": rule}).status_code == 400
    # validation errors are friendly
    r = client.post("/api/preview", json={"library": lib, "sources": []})
    assert r.status_code == 400 and "name" in r.json()["detail"]


def test_packs_and_bulk(client):
    packs = client.get("/api/starter-packs/1").json()
    decades = next(p for p in packs if p["id"] == "decades")
    res = client.post("/api/collections/bulk", json={"rules": decades["rules"], "build": True}).json()
    assert res["created"] == len(decades["rules"])
    assert all(r["status"] == "ok" for r in res["results"])
    again = client.post("/api/collections/bulk", json={"rules": decades["rules"]}).json()
    assert again["created"] == 0 and len(again["skipped"]) == len(decades["rules"])


def test_kometa_import_flow(client):
    yaml_text = "collections:\n  Trending:\n    tmdb_trending_weekly: 20\n"
    cfg = "libraries:\n  Movies:\n    collection_files:\n      - default: decade\n"
    res = client.post("/api/import/kometa", json={"files": [{"name": "config.yml", "content": cfg}],
                                                    "text": yaml_text}).json()
    assert res["collections"][0]["status"] == "ready"
    assert res["pack_rules"] and res["packs"][0]["library_key"] == "1"
    rule = dict(res["collections"][0]["rule"], library="1")
    out = client.post("/api/collections/bulk", json={"rules": [rule]}).json()
    assert out["created"] == 1
    cols = client.get("/api/collections").json()
    assert cols[0]["rule"]["draft"] is True
    run = client.post(f"/api/collections/{cols[0]['id']}/run").json()
    assert run["status"] == "ok"
    assert client.get(f"/api/collections/{cols[0]['id']}").json()["rule"]["draft"] is False


def test_delete_and_settings(client):
    rule = {"name": "X", "library": "1", "sources": [{"type": "plex", "filters": {}}], "limit": 5}
    row = client.post("/api/collections", json={"rule": rule, "build": True}).json()
    out = client.delete(f"/api/collections/{row['id']}?remove_from_plex=true").json()
    assert out["removed_from_plex"]
    s = client.post("/api/settings", json={"tmdb_key": "abcdef1234567890abcdef1234567890"}).json()
    assert "…" in s["tmdb_key"]
    # sending the masked value back does not overwrite the key
    client.post("/api/settings", json={"tmdb_key": s["tmdb_key"]})
    from app import db
    assert db.get_setting("tmdb_key") == "abcdef1234567890abcdef1234567890"


def test_image_path_guard(client):
    assert client.get("/api/image", params={"path": "http://evil"}).status_code == 400
