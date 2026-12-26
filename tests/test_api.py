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


def test_arrange_order(client):
    ids = []
    for name in ("Zeta", "Alpha", "Mid"):
        rule = {"name": name, "library": "1", "sources": [{"type": "plex", "filters": {}}], "limit": 3}
        ids.append(client.post("/api/collections", json={"rule": rule, "build": True}).json()["id"])
    draft = client.post("/api/collections", json={"rule": {"name": "Later", "library": "1", "draft": True,
                                                           "sources": [{"type": "plex", "filters": {}}]}}).json()
    order = [ids[1], draft["id"], ids[2], ids[0]]
    r = client.post("/api/libraries/1/order", json={"ids": order}).json()
    assert r == {"applied": 3, "waiting": 1, "failed": []}
    cols = {c["id"]: c["rule"] for c in client.get("/api/collections").json()}
    assert cols[ids[1]]["sort_title"] == "!001 Alpha"
    assert cols[ids[0]]["sort_title"] == "!004 Zeta"
    plex = {c["title"]: c["sort_title"] for c in client.get("/api/libraries/1/plex-collections").json()}
    assert plex["Zeta"] == "!004 Zeta"
    assert client.post("/api/libraries/1/order", json={"ids": [99999]}).status_code == 400


def test_whole_library_source_warns(client):
    rule = {"name": "Mix", "library": "1", "sources": [{"type": "plex", "filters": {}},
                                                       {"type": "tmdb", "list": "trending_week"}]}
    p = client.post("/api/preview", json=rule).json()
    assert any("no filters" in w for w in p["warnings"])
    one = client.post("/api/preview", json={**rule, "sources": [rule["sources"][1]]}).json()
    assert not any("no filters" in w for w in one["warnings"])


def test_library_visibility(client):
    libs = client.get("/api/libraries?all=true").json()
    assert {l["key"] for l in libs} == {"1", "2"} and not any(l["hidden"] for l in libs)
    assert client.post("/api/libraries/visibility", json={"hidden": ["2"]}).json() == {"hidden": ["2"]}
    assert [l["key"] for l in client.get("/api/libraries").json()] == ["1"]
    assert client.post("/api/libraries/visibility", json={"hidden": ["1", "2"]}).status_code == 400
    assert client.post("/api/libraries/visibility", json={"hidden": []}).status_code == 200


def test_build_drafts_in_background(client):
    import time as _t
    rules_ = [{"name": f"D{i}", "library": "1", "draft": True, "limit": 3,
               "sources": [{"type": "plex", "filters": {}}]} for i in range(3)]
    client.post("/api/collections/bulk", json={"rules": rules_})
    j = client.post("/api/build-drafts", json={"library": "1"}).json()
    assert j["total"] == 3
    for _ in range(50):
        j = client.get("/api/job").json()
        if not j["running"]:
            break
        _t.sleep(0.1)
    assert j["ok"] == 3 and not any(c["rule"]["draft"] for c in client.get("/api/collections").json())
    assert client.post("/api/build-drafts", json={}).status_code == 400


def test_top_rated_by_year_pack(client):
    libs = client.get("/api/libraries").json()
    lib = next(l for l in libs if l["type"] == "movie")["key"]
    packs = {p["id"]: p for p in client.get(f"/api/starter-packs/{lib}").json()}
    rules = packs["years"]["rules"]
    assert rules and rules[0]["name"].startswith("Top Rated of ")
    years = [int(r["name"].rsplit(" ", 1)[1]) for r in rules]
    assert years == sorted(years, reverse=True)
    q = rules[0]["sources"][0]["search"]
    y = years[0]
    assert q["release.after"] == f"{y}-01-01" and q["votes.gte"] == 1000 and q["sort_by"] == "rating.desc"
    assert rules[0]["limit"] == 250 and rules[0]["sort"] == "source"


def test_top_rated_by_decade_and_genre_packs(client):
    libs = client.get("/api/libraries").json()
    lib = next(l for l in libs if l["type"] == "movie")["key"]
    packs = {p["id"]: p for p in client.get(f"/api/starter-packs/{lib}").json()}
    dec = packs["decades_top"]["rules"]
    assert dec and all(r["name"].startswith("Top Rated of the ") for r in dec)
    for r in dec:
        q = r["sources"][0]["search"]
        start = int(q["release.after"][:4])
        assert q["release.before"] == f"{start + 9}-12-31"
        assert q["votes.gte"] == (1000 if start >= 2000 else 100)
    gen = {r["name"]: r["sources"][0]["search"] for r in packs["genres_top"]["rules"]}
    assert len(gen) == 21
    assert gen["Top Rated in Horror"]["genre.not"] == "documentary"
    assert "genre.not" not in gen["Top Rated in Documentary"]
    assert gen["Top Rated in Sci-Fi"]["genre"] == "sci-fi" and gen["Top Rated in Sci-Fi"]["votes.gte"] == 10000



def test_popular_by_genre_pack(client):
    libs = client.get("/api/libraries").json()
    lib = next(l for l in libs if l["type"] == "movie")["key"]
    packs = {p["id"]: p for p in client.get(f"/api/starter-packs/{lib}").json()}
    rules = {r["name"]: r for r in packs["genres_popular"]["rules"]}
    assert len(rules) == 21
    q = rules["Popular in Horror"]["sources"][0]["search"]
    assert q["sort_by"] == "popularity.asc" and q["genre.not"] == "documentary" and "popularity.gte" not in q
    assert rules["Popular in Horror"]["limit"] == 250 and rules["Popular in Horror"]["schedule"] == "daily"
    assert rules["Popular in Western"]["schedule"] == "weekly"
    assert "genre.not" not in rules["Popular in Documentary"]["sources"][0]["search"]


def test_default_poster(client):
    st = client.get("/api/settings").json()
    assert st["default_poster"] == {"style": "none"} and not st["default_poster_set"]
    # bad styles are cleaned: only looks that work for any collection
    r = client.post("/api/settings", json={"default_poster": {"style": "mediux"}}).json()
    assert r["default_poster"] == {"style": "none"}
    r = client.post("/api/settings", json={"default_poster": {"style": "title", "font": "classic", "upload_id": "x"}}).json()
    assert r["default_poster"] == {"style": "title", "color": "auto", "font": "classic"} and r["default_poster_set"]
    # collections sent without a poster (Kometa import, the API) get the default
    base = {"library": "1", "sources": [{"type": "plex", "filters": {"decade": 1980}}]}
    client.post("/api/collections/bulk", json={"rules": [dict(base, name="Imported")]})
    client.post("/api/collections", json={"rule": dict(base, name="Via API")})
    # ones that chose a look keep it
    client.post("/api/collections", json={"rule": dict(base, name="Chosen", poster={"style": "mosaic"})})
    got = {c["rule"]["name"]: c["rule"]["poster"]["style"] for c in client.get("/api/collections").json()}
    assert got == {"Imported": "title", "Via API": "title", "Chosen": "mosaic"}
