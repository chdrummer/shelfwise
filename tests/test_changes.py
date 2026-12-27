"""What builds added and removed, to look at afterwards."""
import time

import pytest

from app import changes, db, main, plex_backend, rules
from app.media import Item
from app.plex_backend import PlexBackend
from fake_plex import FakePlex


def _add(name, decade=1980, **kw):
    return db.add_collection(rules.normalize({"name": name, "library": "1", "sort": "title", **kw,
                                              "sources": [{"type": "plex", "filters": {"decade": decade}}]}))["id"]


def _switch(cid, decade):
    rule = db.get_collection(cid)["rule"]
    db.update_collection(cid, {**rule, "sources": [{"type": "plex", "filters": {"decade": decade}}]})


def _next_round():
    rules._round["end"] = 0


def _card(client, cid):
    return next(c for c in client.get("/api/collections").json() if c["id"] == cid)["change"]


def _of(client, cid):
    return client.get(f"/api/collections/{cid}/changes").json()["changes"]


def test_keeps_the_titles_and_shows_them_until_the_next_build(client):
    cid, b = _add("A"), main.backend()
    n80 = len([i for i in b.all_items("1") if i.year // 10 == 198])
    r = client.post(f"/api/collections/{cid}/run").json()
    assert r["change"] == {"new": True, "added": 0, "removed": 0} and "added_keys" not in r
    assert _of(client, cid)[0]["new"] and _of(client, cid)[0]["total"] == n80 and _of(client, cid)[0]["added_items"] == []
    _switch(cid, 1990)
    r = client.post(f"/api/collections/{cid}/run").json()
    top = _of(client, cid)[0]
    assert r["change"] == _card(client, cid) == {"new": False, "added": top["added"], "removed": n80}
    assert all(1990 <= i["year"] < 2000 and i["title"] for i in top["added_items"]) and len(top["added_items"]) == top["added"]
    assert all(1980 <= i["year"] < 1990 and i["title"] for i in top["removed_items"]) and len(top["removed_items"]) == n80
    # nothing changed: the card is quiet again, the history stays
    assert "change" not in client.post(f"/api/collections/{cid}/run").json()
    assert _card(client, cid) is None and len(_of(client, cid)) == 2


def test_builds_that_run_together_are_one_round(client):
    ids = [_add(n) for n in ("B", "A", "C")]
    b = main.backend()
    _next_round()
    rules.run_many(ids, b)
    _next_round()
    _switch(ids[0], 1990)
    _switch(ids[1], 1970)
    rules.run_many(ids, b)
    last, first = client.get("/api/changes").json()["rounds"]
    assert (last["built"], last["same"], [c["name"] for c in last["collections"]]) == (3, 1, ["A", "B"])
    assert last["collections"][0]["some_added"] and len(last["collections"][0]["some_removed"]) == 2
    assert (first["built"], first["same"], all(c["new"] for c in first["collections"])) == (3, 0, True)
    assert client.get("/api/server").json()["changed"] == 2
    # a round without changes is shown while it's the newest
    _next_round()
    rules.run_many(ids, b)
    got = client.get("/api/changes").json()["rounds"]
    assert [len(r["collections"]) for r in got] == [0, 2, 3] and client.get("/api/server").json()["changed"] == 0
    client.delete(f"/api/collections/{ids[1]}")
    assert [len(r["collections"]) for r in client.get("/api/changes").json()["rounds"]] == [0, 1, 2]


def test_batch_counts_changed_but_not_new(client):
    ids = [_add("Old"), _add("Same")]
    rules.run_many(ids, main.backend())
    _switch(ids[0], 1990)
    client.post("/api/collections/selected", json={"ids": ids + [_add("New")], "action": "build"})
    for _ in range(300):
        j = client.get("/api/job").json()
        if not j["running"]:
            break
        time.sleep(0.02)
    assert (j["ok"], j["changed"]) == (3, 1)


def test_history_stays_short(client, monkeypatch):
    monkeypatch.setattr(changes, "KEEP", 3)
    monkeypatch.setattr(changes, "ROUNDS", 2)
    monkeypatch.setattr(changes, "TITLES", 5)
    cid, b = _add("A"), main.backend()
    for i in range(6):
        _next_round()
        _switch(cid, (1980, 1990)[i % 2])
        rules.run_collection(cid, b) if i == 0 else rules.run_one(cid, b)
    got = _of(client, cid)
    assert len(got) == 3 and len(got[0]["added_items"]) == 5 < got[0]["added"] and len(db.rounds()) == 2


def test_a_problem_saving_changes_never_fails_the_build(client, monkeypatch):
    monkeypatch.setattr(db, "add_change", lambda *a: 1 / 0)
    assert client.post(f"/api/collections/{_add('A')}/run").json()["status"] == "ok"


def test_titles_gone_from_plex_and_plex_away(client, monkeypatch):
    cid, b = _add("A"), main.backend()
    rules.run_one(cid, b)
    b._collections[("1", "A")].append("gone")
    rules.run_one(cid, b)
    assert _of(client, cid)[0]["removed_items"] == [{"title": "", "year": None, "thumb": None}]
    monkeypatch.setattr(b, "all_items", lambda *a, **k: 1 / 0)
    assert _of(client, cid)[0]["removed"] == 1


def test_with_a_plex_server(monkeypatch, client):
    monkeypatch.setattr(plex_backend, "BUSY_WAITS", (0.01,))
    plex = FakePlex()
    try:
        b = PlexBackend(plex.url, "t")
        items = lambda ks: [Item(key=str(k), title=f"Movie {k}", year=2000) for k in ks]
        first = b.apply("1", "A", items([1, 2, 3]), {"mode": "sync"})
        assert first["created"] and first["added_keys"] == first["removed_keys"] == []
        r = b.apply("1", "A", items([2, 3, 4, 5]), {"mode": "sync"})
        assert (r["created"], r["added_keys"], r["removed_keys"]) == (False, ["4", "5"], ["1"])
        assert b.apply("1", "A", items([9]), {"mode": "append"})["removed_keys"] == []
    finally:
        plex.close()
