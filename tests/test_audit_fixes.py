"""Failed lists keep titles, keys stay out of results and logs, import rebuilds send nothing, filter edges."""
import logging
from types import SimpleNamespace as NS

import httpx
import pytest

from app import arr, db, logs, main, rules, webhooks
from app.demo_backend import DemoBackend
from app.media import Item
from app.plex_backend import PlexBackend, plex_filters
from app.sources import external


class Live(DemoBackend):
    demo = False  # pretend library, but lists go through external.fetch


@pytest.fixture
def b(client):
    return Live()


def rows(items):
    return [{"tmdb": i.tmdb, "imdb": None, "tvdb": None, "title": i.title, "year": i.year} for i in items]


def add(name, sources, **kw):
    return db.add_collection(rules.normalize(dict({"name": name, "library": "1", "sources": sources}, **kw)))["id"]


TMDB, TRAKT = {"type": "tmdb", "list": "popular"}, {"type": "trakt", "chart": "popular"}


def lists(monkeypatch, tmdb, trakt=()):
    state = {"tmdb": tmdb, "trakt": trakt}

    def fetch(s, media, settings):
        v = state[s["type"]]
        if isinstance(v, Exception):
            raise v
        return list(v)
    monkeypatch.setattr(external, "fetch", fetch)
    return state


def test_failed_list_removes_nothing(b, monkeypatch):
    it = b.all_items("1")
    st = lists(monkeypatch, rows(it[:20]), rows(it[20:40]))
    cid = add("Two", [TMDB, TRAKT])
    rules.run_collection(cid, b)
    assert len(b.collection_keys("1", "Two")) == 40
    st["trakt"], st["tmdb"] = external.SourceError("Trakt is down"), rows(it[5:22] + it[50:53])
    pv = rules.preview(db.get_collection(cid)["rule"], b, {})
    assert pv["to_remove"] == 0 and pv["to_add"] == 3
    r = rules.run_collection(cid, b)
    keys = b.collection_keys("1", "Two")
    assert r["status"] == "ok" and len(keys) == 43 and "43 items" in r["message"] and "Trakt is down" in r["message"]
    # working again: removals happen as normal
    st["trakt"] = rows(it[20:40])
    rules._memo.clear()
    rules.run_collection(cid, b)
    assert set(b.collection_keys("1", "Two")) == {i.key for i in it[5:40] + it[50:53]}


def test_empty_list_removes_nothing(b, monkeypatch):
    it = b.all_items("1")
    st = lists(monkeypatch, rows(it[:20]))
    cid = add("One", [TMDB])
    rules.run_collection(cid, b)
    st["tmdb"] = []
    r = rules.run_collection(cid, b)
    assert r["status"] == "error" and "empty" in r["message"]
    assert len(b.collection_keys("1", "One")) == 20


def test_failed_list_with_maximum_leaves_it_alone(b, monkeypatch):
    it = b.all_items("1")
    st = lists(monkeypatch, rows(it[:20]), rows(it[20:40]))
    cid = add("Max", [TMDB, TRAKT], limit=25)
    rules.run_collection(cid, b)
    before = b.collection_keys("1", "Max")
    st["tmdb"] = external.SourceError("down")
    r = rules.run_collection(cid, b)
    assert r["status"] == "error" and b.collection_keys("1", "Max") == before


def test_library_filters_can_still_empty_out(b):
    cid = add("Unwatched", [{"type": "items", "keys": [b.all_items("1")[0].key]}])
    rules.run_collection(cid, b)
    rule = db.get_collection(cid)["rule"]
    rule["sources"][0]["keys"] = []
    db.update_collection(cid, rule)
    assert rules.run_collection(cid, b)["status"] == "ok"
    assert not b.collection_keys("1", "Unwatched")


def test_api_key_stays_out_of_results_and_logs(b, monkeypatch):
    key = "SECRETKEY1234567890abcdef"
    monkeypatch.setattr(external, "_tmdb_client", lambda k: httpx.Client(
        base_url="https://api.themoviedb.org/3", params={"api_key": key},
        transport=httpx.MockTransport(lambda r: httpx.Response(429))))
    logs.setup()
    db.set_setting("tmdb_key", key)
    logs._redact._loaded = 0
    r = rules.run_collection(add("Leak", [TMDB]), b)
    assert r["status"] == "error" and "429" in r["message"] and key not in r["message"]
    for h in logging.getLogger().handlers:
        h.flush()
    text = (logs.folder() / "shelfwise.log").read_text()
    assert "Traceback" in text and key not in text


def test_keys_saved_before_are_cleaned(client):
    cid = add("Old", [TMDB])
    db.record_run(cid, "error", "Client error for url 'https://x/?api_key=OLDKEY123456&page=1'")
    assert db.clean_messages(logs.clean) == 2
    assert "OLDKEY" not in db.recent_runs()[0]["message"] + db.get_collection(cid)["last_message"]
    assert db.clean_messages(logs.clean) == 0


def test_import_rebuilds_send_nothing(b, monkeypatch):
    it, sent = b.all_items("1"), []
    lists(monkeypatch, rows(it[:3]) + [{"tmdb": "987654", "title": "Missing", "year": 2020}])
    monkeypatch.setattr(arr, "add_missing", lambda t, miss, o: sent.extend(miss) or {
        "service": "radarr", "added": ["x"], "existing": [], "not_found": [], "failed": [], "skipped": 0})
    cid = add("Hot", [TMDB], arr={"add_missing": True, "max": 10})
    webhooks.receive({"eventType": "Download", "movie": {"tmdbId": int(it[0].tmdb), "title": "t"}})
    assert webhooks.process_due(b, webhooks.time.time() + 100) == 1
    assert db.get_collection(cid)["last_status"] == "ok" and not sent
    rules.run_collection(cid, b)  # any other build still sends
    assert len(sent) == 1


def test_year_and_rating_include_the_edges(monkeypatch):
    assert plex_filters({"year_min": 1980, "year_max": 1989})["and"] == [{"year>>": 1979}, {"year<<": 1990}]
    p = PlexBackend.__new__(PlexBackend)
    data = [Item(key=str(n), title="t", year=y, rating=r) for n, (y, r) in enumerate(
        [(1979, 9), (1980, 7.5), (1989, 7.4), (1989, 7.5), (1990, 9)])]
    p._search = lambda lib, f: data  # whatever Plex sends back, the result is exact
    got = p.search("1", {"year_min": 1980, "year_max": 1989, "min_rating": 7.5})
    assert [i.key for i in got] == ["1", "3"]


def test_kometa_rating_above():
    from app.kometa_import import convert_collection
    f = lambda k: convert_collection("x", {"plex_search": {"all": {k: 7}}}, {})["rule"]["sources"][0]["filters"]
    assert f("audience_rating.gte") == {"min_rating": 7.0} and f("audience_rating.gt") == {"min_rating": 7.1}
