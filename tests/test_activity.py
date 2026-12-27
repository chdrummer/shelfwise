import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from app import batch, db, main, rules, schedule


def _add(name, **kw):
    return db.add_collection(rules.normalize({"name": name, "library": "1", "limit": 3, "sources": [
        {"type": "plex", "filters": {}}], **kw}))["id"]


def _wait(check):
    for _ in range(300):
        if check():
            return
        time.sleep(0.01)
    raise AssertionError("took too long")


def _gate(monkeypatch):
    b, gate, real = main.backend(), threading.Event(), main.backend().apply

    def apply(*a, **kw):
        assert gate.wait(10)
        return real(*a, **kw)
    monkeypatch.setattr(b, "apply", apply)
    return b, gate


def test_quiet_when_nothing_builds(client):
    assert client.get("/api/activity").json() == {"building": False, "done": 0, "total": 0, "names": [], "down": False}


def test_counts_a_scheduled_round(client, monkeypatch):
    b, gate = _gate(monkeypatch)
    ids = [_add(f"C{n}") for n in range(5)]
    t = threading.Thread(target=rules.run_many, args=(ids, b))
    t.start()
    _wait(lambda: len(client.get("/api/activity").json()["names"]) == 3)
    a = client.get("/api/activity").json()
    assert (a["building"], a["done"], a["total"]) == (True, 0, 5)
    gate.set()
    t.join()
    assert client.get("/api/activity").json()["total"] == 0
    # the next round counts from the start again
    rules.run_many(ids[:1], b)
    assert rules._round == {"done": 1, "total": 1}


def test_one_build_and_a_batch(client, monkeypatch):
    b, gate = _gate(monkeypatch)
    cid = _add("Solo")
    t = threading.Thread(target=rules.run_one, args=(cid, b))
    t.start()
    _wait(lambda: client.get("/api/activity").json()["names"] == ["Solo"])
    assert client.get("/api/activity").json()["total"] == 1
    gate.set()
    t.join()
    gate.clear()
    batch.start([_add(f"B{n}") for n in range(4)], b)
    _wait(lambda: client.get("/api/activity").json()["names"])
    assert client.get("/api/activity").json()["total"] == 4
    gate.set()
    _wait(lambda: not client.get("/api/activity").json()["building"])


def test_a_failed_build_leaves_the_line(client):
    try:
        rules.run_one(424242, main.backend())
    except rules.RuleError:
        pass
    assert not client.get("/api/activity").json()["building"]


def test_plex_down_and_back(client, monkeypatch):
    b = main.backend()
    monkeypatch.setattr(b, "reachable", lambda: False)
    assert client.get("/api/server").json()["up"] is False
    assert client.get("/api/activity").json()["down"] is True
    monkeypatch.setattr(b, "reachable", lambda: True)
    assert client.get("/api/activity").json()["down"] is True  # checked moments ago
    monkeypatch.setattr(main, "_plex_checked", 0)
    assert client.get("/api/activity").json()["down"] is False


def test_server_panel(client):
    client.get("/api/libraries/1/options")
    a, bad = _add("Fine"), _add("Broken", schedule="weekly")
    _add("Draft", draft=True)
    r = client.get("/api/server").json()
    assert r["last_build"] is None and r["next_build"] and r["can_build"]
    db.record_run(a, "ok", "x"), db.record_run(bad, "error", "x")
    r = client.get("/api/server").json()
    assert r["problems"] == 1 and r["last_build"] and r["sizes"]["1"] > 0
    for cid in (a, bad):
        db.update_collection(cid, {**db.get_collection(cid)["rule"], "schedule": "manual"})
    assert client.get("/api/server").json()["next_build"] is None


def test_next_time_every_six_hours(client, monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    schedule.save({"build_time": "00:00"})
    at = lambda d, h, m=0: datetime(2026, 12, d, h, m, tzinfo=ZoneInfo("America/New_York")).timestamp()
    assert schedule.next_slot("6h", at(27, 1)) == at(27, 6)
    assert schedule.next_slot("6h", at(27, 18)) == at(28, 0)
    assert schedule.next_slot("daily", at(27, 1)) == at(28, 0)
