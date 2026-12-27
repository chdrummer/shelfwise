"""Collections that were in Plex before Shelfwise are only changed with permission, and can be put back."""
import time

import pytest

from app import db, main, originals, plex_backend, rules
from app.media import Item
from app.plex_backend import PlexBackend
from fake_plex import FakePlex


def _rule(name="1980s", **kw):
    return {"name": name, "library": "1", "sources": [{"type": "plex", "filters": {"decade": 1980}}], **kw}


@pytest.fixture
def theirs(client):
    """A demo server where something else already made a “1980s” collection."""
    b = main.backend()
    keys = [i.key for i in b.all_items("1")[:40]]
    b._collections[("1", "1980s")] = list(keys)
    b._not_ours.add(("1", "1980s"))
    return b, keys


def _in_plex(b, name="1980s"):
    return b._collections.get(("1", name))


def _wait(client):
    for _ in range(300):
        j = client.get("/api/job").json()
        if not j["running"]:
            return j
        time.sleep(0.02)


def test_a_build_leaves_it_alone_until_told(client, theirs):
    b, keys = theirs
    p = client.post("/api/preview", json=_rule()).json()
    assert p["exists"] and p["theirs"] and p["existing_count"] == 40 and p["to_remove"]
    row = client.post("/api/collections", json={"rule": _rule(), "build": True}).json()
    assert row["result"]["status"] == "held" and "already in Plex (40 titles)" in row["result"]["message"]
    assert _in_plex(b) == keys and row["rule"]["draft"] and not row["fails"]
    assert rules.due_builds() == []  # scheduled builds don't touch it either
    # deleting ours never deletes theirs
    client.delete(f"/api/collections/{row['id']}?remove_from_plex=true")
    assert _in_plex(b) == keys


def test_take_over_then_put_back(client, theirs):
    b, keys = theirs
    cid = client.post("/api/collections", json={"rule": _rule(draft=True)}).json()["id"]
    assert client.post("/api/in-plex", json={"ids": [cid]}).json()["collections"] == [
        {"library": "1", "name": "1980s", "count": 40, "smart": False}]
    r = client.post(f"/api/collections/{cid}/run?take_over=true").json()
    assert r["status"] == "ok" and "saved the original" in r["message"] and _in_plex(b) != keys
    row = client.get("/api/collections").json()[0]
    assert row["original"] and not row["rule"]["draft"] and "take_over" not in row["rule"]
    # from now on it's ours: no more questions
    assert client.post("/api/in-plex", json={"ids": [cid]}).json()["collections"] == []
    assert not client.post("/api/preview", json=row["rule"]).json()["theirs"]
    again = client.post(f"/api/collections/{cid}/run").json()
    assert again["status"] == "ok" and "original" not in again["message"]
    # undo
    r = client.post(f"/api/collections/{cid}/put-back").json()
    assert r["message"] == "Restored the original “1980s” with 40 titles" and _in_plex(b) == keys
    row = client.get("/api/collections").json()[0]
    assert row["rule"]["draft"] and not row["original"]
    assert client.post(f"/api/collections/{cid}/run").json()["status"] == "held"  # asks again
    assert client.post(f"/api/collections/{cid}/put-back").status_code == 400


def test_starter_packs_drafts_and_selected(client, theirs):
    b, keys = theirs
    new = [_rule(), _rule("1990s")]
    client.post("/api/collections/bulk", json={"rules": new, "build": True, "background": True})
    j = _wait(client)
    assert (j["ok"], j["held"], j["errors"]) == (1, 1, 0) and _in_plex(b) == keys and _in_plex(b, "1990s")
    ids = [c["id"] for c in client.get("/api/collections").json()]
    client.post("/api/collections/selected", json={"ids": ids, "action": "build"})
    assert _wait(client)["held"] == 1 and _in_plex(b) == keys
    client.post("/api/build-drafts", json={"library": "1", "take_over": True})
    assert _wait(client)["ok"] == 1 and _in_plex(b) != keys


def test_permission_is_for_that_name_only(client, theirs):
    b, keys = theirs
    r = rules.normalize(_rule("Other", take_over=True, built_as="1|other"))
    assert r["take_over"] == r["built_as"] == "1|other"
    moved = rules.normalize({**r, "name": "1980s"})
    assert "take_over" not in moved and "built_as" not in moved
    # renaming a built one onto theirs asks too, and doesn't delete anything of theirs
    row = client.post("/api/collections", json={"rule": _rule("Mine"), "build": True}).json()
    row = client.put(f"/api/collections/{row['id']}", json={"rule": {**row["rule"], "name": "1980s"}, "build": True}).json()
    assert row["result"]["status"] == "held" and _in_plex(b) == keys


def test_franchises_ask_too(client, theirs):
    from app import franchises
    b, _ = theirs
    first = franchises.preview(b, "1")["franchises"][0]["display"]
    b._collections[("1", first)] = ["x"]
    b._not_ours.add(("1", first))
    assert franchises.apply(b, "1")["held"] == 1 and _in_plex(b, first) == ["x"]


def test_ones_built_by_older_versions_are_ours(client, theirs):
    cid = db.add_collection({**rules.normalize(_rule()), "schedule": "daily"})["id"]
    db.record_run(cid, "ok", "Updated")
    draft = db.add_collection({**rules.normalize(_rule("D")), "draft": True})["id"]
    db.set_setting("built_as_added", None)
    rules.mark_built_before()
    assert db.get_collection(cid)["rule"]["built_as"] == "1|1980s" and "built_as" not in db.get_collection(draft)["rule"]
    assert rules.run_collection(cid, main.backend())["status"] == "ok"


# ---- the same against a pretend Plex server --------------------------------------------------

@pytest.fixture
def plex(monkeypatch, client):
    monkeypatch.setattr(plex_backend, "BUSY_WAITS", (0.01, 0.01, 0.01))
    f = FakePlex()
    yield f
    f.close()


def _build(plex, b, rule, want, monkeypatch):
    cid = db.add_collection(rules.normalize(rule))["id"]
    monkeypatch.setattr(rules, "resolve", lambda *a, **k: rules.Resolution(
        items=[Item(key=str(k), title=f"Movie {k}") for k in want]))
    return cid, rules.run_collection(cid, b)


def test_real_requests_take_over_and_put_back(plex, monkeypatch):
    before = {"title": "Best Of", "sort": "!05 Best", "keys": ["5", "3", "9", "7"], "labels": ["Kometa"], "mode": 2,
              "summary": "Made by Kometa", "home": 1}
    plex.cols[9100] = {**before, "keys": list(before["keys"]), "labels": ["Kometa"]}
    b = PlexBackend(plex.url, "t")
    rule = {"name": "best of", "library": "1", "summary": "Ours", "sort": "source", "sort_title": "!001 best of",
            "visibility": {"home": False}, "sources": [{"type": "plex"}]}
    cid, r = _build(plex, b, rule, [1, 2, 3], monkeypatch)
    assert r["status"] == "held" and plex.writes == []  # nothing was sent to Plex
    originals.allow([cid])
    r = rules.run_collection(cid, b)
    assert r["status"] == "ok" and plex.cols[9100]["keys"] == ["1", "2", "3"]
    now = plex.cols[9100]
    assert now["summary"] == "Ours" and now["home"] == 0 and "Shelfwise" in now["labels"]
    assert rules.put_back(cid, b)["message"].endswith("with 4 titles")
    assert plex.cols[9100] == before and len(plex.cols) == 1


def test_put_back_uses_the_old_order_type(plex, monkeypatch):
    plex.cols[9100] = {"title": "A", "sort": "A", "keys": ["5", "3"], "labels": [], "mode": 1}
    b = PlexBackend(plex.url, "t")
    cid, _ = _build(plex, b, {"name": "A", "library": "1", "sort": "source", "take_over": True,
                              "sources": [{"type": "plex"}]}, [1, 2], monkeypatch)
    assert plex.cols[9100]["mode"] == 2
    rules.put_back(cid, b)
    assert plex.cols[9100]["mode"] == 1 and sorted(plex.cols[9100]["keys"]) == ["3", "5"]


def test_a_build_that_fails_halfway_is_still_ours(plex, monkeypatch):
    b = PlexBackend(plex.url, "t")
    plex.fail, plex.fail_after_saving = [None, 400], True  # made, then something goes wrong before the label
    cid, r = _build(plex, b, {"name": "New", "library": "1", "sources": [{"type": "plex"}],
                              "sort_title": "!001 New"}, [1, 2], monkeypatch)
    assert r["status"] == "error" and not plex.cols[9000]["labels"]
    assert rules.run_collection(cid, b)["status"] == "ok"


def test_smart_collections_are_never_taken_over(plex, monkeypatch):
    plex.cols[9100] = {"title": "Smart", "sort": "Smart", "keys": ["5"], "labels": [], "mode": 0, "smart": 1}
    b = PlexBackend(plex.url, "t")
    assert b.foreign("1", ["smart", "other"]) == [{"name": "smart", "count": 1, "smart": True}]
    _, r = _build(plex, b, {"name": "Smart", "library": "1", "take_over": True, "sources": [{"type": "plex"}]}, [1], monkeypatch)
    assert r["status"] == "held" and "smart collection" in r["message"] and plex.writes == []
