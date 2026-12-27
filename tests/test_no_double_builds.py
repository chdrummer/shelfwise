"""The 5-minute check must not build what's already building, waiting, or just built."""
import threading
import time

from app import batch, db, main, rules


def _add(name):
    return db.add_collection(rules.normalize({"name": name, "library": "1", "limit": 3, "sources": [
        {"type": "plex", "filters": {}}]}))["id"]


def _runs(cid):
    return db.connect().execute("SELECT COUNT(*) FROM runs WHERE collection_id=?", (cid,)).fetchone()[0]


def _wait(check):
    for _ in range(200):
        if check():
            return
        time.sleep(0.02)
    raise AssertionError("took too long")


def _slow(monkeypatch):
    b, gate = main.backend(), threading.Event()
    real = b.apply

    def apply(*a, **kw):
        assert gate.wait(10)
        return real(*a, **kw)
    monkeypatch.setattr(b, "apply", apply)
    return b, gate


def test_check_skips_a_running_batch(client, monkeypatch):
    b, gate = _slow(monkeypatch)
    ids = [_add(f"New {n}") for n in range(6)]
    batch.start(ids[:5], b)
    _wait(lambda: len(batch.status()["active"]) == 3)
    batch.start(ids[5:], b)  # joins the line while it runs
    assert {i for i, _ in rules.due_builds()} == set(ids)  # they'd all count as due
    main.scheduled_tick()    # returns right away instead of waiting to build them again
    assert batch.status()["done"] == 0
    gate.set()
    _wait(lambda: not batch.status()["running"])
    main.scheduled_tick()
    assert [_runs(i) for i in ids] == [1] * 6
    assert not rules.in_progress()


def test_check_skips_one_built_by_hand(client, monkeypatch):
    b, gate = _slow(monkeypatch)
    cid = _add("By hand")
    t = threading.Thread(target=rules.run_collection, args=(cid, b))
    t.start()
    _wait(lambda: cid in rules.in_progress())
    main.scheduled_tick()
    gate.set()
    t.join()
    assert _runs(cid) == 1


def test_built_after_the_check_started(client):
    b, cid = main.backend(), _add("Meanwhile")
    since = time.time()
    rules.run_collection(cid, b)
    assert rules.run_many([cid], b, since=since) == [{"status": "skipped", "message": "Already built"}]
    assert _runs(cid) == 1
    assert rules.run_many([cid], b)[0]["status"] == "ok"  # asked for by hand: always builds


def test_line_is_cleared_after_a_failure(client):
    out = rules.run_many([999999], main.backend())
    assert out[0]["status"] == "error" and not rules.in_progress()


def test_check_still_builds_what_is_due(client):
    cid = _add("Due")
    main.scheduled_tick()
    assert _runs(cid) == 1
