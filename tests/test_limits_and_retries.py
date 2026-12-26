"""Whole Trakt lists, bigger TMDB keyword checks, and another try for failed scheduled builds."""
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from app import db, main, rules
from app.sources import external


def trakt(monkeypatch, total, header=True, cap=250, stuck=False):
    calls = []

    def get(url, headers=None, params=None, timeout=None):
        calls.append(dict(params))
        size, page = min(int(params.get("limit", 100)), cap), 1 if stuck else int(params.get("page", 1))
        ids = range((page - 1) * size, min(page * size, total))
        h = {"X-Pagination-Page-Count": str(-(-total // size))} if header else {}
        return httpx.Response(200, json=[{"movie": {"title": f"M{i}", "ids": {"tmdb": i + 1}}} for i in ids],
                              headers=h, request=httpx.Request("GET", url))
    monkeypatch.setattr(external.httpx, "get", get)
    return calls


LIST = {"url": "https://trakt.tv/users/a/lists/b"}


@pytest.mark.parametrize("header,cap", [(True, 250), (False, 250), (True, 100), (False, 100)])
def test_trakt_reads_the_whole_list(client, monkeypatch, header, cap):
    calls = trakt(monkeypatch, 730, header, cap)
    got = external.trakt(LIST, "movie", "cid")
    assert [r["tmdb"] for r in got] == [str(i + 1) for i in range(730)] and calls[0] == {"limit": 250}


def test_trakt_limits(client, monkeypatch):
    calls = trakt(monkeypatch, 5000)
    assert len(external.trakt(dict(LIST, limit=300), "movie", "cid")) == 300 and len(calls) == 2
    calls.clear()
    assert len(external.trakt({"chart": "popular", "limit": 600}, "movie", "cid")) == 600 and len(calls) == 3
    calls.clear()
    assert len(external.trakt({"chart": "popular"}, "movie", "cid")) == 50 and calls == [{"limit": 50}]


def test_trakt_repeated_page_stops(client, monkeypatch):
    calls = trakt(monkeypatch, 5000, header=False, stuck=True)
    assert len(external.trakt(LIST, "movie", "cid")) == 250 and len(calls) == 2


def test_tmdb_keyword_and_chart_sizes(client, monkeypatch):
    def handler(r):
        p = int(r.url.params.get("page", 1))
        if "search/keyword" in r.url.path:
            return httpx.Response(200, json={"results": [{"id": 1, "name": "christmas"}]})
        return httpx.Response(200, json={"results": [{"id": p * 100 + i, "title": "x"} for i in range(20)],
                                         "total_pages": 400})
    monkeypatch.setattr(external, "_tmdb_client", lambda k: httpx.Client(
        base_url="https://api.themoviedb.org/3", transport=httpx.MockTransport(handler)))
    n = lambda **s: len(external.tmdb(s, "movie", "k"))
    assert n(list="keyword", id="christmas") == 500
    assert n(list="keyword", id="christmas", limit=5000) == 2000
    assert n(list="popular") == 50 and n(list="popular", limit=1000) == 1000


def test_saved_keyword_limit_is_raised_once(client):
    def add(name, src):
        return db.add_collection(rules.normalize({"name": name, "library": "1", "sources": [src]}))["id"]
    db.set_setting("rules_upgraded", None)
    k = add("K", {"type": "tmdb", "list": "keyword", "id": "x", "limit": 50})
    picked = add("P", {"type": "tmdb", "list": "keyword", "id": "x", "limit": 200})
    chart = add("C", {"type": "tmdb", "list": "popular", "limit": 50})
    lim = lambda c: db.get_collection(c)["rule"]["sources"][0]["limit"]
    assert rules.upgrade_saved_rules() == 1 and (lim(k), lim(picked), lim(chart)) == (500, 200, 50)
    later = add("L", {"type": "tmdb", "list": "keyword", "id": "x", "limit": 50})  # chosen in the editor now
    assert rules.upgrade_saved_rules() == 0 and lim(later) == 50


# ---- retries

def ts(*a):
    return datetime(*a, tzinfo=ZoneInfo("America/New_York")).timestamp()


def make(**kw):
    return db.add_collection(rules.normalize(dict(
        {"name": "D", "library": "1", "sources": [{"type": "plex", "filters": {"decade": 1980}}]}, **kw)))["id"]


def ran(cid, at, status="error", failed=None):
    db.record_run(cid, status, "x", failed)
    c = db.connect()
    c.execute("UPDATE collections SET last_run=? WHERE id=?", (at, cid))
    c.commit()


def test_failed_build_is_tried_again(client, monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    cid = make()
    due = lambda *a: dict(rules.due_builds(ts(*a))).get(cid)
    ran(cid, ts(2026, 12, 26, 4, 0))
    assert due(2026, 12, 26, 4, 10) is None and due(2026, 12, 26, 4, 15) is True
    ran(cid, ts(2026, 12, 26, 4, 15))
    assert due(2026, 12, 26, 5, 10) is None and due(2026, 12, 26, 5, 15) is True
    ran(cid, ts(2026, 12, 26, 5, 15))
    assert due(2026, 12, 26, 8, 10) is None and due(2026, 12, 26, 8, 15) is True
    ran(cid, ts(2026, 12, 26, 8, 15))  # three retries failed: back to the normal time
    assert due(2026, 12, 26, 23, 0) is None and due(2026, 12, 27, 4, 1) is True
    ran(cid, ts(2026, 12, 27, 4, 1), "ok")
    assert db.get_collection(cid)["fails"] == 0 and due(2026, 12, 27, 12, 0) is None
    # built, but one list couldn't be read: tried again without sending more to Radarr/Sonarr
    ran(cid, ts(2026, 12, 28, 4, 0), "ok", failed=True)
    assert due(2026, 12, 28, 4, 15) is False


def test_manual_and_paused_are_not_retried(client, monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    a, b = make(schedule="manual"), make(name="P", enabled=False)
    ran(a, ts(2026, 12, 26, 4, 0)), ran(b, ts(2026, 12, 26, 4, 0))
    assert rules.due_builds(ts(2026, 12, 26, 6, 0)) == []


def test_waits_while_plex_is_away(client, monkeypatch):
    cid = make()
    b = main.backend()
    monkeypatch.setattr(b, "reachable", lambda: False)
    main.scheduled_tick()
    assert db.get_collection(cid)["last_run"] is None  # not recorded as a failure, still due
    monkeypatch.setattr(b, "reachable", lambda: True)
    main.scheduled_tick()
    assert db.get_collection(cid)["last_status"] == "ok"


def test_older_database_gets_the_new_column(client, tmp_path):
    p = tmp_path / "old.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE collections (id INTEGER PRIMARY KEY AUTOINCREMENT, rule TEXT NOT NULL, created REAL, "
              "updated REAL, last_run REAL, last_status TEXT, last_message TEXT)")
    c.execute("INSERT INTO collections(rule,last_status) VALUES('{\"name\": \"Old\"}','error')")
    c.commit(), c.close()
    db.reset_for_tests(p)
    assert db.list_collections()[0]["fails"] == 0
    db.record_run(1, "error", "x")
    assert db.get_collection(1)["fails"] == 1
