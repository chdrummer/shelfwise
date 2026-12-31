"""The Home screen page: rows, their order, who sees them, and collections that come back to their place."""
import datetime as dt

import pytest

from app import db, home_screen, main, rules, seasons
from app.media import Item
from app.plex_backend import PlexBackend
from fake_plex import FakePlex


def _add(client, name, **kw):
    return client.post("/api/collections", json={"build": True, "rule": {
        "name": name, "library": "1", "sources": [{"type": "plex", "filters": {"genres": ["Comedy"]}}], **kw}}).json()["id"]


def _rows(client, lib=0):
    return client.get("/api/home").json()["libraries"][lib]["rows"]


def _names(client):
    return [r["title"] for r in _rows(client)]


def _id(client, name):
    ch = client.get("/api/home/choices?library=1").json()
    return next(r["id"] for r in _rows(client) + ch["collections"] + ch["plex"] if r["title"] == name)


def _save(client, names, removed=(), **who):
    """Save this order. who: name -> "me" or "friends"; the others are for everyone."""
    rows = [{"id": _id(client, n), "home": who.get(n) != "friends", "shared": who.get(n) != "me"} for n in names]
    return client.post("/api/home", json={"libraries": [{"key": "1", "rows": rows, "removed": [_id(client, n) for n in removed]}]}).json()


ADDED, UNWATCHED = "Recently Added Movies", "Top Unwatched Movies"


def test_page_and_what_can_be_added(client):
    cid = _add(client, "Funny")
    page = client.get("/api/home").json()
    assert [l["title"] for l in page["libraries"]] == ["Movies", "TV Shows"] and page["plex_pass"] is True
    assert _names(client) == [ADDED, UNWATCHED]
    ch = client.get("/api/home/choices?library=1").json()
    assert [(c["title"], c["cid"]) for c in ch["collections"]] == [("Funny", cid)] and ch["collections"][0]["count"]
    assert {r["title"] for r in ch["plex"]} == {"Recently Released Movies", "Recently Viewed Movies"}
    client.post("/api/libraries/visibility", json={"hidden": ["2"]})  # libraries left out of Shelfwise stay out
    assert len(client.get("/api/home").json()["libraries"]) == 1
    assert client.get("/api/home/choices?library=2").status_code == 404


def test_add_order_hide_and_remove(client):
    a, b = _add(client, "A"), _add(client, "B")
    r = _save(client, ["B", ADDED, "A"], removed=[UNWATCHED], A="me")
    assert r["failed"] == [] and r["changed"] == 3
    assert [(x["title"], x["home"], x["shared"]) for x in _rows(client)] == [("B", True, True), (ADDED, True, True), ("A", True, False)]
    # the next build agrees with the page
    assert db.get_collection(a)["rule"]["visibility"] == {"library": False, "home": True, "shared": False}
    client.post(f"/api/collections/{a}/run")
    client.post(f"/api/collections/{b}/run")
    assert _names(client) == ["B", ADDED, "A"] and _rows(client)[2]["shared"] is False
    assert _save(client, ["B", ADDED, "A"], A="me") == {"changed": 0, "moved": 0, "failed": [], "why": None}
    _save(client, [ADDED], removed=["A", "B"])
    client.post(f"/api/collections/{a}/run")
    assert _names(client) == [ADDED] and len(client.get("/api/collections").json()) == 2


def test_collections_the_page_did_not_touch_keep_plexs_setting(client):
    a = _add(client, "A")
    main.backend().set_visibility("1", "A", {"library": True, "home": True, "shared": True})  # done in Plex
    _save(client, ["A", ADDED, UNWATCHED])
    assert db.get_collection(a)["rule"]["visibility"] == {}


def test_rows_that_are_not_on_home_stay_where_they_are():
    assert home_screen.in_slots(list("aXbYc"), ["c", "a", "b"]) == list("cXaYb")
    assert home_screen.in_slots(list("ab"), []) == list("ab")


def test_recreated_collection_gets_its_place_back(client):
    for n in "AB":
        _add(client, n)
    _save(client, ["A", ADDED, "B", UNWATCHED])
    main.backend().delete_collection("1", "A")
    assert _names(client) == [ADDED, "B", UNWATCHED]
    cid = next(c["id"] for c in client.get("/api/collections").json() if c["rule"]["name"] == "A")
    client.post(f"/api/collections/{cid}/run")
    assert _names(client) == ["A", ADDED, "B", UNWATCHED]
    # also after a rename, and in the middle
    r = db.get_collection(cid)["rule"]
    client.put(f"/api/collections/{cid}", json={"rule": {**r, "name": "New"}, "remove_old": True, "build": True})
    assert _names(client) == ["New", ADDED, "B", UNWATCHED]


def test_seasonal_collection_comes_back_to_its_place(client, monkeypatch):
    today = [dt.date(2026, 12, 10)]
    real = seasons.in_season
    monkeypatch.setattr(seasons, "in_season", lambda s, t=None: real(s, today[0]))
    for how in ("hide", "delete"):
        cid = _add(client, how, season={"enabled": True, "start": "12-01", "end": "12-31", "outside": how})
        assert _names(client)[-1] == how  # new ones go last
        rest = [n for n in _names(client) if n != how]
        _save(client, [rest[0], how] + rest[1:], **{how: "me"})
        today[0] = dt.date(2027, 1, 2)
        client.post(f"/api/collections/{cid}/run")
        assert how not in _names(client)
        _save(client, rest[::-1])  # rearranged while it's away: still after the same neighbor
        today[0] = dt.date(2027, 12, 2)
        client.post(f"/api/collections/{cid}/run")
        now = _names(client)
        assert now[now.index(rest[0]) + 1] == how
        row = _rows(client)[now.index(how)]
        assert (row["home"], row["shared"]) == (True, False) and row["season"] == "Dec 1 – Dec 31"
        _save(client, [n for n in now if n != how], removed=[how])  # taken off by hand: it stays off
        client.post(f"/api/collections/{cid}/run")
        assert how not in _names(client)
        today[0] = dt.date(2026, 12, 10)


def test_problems_are_reported_and_the_rest_is_saved(client, monkeypatch):
    for n in "AB":
        _add(client, n)
    b = main.backend()
    real = b.set_home_row
    monkeypatch.setattr(b, "set_home_row", lambda lib, i, t, v: 1 / 0 if t == "A" else real(lib, i, t, v))
    r = _save(client, ["A", "B", ADDED, UNWATCHED])
    assert r["failed"] == ["A"] and r["why"] and _names(client) == ["B", ADDED, UNWATCHED]
    gone = client.post("/api/home", json={"libraries": [{"key": "1", "rows": [{"id": "custom.collection.1.77", "home": True, "shared": True}]}]}).json()
    assert gone["failed"] == ["one that's no longer in Plex"]


def test_preview_posters(client):
    _add(client, "Funny")
    get = lambda i, lib="1": client.get("/api/home/items", params={"library": lib, "id": i}).json()["thumbs"]
    assert get(_id(client, "Funny")) and len(get("continue", "")) == 12 and get("movie.recentlyadded")
    newest = max(main.backend().all_items("1"), key=lambda i: i.added_at)
    assert get("movie.recentlyadded")[0] == newest.thumb and get("movie.genre") == []


def test_backup_keeps_the_places(client):
    _add(client, "A")
    _save(client, ["A", ADDED, UNWATCHED])
    data = client.get("/api/backup").json()
    db.set_setting(home_screen.KEY, None)
    out = client.post("/api/restore", json={"data": data}).json()
    assert "places on the Home screen" in out["settings"] and home_screen._saved("1")[0] == "c:a"


# ---- with a Plex server
@pytest.fixture()
def plex(client):
    p = FakePlex()
    p.hubs = {"movie.inprogress": [1, 1, 1], "movie.recentlyadded": [1, 1, 1], "movie.genre": [1, 0, 0], "movie.topunwatched": [1, 0, 0]}
    yield p
    p.close()


def test_changes_in_plex(plex):
    b = PlexBackend(plex.url, "t")
    items = [Item(key=str(k), title=f"Movie {k}") for k in (1, 2)]
    for n in ("One", "Two"):
        b.apply("1", n, items, {"mode": "sync"})
    keys = {c["title"]: b.home_id("1", c["key"]) for c in b.plex_collections("1")}
    lib = b.libraries()[0]
    assert [r["id"] for r in home_screen.page(b, [lib])["libraries"][0]["rows"]] == ["movie.recentlyadded"]  # not Continue Watching
    row = lambda i, home=True, shared=True: {"id": i, "home": home, "shared": shared}
    r = home_screen.save(b, "1", [row(keys["Two"]), row("movie.topunwatched", shared=False), row(keys["One"]), row("movie.recentlyadded")], [])
    assert r["failed"] == [] and r["changed"] == 3
    # Continue Watching and the row that isn't on Home didn't move; the library's own setting is kept
    assert list(plex.hubs) == ["movie.inprogress", keys["Two"], "movie.genre", "movie.topunwatched", keys["One"], "movie.recentlyadded"]
    assert plex.hubs["movie.topunwatched"] == [1, 1, 0] and plex.hubs[keys["One"]] == [0, 1, 1]
    writes = len(plex.writes)
    home_screen.save(b, "1", [row(keys["Two"]), row("movie.topunwatched", shared=False), row(keys["One"]), row("movie.recentlyadded")], [])
    assert len(plex.writes) == writes  # nothing to do, nothing sent
    home_screen.save(b, "1", [row("movie.recentlyadded")], [keys["Two"], keys["One"], "movie.topunwatched"])
    assert [r["title"] for r in home_screen.page(b, [lib])["libraries"][0]["rows"]] == ["movie.recentlyadded"]


def test_rows_stay_below_continue_watching(plex):
    """Plex leaves Continue Watching out of its list, so a row above it can't be seen."""
    b = PlexBackend(plex.url, "t")
    items = [Item(key="1", title="Movie 1")]
    for n in ("One", "Two", "Three"):
        b.apply("1", n, items, {"mode": "sync"})
    one, two, three = ({c["title"]: b.home_id("1", c["key"]) for c in b.plex_collections("1")}[n] for n in ("One", "Two", "Three"))
    plex.unlisted = {"movie.inprogress"}
    row = lambda i: {"id": i, "home": True, "shared": True}
    save = lambda *ids: home_screen.save(b, "1", [row(i) for i in ids], [])
    save(three, one, two, "movie.recentlyadded")
    on = lambda: [h for h, v in plex.hubs.items() if v[1]]
    assert on() == ["movie.inprogress", three, one, two, "movie.recentlyadded"]
    # rows that an earlier version put above it come down again, even if their own order was right
    for order in ([three, one, "movie.inprogress"], [two, three, one, "movie.inprogress"]):
        plex.hubs = {h: plex.hubs[h] for h in order + [h for h in plex.hubs if h not in order]}
        assert save(three, one, two, "movie.recentlyadded")["failed"] == []
        assert on() == ["movie.inprogress", three, one, two, "movie.recentlyadded"]
    # a collection that comes back to the first place
    b.move_home_row("1", three, two)
    assert home_screen.back_in_place(b, "1", "Three") is True
    assert on() == ["movie.inprogress", three, one, two, "movie.recentlyadded"]
    # a Plex that has no such row: on top is all there is
    plex.hubs.pop("movie.inprogress")
    assert save(one, two, three, "movie.recentlyadded")["failed"] == []
    assert on() == [one, two, three, "movie.recentlyadded"]


def test_continue_watching_in_the_list_but_not_on_top(plex):
    b = PlexBackend(plex.url, "t")
    plex.hubs = {k: plex.hubs[k] for k in ("movie.recentlyadded", "movie.genre", "movie.inprogress", "movie.topunwatched")}
    row = lambda i: {"id": i, "home": True, "shared": True}
    home_screen.save(b, "1", [row("movie.topunwatched"), row("movie.recentlyadded")], [])
    now = list(plex.hubs)
    assert now[0] == "movie.inprogress" and now.index("movie.topunwatched") < now.index("movie.recentlyadded")


def test_builds_only_touch_home_when_something_changed(plex):
    b = PlexBackend(plex.url, "t")
    items = [Item(key="1", title="Movie 1")]
    rule = {"mode": "sync", "visibility": {"library": False, "home": True, "shared": True}}
    assert b.apply("1", "One", items, rule)["home_new"] is True
    hub = lambda: sum("/hubs/" in p for _, p, _ in plex.writes)
    n = hub()
    assert n == 1
    off = b.apply("1", "Two", items, {"mode": "sync", "visibility": {"library": False, "home": False, "shared": False}})
    assert off["home_new"] is False and hub() == n


def test_only_the_owner_can(client, monkeypatch):
    from plexapi.exceptions import Unauthorized

    def no(*a):
        raise Unauthorized("(401)")
    monkeypatch.setattr(main.backend(), "home_rows", no)
    r = client.get("/api/home")
    assert r.status_code == 403 and "owner" in r.json()["detail"]
