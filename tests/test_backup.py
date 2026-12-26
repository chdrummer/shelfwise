"""Backup, restore and refresh."""
import base64

from app import db, poster_service


def _rule(name, lib="1", **kw):
    return {"name": name, "library": lib, "sources": [{"type": "plex", "filters": {"genre": ["Horror"]}}], **kw}


def test_backup_round_trip(client):
    db.set_setting("tmdb_key", "secret-tmdb")
    db.set_setting("radarr", {"url": "http://radarr:7878", "api_key": "rk", "quality_profile_id": 4})
    pid = "0123456789abcdef"
    (poster_service.upload_dir() / f"{pid}.jpg").write_bytes(b"\xff\xd8fakejpeg")
    a = client.post("/api/collections", json={"rule": _rule("Horror", poster={"style": "upload", "upload_id": pid})}).json()
    client.post("/api/collections", json={"rule": _rule("Built", sort_title="!001")})

    r = client.get("/api/backup")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    bk = r.json()
    assert bk["kind"] == "shelfwise-backup" and len(bk["collections"]) == 2
    assert bk["collections"][0]["library_name"]  # libraries are matched by name later
    assert "tmdb_key" not in bk["settings"] and "api_key" not in bk["settings"]["radarr"]
    assert pid in bk["poster_uploads"]
    with_keys = client.get("/api/backup?keys=true").json()
    assert with_keys["settings"]["tmdb_key"] == "secret-tmdb" and with_keys["settings"]["radarr"]["api_key"] == "rk"

    # merge into the same install: everything already exists
    res = client.post("/api/restore", json={"data": bk}).json()
    assert res["added"] == 0 and len(res["skipped"]) == 2

    # replace: wipe and restore as drafts, poster file comes back
    (poster_service.upload_dir() / f"{pid}.jpg").unlink()
    db.set_setting("tmdb_key", None)
    res = client.post("/api/restore", json={"data": with_keys, "mode": "replace"}).json()
    assert res["added"] == 2 and "API keys" in res["settings"]
    cols = client.get("/api/collections").json()
    assert all(c["rule"]["draft"] for c in cols)
    assert [c["rule"].get("sort_title") for c in cols] == ["", "!001"]  # sort titles come back too
    assert (poster_service.upload_dir() / f"{pid}.jpg").exists()
    assert db.get_setting("tmdb_key") == "secret-tmdb"
    assert db.get_setting("radarr")["api_key"] == "rk"


def test_restore_maps_libraries_by_name(client):
    libs = client.get("/api/libraries").json()
    movies = next(l for l in libs if l["type"] == "movie")
    bk = {"kind": "shelfwise-backup", "version": 1,
          "libraries": {"99": {"name": movies["title"], "type": "movie"}, "77": {"name": "Anime", "type": "show"}},
          "collections": [{"rule": _rule("Moved", lib="99")}, {"rule": _rule("Lost", lib="77")}]}
    res = client.post("/api/restore", json={"data": bk}).json()
    assert res["added"] == 1
    assert res["skipped"][0]["name"] == "Lost" and "Anime" in res["skipped"][0]["reason"]
    moved = next(c for c in client.get("/api/collections").json() if c["rule"]["name"] == "Moved")
    assert moved["rule"]["library"] == movies["key"]


def test_restore_rejects_other_files(client):
    r = client.post("/api/restore", json={"data": {"collections": []}})
    assert r.status_code == 400 and "isn't a Shelfwise backup" in r.json()["detail"]


def test_refresh_libraries(client):
    r = client.post("/api/libraries/refresh")
    assert r.status_code == 200 and all(l["items"] > 0 for l in r.json())


def test_backups_in_appdata(client, monkeypatch):
    from app import backup, config
    client.post("/api/collections", json={"rule": _rule("Horror")})
    db.set_setting("tmdb_key", "k")
    r = client.post("/api/backups").json()
    assert r["collections"] == 1
    path = config.CONFIG_DIR / "backups" / r["name"]
    assert path.exists() and '"tmdb_key": "k"' in path.read_text()  # keys kept in the private folder

    info = client.get("/api/backups").json()
    assert info["files"][0]["name"] == r["name"] and info["auto"]["schedule"] == "off"
    assert client.get(f"/api/backups/{r['name']}").json()["kind"] == "shelfwise-backup"
    assert client.get("/api/backups/..%2Fshelfwise.db").status_code == 404

    res = client.post(f"/api/backups/{r['name']}/restore", json={"mode": "replace"}).json()
    assert res["added"] == 1

    # automatic backups: due when switched on, older ones pruned past "keep"
    client.post("/api/backups/auto", json={"schedule": "daily", "keep": 2})
    assert backup.auto_due()
    names = []
    for i in range(4):
        monkeypatch.setattr(backup.time, "strftime", lambda f, i=i: f.replace("%Y-%m-%d-%H%M%S", f"2026-01-0{i + 1}-000000"))
        names.append(backup.save_to_folder(None, auto=True)["name"])
    autos = sorted(f["name"] for f in client.get("/api/backups").json()["files"] if f["auto"])
    assert autos == sorted(names[-2:])
    assert not backup.auto_due()

    assert client.delete(f"/api/backups/{r['name']}").json()["ok"]
    assert all(f["name"] != r["name"] for f in client.get("/api/backups").json()["files"])


def test_newer_settings_come_back(client):
    from app import franchises, schedule, webhooks
    client.post("/api/settings", json={"watch_region": "ca", "schedule": {"build_time": "05:30", "build_day": 2},
                                       "default_poster": {"style": "title", "font": "classic"}})
    client.post("/api/franchises/1/settings", json={"enabled": True, "min_items": 4, "remove_suffix": "Saga"})
    franchises._exclude("1", "10")
    client.post("/api/backups/auto", json={"schedule": "weekly", "keep": 3})
    tok = webhooks.token()
    plain, full = client.get("/api/backup").json(), client.get("/api/backup?keys=true").json()
    assert "webhook_token" not in plain["settings"] and tok not in str(plain)

    def wipe():
        for k in ("watch_region", "build_time", "build_day", "default_poster", "franchises", "auto_backup", "webhook_token"):
            db.set_setting(k, None)
    wipe()
    # as if the backup came from a server where this library had another key
    old = plain["libraries"].pop("1")
    plain["libraries"]["55"] = old
    plain["settings"]["franchises"][0]["library"] = "55"
    res = client.post("/api/restore", json={"data": plain}).json()
    assert {"default poster", "build times", "streaming country", "automatic franchises", "automatic backups"} <= set(res["settings"])
    st = client.get("/api/settings").json()
    assert st["watch_region"] == "CA" and st["default_poster"] == {"style": "title", "color": "auto", "font": "classic"}
    assert schedule.settings() == {"build_time": "05:30", "build_day": 2}
    f = franchises.settings("1")
    assert f["enabled"] and f["min_items"] == 4 and f["remove_suffix"] == "Saga" and f["exclude"] == ["10"]
    from app import main
    assert franchises.due(main.backend()) == []  # doesn't start making collections straight away
    auto = client.get("/api/backups").json()["auto"]
    assert auto["schedule"] == "weekly" and auto["keep"] == 3

    # the webhook address comes back with keys, unless one is already in use here
    wipe()
    client.post("/api/restore", json={"data": full})
    assert webhooks.token() == tok
    new = webhooks.new_token()
    client.post(f"/api/webhook/{new}", json={"eventType": "Test", "movie": {}})
    client.post("/api/restore", json={"data": full})
    assert webhooks.token() == new

    # settings left out when asked, and removed franchises are added to, not replaced, in a merge
    wipe()
    client.post("/api/restore", json={"data": full, "settings": False})
    assert client.get("/api/settings").json()["watch_region"] == "US"
    franchises._exclude("1", "20")
    client.post("/api/restore", json={"data": full})
    assert franchises.settings("1")["exclude"] == ["20", "10"]


def test_arranged_order_comes_back(client):
    ids = [client.post("/api/collections", json={"rule": _rule(n)}).json()["id"] for n in ("A", "B", "C")]
    client.post("/api/libraries/1/order", json={"ids": [ids[2], ids[0], ids[1]]})
    bk = client.get("/api/backup").json()
    order = lambda: [c["rule"]["name"] for c in sorted(client.get("/api/collections").json(), key=lambda c: c["rule"]["sort_title"])]
    client.post("/api/restore", json={"data": bk, "mode": "replace"})
    assert order() == ["C", "A", "B"]
    # adding to an arranged library: after what's there, in the same order
    for c in client.get("/api/collections").json():
        client.delete(f"/api/collections/{c['id']}")
    x = [client.post("/api/collections", json={"rule": _rule(n)}).json()["id"] for n in ("X", "Y")]
    client.post("/api/libraries/1/order", json={"ids": x})
    client.post("/api/restore", json={"data": bk})
    assert order() == ["X", "Y", "C", "A", "B"]


def test_older_backup_without_the_new_settings(client):
    client.post("/api/settings", json={"watch_region": "GB"})
    bk = {"kind": "shelfwise-backup", "version": 1, "libraries": {}, "collections": [], "settings": {"hidden_libraries": []}}
    res = client.post("/api/restore", json={"data": bk}).json()
    assert res["settings"] == [] and client.get("/api/settings").json()["watch_region"] == "GB"
