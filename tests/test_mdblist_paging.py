import httpx

from app.sources import external


def fake(total, headers=True, ignore_offset=False):
    calls = []

    def get(url, params=None, **kw):
        calls.append(dict(params or {}))
        off = 0 if ignore_offset else int(params.get("offset", 0))
        lim = int(params.get("limit", 2000))
        ids = list(range(off, min(off + lim, total)))
        body = [{"title": f"M{i}", "mediatype": "movie", "ids": {"tmdb": i}} for i in ids]
        h = {"X-Has-More": "true" if off + lim < total else "false"} if headers else {}
        return httpx.Response(200, json=body, headers=h, request=httpx.Request("GET", url))
    return get, calls


def test_pages_with_key(monkeypatch):
    get, calls = fake(2500)
    monkeypatch.setattr(external.httpx, "get", get)
    out = external.mdblist({"url": "https://mdblist.com/lists/u/big"}, "movie", key="k")
    assert len(out) == 2500 and [c["offset"] for c in calls] == [0, 1000, 2000]


def test_public_feed_pages_until_short(monkeypatch):
    get, calls = fake(2300, headers=False)
    monkeypatch.setattr(external.httpx, "get", get)
    out = external.mdblist({"url": "https://mdblist.com/lists/u/big"}, "movie")
    assert len(out) == 2300 and len(calls) == 3


def test_limit_stops_early(monkeypatch):
    get, calls = fake(5000)
    monkeypatch.setattr(external.httpx, "get", get)
    out = external.mdblist({"url": "https://mdblist.com/lists/u/big", "limit": 1200}, "movie", key="k")
    assert len(out) == 1200 and len(calls) == 2


def test_repeated_page_stops(monkeypatch):
    get, calls = fake(5000, headers=False, ignore_offset=True)
    monkeypatch.setattr(external.httpx, "get", get)
    out = external.mdblist({"url": "https://mdblist.com/lists/u/big"}, "movie")
    assert len(out) == 1000 and len(calls) == 2
