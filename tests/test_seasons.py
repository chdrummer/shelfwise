import datetime as dt

import pytest

from app import rules, seasons
from app.kometa_import import convert_collection

D = dt.date


def test_in_season_and_wrap():
    halloween = {"enabled": True, "start": "10-01", "end": "10-31"}
    assert seasons.in_season(halloween, D(2026, 10, 15))
    assert not seasons.in_season(halloween, D(2026, 11, 1))
    ny = {"enabled": True, "start": "12-26", "end": "01-05"}
    assert seasons.in_season(ny, D(2026, 12, 30)) and seasons.in_season(ny, D(2027, 1, 3))
    assert not seasons.in_season(ny, D(2027, 1, 6))
    assert seasons.in_season({"enabled": False}, D(2026, 5, 5))
    assert seasons.next_start(halloween, D(2026, 11, 2)) == D(2027, 10, 1)
    assert seasons.describe(halloween) == "Oct 1 – Oct 31"


def test_normalize_requires_dates():
    with pytest.raises(rules.RuleError):
        seasons.normalize({"enabled": True, "start": "13-01", "end": "10-31"})
    assert seasons.normalize({"enabled": True, "start": "1-5", "end": "2-1"})["start"] == "01-05"


def test_kometa_schedule_range():
    c = convert_collection("Halloween", {"tmdb_popular": 10, "schedule": "range(10/01-10/31)",
                                         "delete_not_scheduled": True}, {})
    s = c["rule"]["season"]
    assert (s["start"], s["end"], s["outside"]) == ("10-01", "10-31", "delete") and c["status"] == "ready"


def _season_rule(start, end, outside="hide"):
    return {"name": "Spooky", "library": "1", "sources": [{"type": "plex", "filters": {"genres": ["Horror"]}}],
            "season": {"enabled": True, "start": start, "end": end, "outside": outside, "pin": True}}


def test_build_in_and_out_of_season(client, monkeypatch):
    from app import main
    today = dt.date.today()
    on = (today - dt.timedelta(days=1)).strftime("%m-%d"), (today + dt.timedelta(days=1)).strftime("%m-%d")
    row = client.post("/api/collections", json={"rule": _season_rule(*on), "build": True}).json()
    assert row["result"]["status"] == "ok"
    b = main.backend()
    vis = {c["title"]: c["visibility"] for c in b.plex_collections("1")}
    assert vis["Spooky"]["home"] is True  # pinned while in season

    off = (today + dt.timedelta(days=10)).strftime("%m-%d"), (today + dt.timedelta(days=20)).strftime("%m-%d")
    client.put(f"/api/collections/{row['id']}", json={"rule": _season_rule(*off)})
    r = client.post(f"/api/collections/{row['id']}/run").json()
    assert r["status"] == "offseason" and "hidden from Home" in r["message"]
    vis = {c["title"]: c["visibility"] for c in b.plex_collections("1")}
    assert vis["Spooky"]["home"] is False

    client.put(f"/api/collections/{row['id']}", json={"rule": _season_rule(*off, outside="delete")})
    r = client.post(f"/api/collections/{row['id']}/run").json()
    assert "removed from Plex" in r["message"]
    assert "Spooky" not in [c["title"] for c in b.plex_collections("1")]
    # nothing due while it stays out of season; due again the day it starts
    assert row["id"] not in rules.due_collections()
    client.put(f"/api/collections/{row['id']}", json={"rule": _season_rule(*on)})
    assert row["id"] in rules.due_collections()


def test_seasonal_pack(client):
    packs = {p["id"]: p for p in client.get("/api/starter-packs/1").json()}
    halloween = next(r for r in packs["seasonal"]["rules"] if r["name"].startswith("Halloween"))
    assert halloween["season"]["start"] == "10-01" and halloween["sources"][0]["id"] == "halloween"
