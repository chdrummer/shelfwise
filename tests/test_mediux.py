"""MediUX client, against a fake API shaped like docs.mediux.io describes."""
import httpx
import pytest

from app import config
from app.sources import mediux


def poster(i, lang="en"):
    return {"id": f"6d5b60e2-ad28-4e03-8dcf-00000000000{i}", "extension": "png", "language": lang}


SETS = {"data": [
    {"id": 11, "title": "Set #11", "creator": {"id": "u1", "username": "alpha"}, "downloadCount": 50, "updatedAt": "2026-12-01T00:00:00.000Z"},
    {"id": 12, "title": "Set #12", "creator": {"id": "u2", "username": "beta"}, "downloadCount": 900, "updatedAt": "2026-11-01T00:00:00.000Z"},
    {"id": 13, "title": "Set #13", "creator": {"id": "u3", "username": "gamma"}, "downloadCount": 10, "updatedAt": "2026-10-01T00:00:00.000Z"},
]}


def detail(i, with_poster=True):
    return {"data": {"kind": "collectionSet", "id": i, "title": f"Set #{i}", "creator": {"id": "u", "username": "x"},
                     "collection": {"id": 2344, "poster": poster(i, "xx" if i == 12 else "en") if with_poster else None},
                     "movies": [{"id": 1, "poster": poster(1)}, {"id": 2, "poster": None}]}}


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(mediux, "_memo", None)
    calls = []

    def handler(req):
        calls.append((req.url.path, req.headers.get("if-none-match")))
        assert req.headers["user-agent"].startswith("Shelfwise/")
        p = req.url.path
        if p == "/collections/tmdb/10":
            return httpx.Response(302, headers={"location": "/collections/2344"})
        if p == "/collections/tmdb/999":
            return httpx.Response(404, json={"data": None, "error": {"code": "notFound"}})
        if p == "/collections/2344/sets":
            if req.headers.get("if-none-match") == '"v1"':
                return httpx.Response(304)
            return httpx.Response(200, json=SETS, headers={"etag": '"v1"'})
        if p.startswith("/collection-set/"):
            i = int(p.rsplit("/", 1)[1])
            return httpx.Response(200, json=detail(i, with_poster=i != 13))
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler)), calls


def test_sets_for_a_franchise(api):
    c, calls = api
    sets = mediux.collection_sets("10", client=c)
    assert [s["id"] for s in sets] == [11, 12]  # 13 has no collection poster
    s12 = sets[1]
    assert s12["creator"] == "beta" and s12["downloads"] == 900 and s12["language"] == "xx"
    pid = poster(12)["id"]
    assert s12["image"] == f"https://img.mediux.io/assets/original/{pid}.png"
    assert s12["thumb"] == f"https://img.mediux.io/assets/w300/{pid}.avif"
    assert s12["movie_posters"] == 1

    top = mediux.collection_sets("10", client=c, limit=1, most_downloaded=True)
    assert [s["id"] for s in top] == [12]


def test_answers_are_reused_and_missing_titles_remembered(api, monkeypatch):
    c, calls = api
    mediux.collection_sets("10", client=c)
    n = len(calls)
    mediux.collection_sets("10", client=c)
    assert len(calls) == n  # all from memory

    # after the fresh period, ask again with the ETag; a 304 keeps the old answer
    for v in mediux._memo.values():
        v["at"] -= mediux.FRESH_FOR + 1
    sets = mediux.collection_sets("10", client=c)
    assert [s["id"] for s in sets] == [11, 12]
    assert ("/collections/2344/sets", '"v1"') in calls

    assert mediux.collection_sets("999", client=c) == []
    n = len(calls)
    assert mediux.collection_sets("999", client=c) == []
    assert len(calls) == n  # the 404 is remembered


def test_bad_image_ids_are_refused():
    assert mediux.image_url({"id": "../../etc/passwd", "extension": "png"}) is None
    assert mediux.image_url({"id": "6d5b60e2-ad28", "extension": "p/ng"}).endswith(".jpg")


def test_demo_picker_and_apply(client):
    sets = client.get("/api/mediux/sets?tmdb_collection=10").json()["sets"]
    assert len(sets) == 3
    r = client.post("/api/mediux/apply", json={"set_id": sets[0]["id"]}).json()
    assert len(r["id"]) == 16 and r["creator"] == sets[0]["creator"]
