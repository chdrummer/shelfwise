import time

from app.media import Item, matches, sort_items
from app.plex_backend import plex_filters


def item(**kw):
    base = dict(key="1", title="The Thing", year=1982, genres=["Horror", "Science Fiction"], studio="Universal",
                content_rating="R", rating=8.1, added_at=time.time() - 5 * 86400, watched=False)
    base.update(kw)
    return Item(**base)


def test_matches():
    i = item()
    assert matches(i, {"genres": ["horror"]})
    assert matches(i, {"genres": ["Horror", "Comedy"]})
    assert not matches(i, {"genres": ["Horror", "Comedy"], "genre_mode": "all"})
    assert matches(i, {"decade": 1980}) and not matches(i, {"decade": 1990})
    assert matches(i, {"year_min": 1980, "year_max": 1985})
    assert matches(i, {"unwatched": True}) and not matches(i, {"watched": True})
    assert matches(i, {"added_within_days": 7}) and not matches(i, {"added_within_days": 3})
    assert matches(i, {"min_rating": 8}) and not matches(i, {"min_rating": 9})
    assert matches(i, {"studio": "universal"}) and matches(i, {"content_rating": ["R"]})
    assert matches(i, {"genres": [], "studio": ""})  # empty filters mean "no filter"


def test_sort():
    a, b = item(key="a", title="B", year=2000), item(key="b", title="A", year=1990)
    assert [x.key for x in sort_items([a, b], "title")] == ["b", "a"]
    assert [x.key for x in sort_items([a, b], "release_desc")] == ["a", "b"]
    r1 = sort_items([item(key=str(n)) for n in range(20)], "random", seed="x")
    r2 = sort_items([item(key=str(n)) for n in range(20)], "random", seed="x")
    assert [x.key for x in r1] == [x.key for x in r2]


def test_plex_filter_translation():
    f = plex_filters({"genres": ["Action"], "decade": 1980, "unwatched": True, "added_within_days": 30,
                      "min_rating": 7, "content_rating": ["PG", "PG-13"]})
    assert f == {"and": [{"genre": ["Action"]}, {"decade": 1980}, {"contentRating": ["PG", "PG-13"]},
                         {"unwatched": True}, {"addedAt>>": "30d"}, {"audienceRating>>": 6.9}]}
    assert plex_filters({}) == {}
    f = plex_filters({"genres": ["A", "B"], "genre_mode": "all"})
    assert f == {"and": [{"genre": "A"}, {"genre": "B"}]}


def test_run_many_builds_in_parallel(monkeypatch):
    import threading
    import time as _t
    from app import rules as r

    running, peak, lock = [0], [0], threading.Lock()

    def slow(cid, backend):
        with lock:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
        _t.sleep(0.1)
        with lock:
            running[0] -= 1
        return {"status": "ok", "message": f"built {cid}"}

    monkeypatch.setattr(r, "run_collection", slow)
    t = _t.time()
    out = r.run_many(list(range(9)), None, workers=3)
    assert [o["message"] for o in out] == [f"built {i}" for i in range(9)]
    assert peak[0] == 3
    assert _t.time() - t < 0.6  # 9 builds of 0.1s, three at a time


def test_new_collections_go_last_in_an_arranged_library(client):
    from app import db, rules
    libs = client.get("/api/libraries").json()
    lib = next(l for l in libs if l["type"] == "movie")["key"]
    mk = lambda n: client.post("/api/collections", json={"rule": {"name": n, "library": lib,
        "sources": [{"type": "plex", "filters": {}}]}}).json()["id"]
    a, b, c = mk("Zebra"), mk("Apple"), mk("Mango")
    # never arranged: left alone (Plex sorts A–Z)
    assert not db.get_collection(a)["rule"]["sort_title"]
    client.post(f"/api/libraries/{lib}/order", json={"ids": [c, a, b]})
    new = mk("Brand New")
    titles = {db.get_collection(i)["rule"]["name"]: db.get_collection(i)["rule"]["sort_title"] for i in (a, b, c, new)}
    assert titles == {"Mango": "!001 Mango", "Zebra": "!002 Zebra", "Apple": "!003 Apple", "Brand New": "!004 Brand New"}
    # several at once (a starter pack) keep their own order at the end
    r = client.post("/api/collections/bulk", json={"rules": [
        {"name": "P1", "library": lib, "sources": [{"type": "plex", "filters": {}}]},
        {"name": "P2", "library": lib, "sources": [{"type": "plex", "filters": {}}]}]}).json()
    order = sorted((c["rule"]["sort_title"], c["rule"]["name"]) for c in client.get("/api/collections").json()
                   if c["rule"]["library"] == lib)
    assert [n for _, n in order] == ["Mango", "Zebra", "Apple", "Brand New", "P1", "P2"]


def test_new_last_with_decades_custom_titles_and_many(client):
    from app import db, rules
    mk = lambda n, **kw: db.add_collection(rules.normalize({"name": n, "library": "1",
        "sources": [{"type": "plex", "filters": {}}], **kw}))["id"]
    title = lambda i: db.get_collection(i)["rule"]["sort_title"]
    first = mk("First", sort_title="!001 First")
    old = mk("1980s", sort_title="!decade 1980s")   # added after arranging, before new ones got numbers
    db.record_run(old, "ok", "built")
    custom = mk("Mine", sort_title="zzz mine")
    new = mk("1990s", sort_title="!decade 1990s")
    # the older decade already in Plex is numbered too, so the new one really is last
    assert rules.place_new_last("1", [new]) == [("1", "1980s", "!002 1980s")]
    assert [title(i) for i in (first, old, new, custom)] == ["!001 First", "!002 1980s", "!003 1990s", "zzz mine"]
    # adding another moves nothing in Plex
    assert rules.place_new_last("1", [mk("Next")]) == []
    # numbers run out at 999: gaps are closed instead
    far = mk("Far", sort_title="!999 Far")
    end = mk("End")
    rules.place_new_last("1", [end])
    assert (title(far), title(end)) == ("!005 Far", "!006 End")


def test_random_order_reshuffles_every_build(client):
    from app import main, rules
    rule = {"name": "Shuffle", "library": "1", "sources": [{"type": "plex", "filters": {"decade": 1980}}],
            "sort": "random"}
    cid = client.post("/api/collections", json={"rule": rule}).json()["id"]
    b = main.backend()
    orders = []
    for _ in range(3):
        rules.run_collection(cid, b)
        col = next(c for c in b.plex_collections("1") if c["title"] == "Shuffle")
        orders.append(tuple(col.get("keys") or col.get("items") or []))
    # previews stay the same all day
    p1 = rules.resolve(rules.normalize(rule), b, rules.settings_dict())
    p2 = rules.resolve(rules.normalize(rule), b, rules.settings_dict())
    assert [i.key for i in p1.items] == [i.key for i in p2.items]
    # builds get new shuffles
    s1 = rules.resolve(rules.normalize(rule), b, rules.settings_dict(), seed="a")
    s2 = rules.resolve(rules.normalize(rule), b, rules.settings_dict(), seed="b")
    assert [i.key for i in s1.items] != [i.key for i in s2.items]
    assert sorted(i.key for i in s1.items) == sorted(i.key for i in s2.items)


def test_release_sorts_use_the_full_date():
    a, b, c = item(key="jan", year=2024, released="2024-01-05"), item(key="dec", year=2024, released="2024-12-20"), \
        item(key="old", year=1999, released="1999-06-01")
    assert [i.key for i in sort_items([a, c, b], "release_desc")] == ["dec", "jan", "old"]
    assert [i.key for i in sort_items([a, c, b], "release_asc")] == ["old", "jan", "dec"]


def test_the_old_year_sorts_become_release_dates(client):
    from app import db, rules
    base = {"name": "A24", "library": "1", "sources": [{"type": "plex", "filters": {"studio": "A24"}}]}
    assert rules.normalize({**base, "sort": "year_desc"})["sort"] == "release_desc"
    ids = [db.add_collection({**base, "name": s, "sort": s})["id"] for s in ("year_desc", "year_asc", "title")]
    db.set_setting("year_sorts_replaced", None)
    rules.replace_year_sorts()
    assert [db.get_collection(i)["rule"]["sort"] for i in ids] == ["release_desc", "release_asc", "title"]
    assert not {"year_desc", "year_asc"} & set(client.get("/api/meta").json()["sorts"])
    packs = client.get("/api/starter-packs/1").json()
    assert {r.get("sort") for p in packs if p["id"] == "studios" for r in p["rules"]} == {"release_desc"}
