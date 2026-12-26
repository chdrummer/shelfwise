from datetime import datetime
from zoneinfo import ZoneInfo

from app import db, rules, schedule

NY = ZoneInfo("America/New_York")


def ts(*a):
    return datetime(*a, tzinfo=NY).timestamp()


def test_slots(client, monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    schedule.save({"build_time": "4:00", "build_day": 6})
    assert schedule.settings() == {"build_time": "04:00", "build_day": 6}
    # Fri 25 Dec 2026, 10:52 PM: last daily slot was 4 AM today; next is tomorrow 4 AM
    now = ts(2026, 12, 25, 22, 52)
    assert schedule.last_slot("daily", now) == ts(2026, 12, 25, 4, 0)
    assert schedule.next_slot("daily", now) == ts(2026, 12, 26, 4, 0)
    # 3 AM: before today's time, so yesterday's slot
    assert schedule.last_slot("daily", ts(2026, 12, 25, 3, 0)) == ts(2026, 12, 24, 4, 0)
    # weekly on Sunday: last was Sun 20 Dec, next Sun 27 Dec
    assert schedule.last_slot("weekly", now) == ts(2026, 12, 20, 4, 0)
    assert schedule.next_slot("weekly", now) == ts(2026, 12, 27, 4, 0)
    # every 6 hours lines up with 4 AM: 4, 10, 16, 22
    assert schedule.last_slot("6h", now) == ts(2026, 12, 25, 22, 0)
    assert schedule.last_slot("6h", ts(2026, 12, 25, 2, 0)) == ts(2026, 12, 24, 22, 0)
    assert schedule.last_slot("manual", now) is None
    # bad values fall back
    schedule.save({"build_time": "25:99", "build_day": 9})
    assert schedule.settings() == {"build_time": "04:00", "build_day": 6}


def test_due_at_set_time(client, monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    client.post("/api/settings", json={"schedule": {"build_time": "04:00"}})
    rule = {"name": "Daily", "library": "1", "sources": [{"type": "plex", "filters": {"decade": 1980}}]}
    cid = client.post("/api/collections", json={"rule": rule, "build": True}).json()["id"]
    # built at 2:30 PM: not due again that evening, due after 4 AM next day
    c = db.connect()
    c.execute("UPDATE collections SET last_run=? WHERE id=?", (ts(2026, 12, 25, 14, 30), cid))
    c.commit()
    assert cid not in rules.due_collections(ts(2026, 12, 25, 23, 0))
    assert cid not in rules.due_collections(ts(2026, 12, 26, 3, 59))
    assert cid in rules.due_collections(ts(2026, 12, 26, 4, 1))
    # server off for two days: one catch-up build
    assert cid in rules.due_collections(ts(2026, 12, 28, 13, 0))
    st = client.get("/api/settings").json()["schedule"]
    assert st["build_time"] == "04:00" and st["time_zone"] == "America/New_York" and st["days"][6] == "Sunday"
