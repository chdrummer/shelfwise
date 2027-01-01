"""Studio collections: every name a studio goes by, and all its films on TMDB."""
import json

import httpx
import pytest

from app import db, rules, starter_packs, studios
from app.media import Item
from app.plex_backend import PlexBackend
from app.sources import external

from fake_plex import FakePlex


@pytest.fixture(autouse=True)
def clean(client):
    external._fetch_memo.clear()
    external._name_cache.clear()
    yield
    db.set_setting(studios.FLAG, 1)
    db.set_setting("tmdb_key", None)


def _tmdb(monkeypatch, films, seen):
    def answer(req):
        seen.append(req.url)
        if req.url.path.endswith("/search/company"):
            return httpx.Response(200, json={"results": [{"id": 77, "name": "Orion Pictures"}]})
        return httpx.Response(200, json={"results": films, "total_pages": 1})
    real = httpx.Client
    monkeypatch.setattr(external, "_tmdb_client", lambda key: real(transport=httpx.MockTransport(answer), base_url="https://t/3"))


def _plex(monkeypatch, titles):
    """A Plex whose library has these (title, studio, tmdb id)."""
    p = FakePlex()
    b = PlexBackend(p.url, "t")
    items = [Item(key=str(i), title=t, studio=s, tmdb=str(n), type="movie") for i, (t, s, n) in enumerate(titles, 1)]
    monkeypatch.setattr(b, "all_items", lambda lib: items)
    asked = []
    monkeypatch.setattr(b, "_search_json", lambda lib, sec, adv: asked.append(adv) or [
        i for i in items if i.studio in adv["and"][0]["studio"]])
    return p, b, asked


def test_finds_films_filed_under_another_studio(monkeypatch):
    p, b, asked = _plex(monkeypatch, [("Shrek", "Pacific Data Images", 808), ("Shrek 2", "DreamWorks Animation", 809),
                                      ("Chicken Run", "Aardman", 7443), ("Heat", "Warner Bros. Pictures", 949)])
    seen = []
    _tmdb(monkeypatch, [{"id": 808, "title": "Shrek"}, {"id": 7443, "title": "Chicken Run"}, {"id": 1, "title": "Not owned"}], seen)
    rule = {"name": "DreamWorks Animation", "library": "1", "sources": studios.sources("DreamWorks Animation", True)}
    r = rules.resolve(rule, b, {"tmdb_key": "k"})
    p.close()
    assert {i.title for i in r.items} == {"Shrek", "Shrek 2", "Chicken Run"} and not r.incomplete
    assert asked == [{"and": [{"studio": ["Pacific Data Images", "DreamWorks Animation"]}]}]  # only names Plex has
    assert len(seen) == 1 and seen[0].params["with_companies"] == "521|520"  # no search needed
    assert seen[0].params["sort_by"] == "vote_count.desc"


def test_no_studio_by_that_name(monkeypatch):
    p, b, asked = _plex(monkeypatch, [("Heat", "Warner Bros. Pictures", 949)])
    assert b.search("1", {"studio": ["A24", "A24 Films"]}) == [] and asked == []
    p.close()


def test_company_looked_up_by_name(monkeypatch):
    seen = []
    _tmdb(monkeypatch, [{"id": 5, "title": "X"}], seen)
    src = studios.sources("Orion Pictures", True)[1]
    external.fetch(src, "movie", {"tmdb_key": "k"})
    assert seen[-1].params["with_companies"] == "77"
    n = len(seen)
    db_now = external.time.time
    monkeypatch.setattr(external.time, "time", lambda: db_now() + 6 * 3600)  # a studio's films are kept for most of a day
    external.fetch(src, "movie", {"tmdb_key": "k"})
    assert len(seen) == n


def test_pack():
    found = [{"name": "Universal Pictures", "count": 9}, {"name": "Walt Disney Pictures", "count": 4}, {"name": "Gaumont", "count": 6},
             {"name": "Walt Disney Productions", "count": 7}, {"name": "A24", "count": 2}]
    assert studios.pack(found, 5, 12) == ["Walt Disney Pictures", "Universal Pictures", "Gaumont"]
    assert studios.sources("Gaumont", True) == [{"type": "plex", "filters": {"studio": ["Gaumont"]}}]
    assert len(studios.sources("A24", False)) == 1  # no TMDB key
    every = [n.lower() for names in studios.GROUPS.values() for n in names]
    assert len(every) == len(set(every)) and all(t in names for t, names in studios.GROUPS.items())


def test_saved_ones_are_widened_once():
    db.set_setting("tmdb_key", "k")
    plex = lambda **f: [{"type": "plex", "filters": f}]
    add = lambda name, src, **kw: db.add_collection({"name": name, "library": "1", "sources": src, "sort": "release_desc", **kw})["id"]
    fix = [add("Walt Disney Pictures", plex(studio="Walt Disney Pictures")), add("A24", plex(studio=["A24"]))]
    keep = [add("Horror by A24", plex(studio="A24")), add("Lionsgate", plex(studio="Lionsgate", decade=1990)),
            add("Gaumont", plex(studio="Gaumont")), add("Universal Pictures", plex(studio="Universal Pictures"), arr={"add_missing": True})]
    before = {i: json.dumps(db.get_collection(i)["rule"]) for i in keep}
    db.set_setting(studios.FLAG, None)
    assert studios.widen_saved() == 2 and studios.widen_saved() == 0
    for i, title in zip(fix, ("Walt Disney Pictures", "A24")):
        r = db.get_collection(i)["rule"]
        assert r["sources"] == studios.sources(title, True) and len(r["sources"]) == 2 and r["sort"] == "release_desc"
    assert before == {i: json.dumps(db.get_collection(i)["rule"]) for i in keep}
