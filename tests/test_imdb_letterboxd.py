"""IMDb and Letterboxd sources, with their websites faked."""
import json

import httpx
import pytest

from app import config
from app.kometa_import import convert_collection
from app.sources import imdb, letterboxd


# ---- IMDb ------------------------------------------------------------------------

def _title(i, kind="movie"):
    return {"id": f"tt{i:07d}", "titleText": {"text": f"Film {i}"}, "releaseYear": {"year": 2000 + i % 20},
            "titleType": {"id": kind}}


def imdb_client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_award_constraints_match_kometa():
    c, sort = imdb.search_constraints({"event.winning": "oscar_picture,oscar_director", "language": "en",
                                       "type": "movie,tv_movie", "genre": "sci-fi,horror",
                                       "votes.gte": 1000, "sort_by": "rating.desc"})
    assert c["awardConstraint"] == {"allEventNominations": [
        {"eventId": "ev0000003", "searchAwardCategoryId": "bestPicture", "winnerFilter": "WINNER_ONLY"},
        {"eventId": "ev0000003", "searchAwardCategoryId": "bestDirector", "winnerFilter": "WINNER_ONLY"}]}
    assert c["languageConstraint"] == {"allLanguages": ["en"]}
    assert c["titleTypeConstraint"] == {"anyTitleTypeIds": ["movie", "tvMovie"]}
    assert c["genreConstraint"] == {"allGenreIds": ["Sci-Fi", "Horror"]}
    assert c["userRatingsConstraint"] == {"ratingsCountRange": {"min": 1000}}
    assert sort == {"sortBy": "USER_RATING", "sortOrder": "DESC"}


def test_search_pages_through_results():
    calls = []

    def handler(req):
        body = json.loads(req.content)
        calls.append(body)
        after = body["variables"].get("after")
        start = 0 if not after else int(after)
        edges = [{"node": {"title": _title(i)}} for i in range(start, min(start + body["variables"]["first"], 300))]
        nxt = start + len(edges)
        return httpx.Response(200, json={"data": {"advancedTitleSearch": {
            "total": 300, "pageInfo": {"hasNextPage": nxt < 300, "endCursor": str(nxt)}, "edges": edges}}})

    rows = imdb.search({"event": "golden", "limit": 280}, client=imdb_client(handler))
    assert len(rows) == 280 and rows[0]["imdb"] == "tt0000000"
    assert len(calls) == 2 and "advancedTitleSearch" in calls[0]["query"]
    assert calls[0]["variables"]["constraints"]["awardConstraint"] == {"allEventNominations": [{"eventId": "ev0000292"}]}


def test_search_falls_back_to_persisted_query():
    seen = []

    def handler(req):
        if req.url.host == "raw.githubusercontent.com":
            return httpx.Response(200, text="abc123\n")
        body = json.loads(req.content)
        seen.append(body)
        if "query" in body:
            return httpx.Response(400, json={"errors": [{"message": "Unknown type AdvancedTitleSearchSort"}]})
        assert body["extensions"]["persistedQuery"]["sha256Hash"] == "abc123"
        assert body["variables"]["awardConstraint"]
        return httpx.Response(200, json={"data": {"advancedTitleSearch": {
            "pageInfo": {"hasNextPage": False}, "edges": [{"node": {"title": _title(5)}}]}}})

    imdb._hashes.clear()
    rows = imdb.search({"event": "bafta"}, client=imdb_client(handler))
    assert [r["imdb"] for r in rows] == ["tt0000005"] and len(seen) == 2


def test_list_and_errors():
    def handler(req):
        body = json.loads(req.content)
        if body["variables"]["id"] == "ls000000404":
            return httpx.Response(200, json={"errors": [{"message": "nope", "extensions": {"code": "RESOURCE_NOT_FOUND"}}]})
        edges = [{"listItem": _title(1)}, {"listItem": _title(2, "tvSeries")}, {"listItem": {"id": "nm0000001"}}]
        return httpx.Response(200, json={"data": {"list": {"titleListItemSearch": {
            "pageInfo": {"hasNextPage": False}, "edges": edges}}}})

    rows = imdb.imdb_list("https://www.imdb.com/list/ls055592025/?ref_=x", client=imdb_client(handler))
    assert [r["imdb"] for r in rows] == ["tt0000001", "tt0000002"]
    with pytest.raises(imdb.ImdbError, match="couldn't find"):
        imdb.imdb_list("ls000000404", client=imdb_client(handler))
    with pytest.raises(imdb.ImdbError, match="IMDb list link"):
        imdb.list_id("https://example.com/whatever")


def test_fetch_keeps_only_the_library_kind(monkeypatch):
    monkeypatch.setattr(imdb, "imdb_list", lambda url, limit: [
        {"imdb": "tt1", "title": "A", "year": 1, "kind": "movie"},
        {"imdb": "tt2", "title": "B", "year": 2, "kind": "tvSeries"}])
    imdb._cache.clear()
    assert [r["imdb"] for r in imdb.fetch({"type": "imdb", "mode": "list", "url": "ls1"}, "movie")] == ["tt1"]
    assert [r["imdb"] for r in imdb.fetch({"type": "imdb", "mode": "list", "url": "ls1"}, "show")] == ["tt2"]


# ---- Letterboxd -------------------------------------------------------------------

LIST_PAGE = """
<ul class="poster-list">
 <li class="posteritem"><div class="react-component" data-component-class="LazyPoster"
   data-film-id="51518" data-item-slug="the-matrix" data-item-link="/film/the-matrix/"
   data-item-name="The Matrix (1999)"></div></li>
 <li><div class="really-lazy-load poster film-poster" data-film-id="1" data-film-slug="heat-1995"
   data-target-link="/film/heat-1995/" data-film-release-year="1995"></div></li>
 <li><div data-film-id="2" data-item-slug="some-show" data-item-link="/film/some-show/" data-item-name="Some Show (2010)"></div></li>
</ul>
{next}
"""
PAGE2 = """<div data-film-id="9" data-item-slug="alien" data-item-link="/film/alien/" data-item-name="Alien (1979)"></div>"""
FILMS = {
    "the-matrix": '<body class="film" data-tmdb-id="603" data-tmdb-type="movie"><a href="http://www.imdb.com/title/tt0133093/maindetails">IMDb</a>',
    "heat-1995": '<body><a href="https://www.themoviedb.org/movie/949/">TMDB</a>',
    "some-show": '<body data-tmdb-id="1399" data-tmdb-type="tv">',
    "alien": '<body data-tmdb-id="348" data-tmdb-type="movie">',
}


def fake_letterboxd(calls):
    def get(url):
        calls.append(url)
        if "/film/" in url:
            slug = url.rstrip("/").split("/")[-1]
            return 200, url, FILMS[slug]
        if url.endswith("/page/2/"):
            return 200, url, PAGE2
        if "missing" in url:
            return 404, url, ""
        if "blocked" in url:
            return 403, url, "<html><title>Just a moment...</title>"
        return 200, url, LIST_PAGE.replace("{next}", '<a class="next" href="/someone/list/xmas/by/rating/page/2/">Next</a>')
    return get


def test_letterboxd_list_to_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(letterboxd, "_ids", None)
    calls = []
    monkeypatch.setattr(letterboxd, "_get", fake_letterboxd(calls))
    monkeypatch.setattr(letterboxd, "MIN_GAP", 0)
    letterboxd._cache.clear()
    rows = letterboxd.fetch({"type": "letterboxd", "url": "https://letterboxd.com/someone/list/xmas/by/rating/"}, "movie")
    assert [(r["title"], r["year"], r["tmdb"]) for r in rows] == [
        ("The Matrix", 1999, "603"), ("Heat 1995", 1995, "949"), ("Alien", 1979, "348")]
    assert rows[0]["imdb"] == "tt0133093"
    assert (tmp_path / "cache" / "letterboxd.json").exists()

    # second time: film ids come from the saved file, only list pages are read
    calls.clear()
    letterboxd._cache.clear()
    monkeypatch.setattr(letterboxd, "_ids", None)
    letterboxd.fetch({"type": "letterboxd", "url": "https://letterboxd.com/someone/list/xmas/by/rating/", "limit": 2}, "movie")
    assert not [c for c in calls if "/film/" in c]
    assert len(calls) == 1  # the limit was reached on page one


def test_letterboxd_errors(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(letterboxd, "_get", fake_letterboxd([]))
    letterboxd._cache.clear()
    with pytest.raises(letterboxd.LetterboxdError, match="couldn't find"):
        letterboxd.fetch({"url": "https://letterboxd.com/x/list/missing/"}, "movie")
    with pytest.raises(letterboxd.LetterboxdError, match="turned the request away"):
        letterboxd.fetch({"url": "https://letterboxd.com/x/list/blocked/"}, "movie")
    with pytest.raises(letterboxd.LetterboxdError, match="only fit a movie"):
        letterboxd.fetch({"url": "https://letterboxd.com/x/list/a/"}, "show")
    with pytest.raises(letterboxd.LetterboxdError, match="isn't a Letterboxd"):
        letterboxd.normalize_url("https://example.com/list/a/")
    assert letterboxd.normalize_url("letterboxd.com/x/list/a/page/3/") == "https://letterboxd.com/x/list/a/"


# ---- Kometa import -------------------------------------------------------------------

def test_kometa_letterboxd_and_imdb_import():
    c = convert_collection("Christmas", {
        "letterboxd_list": ["https://letterboxd.com/a/list/xmas/by/rating/"],
        "letterboxd_list_details": [{"url": "https://letterboxd.com/b/list/more/", "limit": 100, "note": "x"}],
        "imdb_list": ["https://www.imdb.com/list/ls012345678/", {"list_id": "ls000000001", "limit": 50}],
        "imdb_chart": "top_movies",
    }, {})
    assert c["rule"]["sources"] == [
        {"type": "letterboxd", "url": "https://letterboxd.com/a/list/xmas/by/rating/"},
        {"type": "letterboxd", "url": "https://letterboxd.com/b/list/more/", "limit": 100},
        {"type": "imdb", "mode": "list", "url": "https://www.imdb.com/list/ls012345678/"},
        {"type": "imdb", "mode": "list", "url": "ls000000001", "limit": 50},
        {"type": "imdb", "mode": "chart", "chart": "top_movies"},
    ]
    assert c["status"] == "partial" and any("note" in n for n in c["notes"])

    aw = convert_collection("Razzies", {"imdb_award": {"event_id": "ev0000558", "event_year": "all", "winning": True}}, {})
    assert aw["rule"]["sources"] == [{"type": "imdb", "mode": "search",
                                      "search": {"event.winning": "ev0000558", "limit": 1000}}]
