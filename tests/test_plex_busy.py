"""Builds against a pretend Plex that gets overwhelmed, like a real one did with 15 big collections."""
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
import requests
from plexapi.exceptions import BadRequest, NotFound

from app import db, plex_backend, rules
from app.media import Item
from app.plex_backend import ADD_AT_ONCE, PlexBackend, PlexBusy, error_text
from fake_plex import FakePlex

RULE = {"sort": "source", "mode": "sync"}


@pytest.fixture
def plex(monkeypatch):
    monkeypatch.setattr(plex_backend, "BUSY_WAITS", (0.01, 0.01, 0.01))
    f = FakePlex()
    yield f
    f.close()


def items(keys):
    return [Item(key=str(k), title=f"Movie {k}") for k in keys]


def test_big_builds_at_the_same_time_all_finish(plex):
    plex.patience, plex.per_title, plex.per_move = 0.4, 0.0005, 0.001
    b = PlexBackend(plex.url, "t")
    want = {f"Popular {n}": random.Random(n).sample(range(1, 601), 160) for n in range(6)}
    with ThreadPoolExecutor(3) as pool:
        out = list(pool.map(lambda t: b.apply("1", t, items(want[t]), RULE), want))
    assert [r["message"] for r in out] == ["Created: 160 items (+160 / -0)"] * 6
    assert all(plex.keys(t) == [str(k) for k in ks] for t, ks in want.items())  # all there, in order
    assert plex.most_at_once == 1
    assert max(n for _, _, n in plex.writes) == ADD_AT_ONCE


def test_error_after_plex_made_it_anyway(plex):
    b = PlexBackend(plex.url, "t")
    plex.fail, plex.fail_after_saving = [500], True
    r = b.apply("1", "Half made", items(range(80, 0, -1)), RULE)
    assert r["message"] == "Created: 80 items (+80 / -0)"
    assert plex.keys("Half made") == [str(k) for k in range(80, 0, -1)]  # keys() also checks there's only one
    assert sum(m == "POST" for m, _, _ in plex.writes) == 1


def test_collection_left_half_full_is_filled(plex):
    b = PlexBackend(plex.url, "t")
    plex.cols[9000] = {"title": "Drama", "sort": "Drama", "keys": ["1", "2"], "labels": [], "mode": 0}
    plex.fail = [500, 503]
    assert b.apply("1", "Drama", items(range(1, 121)), RULE)["message"] == "Updated: 120 items (+118 / -0)"
    assert len(plex.keys("Drama")) == 120


def test_plex_stays_busy(plex, client):
    b = PlexBackend(plex.url, "t")
    plex.fail = [500] * 50
    with pytest.raises(PlexBusy):
        b.apply("1", "Never", items(range(1, 5)), RULE)
    cid = db.add_collection(rules.normalize({"name": "Never", "library": "1", "sources": [
        {"type": "plex", "filters": {}}]}))["id"]
    b.all_items = lambda lib: items(range(1, 5))
    r = rules.run_collection(cid, b)
    assert r["status"] == "error" and r["message"].startswith("Plex was too busy") and "http" not in r["message"]
    assert not plex.cols


def test_order_that_cannot_finish_is_mentioned(plex):
    b = PlexBackend(plex.url, "t")
    plex.cols[9000] = {"title": "Order", "sort": "Order", "keys": ["1", "2", "3"], "labels": [], "mode": 0}
    b._move = lambda *a: (_ for _ in ()).throw(requests.ReadTimeout("slow"))
    r = b.apply("1", "Order", items([3, 1, 2]), RULE)
    assert r["status"] == "ok" and "couldn't finish the order" in r["message"]


def test_other_errors_are_not_retried():
    b = PlexBackend.__new__(PlexBackend)
    calls = []

    def gone():
        calls.append(1)
        raise NotFound("(404) not_found; http://plex/library/collections/5?x=1 <html>")
    with pytest.raises(NotFound) as e:
        b._patiently("x", gone)
    assert len(calls) == 1
    assert error_text(e.value) == "Plex answered with an error: (404) not_found"


def test_error_text():
    assert error_text(BadRequest("(500) internal_server_error; http://plex/x")).startswith("Plex was too busy")
    assert error_text(requests.ReadTimeout("read timeout=30")).startswith("Plex was too busy")
    assert error_text(requests.ConnectionError("refused")).startswith("Couldn't reach Plex")
    assert error_text(ValueError("x")) == "ValueError: x"


def test_turns_are_first_come_first_served():
    t, order = plex_backend._Turns(), []

    def one(n):
        with t:
            order.append(n)
    with t:
        threads = []
        for n in range(8):
            threads.append(threading.Thread(target=one, args=(n,)))
            threads[-1].start()
            while t._next < n + 2:
                time.sleep(0.001)
    [x.join() for x in threads]
    assert order == list(range(8))


def test_log_says_how_long_a_new_collection_took(plex, caplog):
    b = PlexBackend(plex.url, "t")
    with caplog.at_level("INFO", "shelfwise.plex"):
        b.apply("1", "Drama", items(range(80, 0, -1)), RULE)
        b.apply("1", "Drama", items(range(80, 0, -1)), RULE)
    assert caplog.text.count("Created 'Drama': added 80 titles in") == 1
