import time

from app import db, main, rules


def _add(name, **kw):
    return db.add_collection(rules.normalize({"name": name, "library": "1", "limit": 3, "summary": "keep me",
                                              "sources": [{"type": "plex", "filters": {"decade": 1990}}], **kw}))["id"]


def _do(client, ids, action, **kw):
    return client.post("/api/collections/selected", json={"ids": ids, "action": action, **kw})


def _rule(cid):
    return db.get_collection(cid)["rule"]


def test_schedule_and_pause_change_only_that(client):
    a, b, other = _add("A"), _add("B", schedule="weekly"), _add("Other")
    before = {i: _rule(i) for i in (a, b, other)}
    assert _do(client, [a, b, a, 999], "schedule", schedule="manual").json() == {"changed": 2, "failed": []}
    assert _do(client, [str(a)], "pause").json()["changed"] == 1
    assert _rule(a) == {**before[a], "schedule": "manual", "enabled": False}
    assert _rule(b) == {**before[b], "schedule": "manual"} and _rule(other) == before[other]
    _do(client, [a, b], "resume")
    assert _rule(a)["enabled"] and _rule(b)["enabled"]


def test_build_only_the_selected(client):
    a, b, draft, paused = _add("A"), _add("B"), _add("D", draft=True), _add("P", enabled=False)
    r = _do(client, [a, draft, paused], "build").json()
    assert r["job"]["total"] == 3
    for _ in range(200):
        if not client.get("/api/job").json()["running"]:
            break
        time.sleep(0.02)
    ran = {i: db.get_collection(i)["last_status"] for i in (a, b, draft, paused)}
    assert ran == {a: "ok", b: None, draft: "ok", paused: "ok"}
    assert not _rule(draft)["draft"] and not _rule(paused)["enabled"]  # still paused


def test_delete_with_and_without_plex(client, monkeypatch):
    b = main.backend()
    asked = []

    def gone(lib, name):
        asked.append(name)
        if name == "Stuck":
            raise RuntimeError("Plex said no")
        return True
    monkeypatch.setattr(b, "delete_collection", gone)
    ids = {n: _add(n, draft=n == "Draft") for n in ("A", "Stuck", "Draft", "Quiet")}
    r = _do(client, [ids["A"], ids["Stuck"], ids["Draft"]], "delete", remove_from_plex=True).json()
    assert r == {"changed": 2, "failed": ["Stuck"]} and asked == ["A", "Stuck"]
    assert db.get_collection(ids["Stuck"]) and not db.get_collection(ids["A"]) and not db.get_collection(ids["Draft"])
    assert _do(client, [ids["Quiet"]], "delete").json()["changed"] == 1 and asked == ["A", "Stuck"]


def test_bad_requests(client):
    a = _add("A")
    assert _do(client, [], "pause").status_code == 400
    assert _do(client, "all", "delete").status_code == 400
    assert _do(client, [a], "schedule", schedule="hourly").status_code == 400
    assert _do(client, [a], "explode").status_code == 400
    assert db.get_collection(a)


def test_posters_for_some(client):
    a, b = _add("A"), _add("B")
    rules.run_many([a, b], main.backend())
    before = _rule(b)["poster"]
    r = client.post("/api/posters/apply", json={"library": "1", "ids": [a], "poster": {"style": "mosaic", "color": "red", "font": "bold"}}).json()
    assert r["updated"] == 1 and _rule(a)["poster"]["color"] == "red" and _rule(b)["poster"] == before
    assert client.post("/api/posters/apply", json={"library": "1", "ids": [], "poster": {"style": "mosaic"}}).json()["updated"] == 0
