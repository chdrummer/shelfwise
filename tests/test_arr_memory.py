"""Titles deleted from Radarr/Sonarr aren't sent again."""
import json

import httpx
import pytest

from app import arr, arr_memory, db, logs


class Radarr:
    """A small pretend Radarr. Like the real one, it takes back a movie that was deleted."""

    def __init__(self, movies=(), excluded=(), exclusions_ok=True):
        self.movies = {m: {"tmdbId": m, "imdbId": f"tt{m:07d}", "tags": []} for m in movies}
        self.excluded, self.ok, self.lookups = list(excluded), exclusions_ok, 0

    def handler(self, req):
        p = req.url.path.replace("/api/v3", "")
        if p == "/tag":
            return httpx.Response(200, json=[{"id": 9, "label": "shelfwise"}])
        if p == "/exclusions":
            return httpx.Response(200, json=[{"tmdbId": t} for t in self.excluded]) if self.ok else httpx.Response(500)
        if p.startswith("/movie/lookup/"):
            self.lookups += 1
            t = int(req.url.params.get("tmdbId") or req.url.params["imdbId"][2:])
            return httpx.Response(200, json={"tmdbId": t, "imdbId": f"tt{t:07d}", "title": "M", "id": 0})
        if req.method == "POST":
            b = json.loads(req.content)
            self.movies[b["tmdbId"]] = {"tmdbId": b["tmdbId"], "imdbId": b["imdbId"], "tags": b["tags"]}
            return httpx.Response(201, json={"id": 1})
        return httpx.Response(200, json=list(self.movies.values()))

    def send(self, rows, **opts):
        return arr.add_missing("movie", rows, {"max": 50, **opts}, transport=httpx.MockTransport(self.handler))


@pytest.fixture
def ready(client):
    arr.save_settings("radarr", {"url": "http://r", "api_key": "key", "quality_profile_id": 4, "root_folder": "/m"})
    return client


def tmdb(*n):
    return [{"tmdb": str(i), "title": f"T{i}", "year": 2000} for i in n]


def imdb(*n):
    return [{"imdb": f"tt{i:07d}", "title": f"T{i}", "year": 2000} for i in n]


def test_deleted_movies_stay_deleted(ready):
    r = Radarr()
    assert len(r.send(imdb(1, 2, 3))["added"]) == 3
    del r.movies[1], r.movies[2]
    n = r.lookups
    out = r.send(imdb(1, 2, 3, 4))
    assert out["removed"] == ["T1 (2000)", "T2 (2000)"] and out["existing"] == ["T3 (2000)"]
    assert out["added"] == ["T4 (2000)"] and 1 not in r.movies and r.lookups == n + 1
    assert "2 not sent again (you removed them from Radarr)" in arr.summary(out)
    # the same movie on a list that uses other ids
    assert r.send(tmdb(1))["removed"] == ["T1 (2000)"]
    # they don't use up the limit
    assert r.send(imdb(1, 2) + imdb(5, 6), max=1)["added"] == ["T5 (2000)"]


def test_movies_that_were_there_already_count_too(ready):
    r = Radarr(movies=[7])
    assert r.send(imdb(7))["existing"]
    del r.movies[7]
    assert r.send(tmdb(7))["removed"] and not r.movies


def test_tagged_movies_from_older_versions(ready):
    r = Radarr(movies=[8])
    r.movies[8]["tags"] = [9]  # sent before Shelfwise remembered anything
    r.send(tmdb(1))
    del r.movies[8]
    assert r.send(imdb(8))["removed"]


def test_radarrs_own_exclusions(ready):
    assert Radarr(excluded=[5]).send(tmdb(5, 6))["removed"] == ["T5 (2000)"]
    out = Radarr(excluded=[5], exclusions_ok=False).send(imdb(5))  # no list: carry on
    assert out["added"] == ["T5 (2000)"]


def test_send_again_on_purpose(ready):
    r = Radarr()
    r.send(tmdb(1))
    r.movies.clear()
    assert r.send(tmdb(1), resend=True)["added"]
    r.movies.clear()
    assert r.send(tmdb(1))["removed"]
    s = ready.post("/api/arr/forget", json={"service": "radarr"}).json()
    assert s["remembered"] == 0 and r.send(tmdb(1))["added"]
    assert ready.get("/api/arr/settings").json()["radarr"]["remembered"] == 1


def test_sonarr_too(client):
    arr.save_settings("sonarr", {"url": "http://s", "api_key": "key", "quality_profile_id": 1, "root_folder": "/tv"})
    series = {}

    def handler(req):
        p = req.url.path.replace("/api/v3", "")
        if p == "/tag":
            return httpx.Response(200, json=[{"id": 9, "label": "shelfwise"}])
        if p == "/importlistexclusion":
            return httpx.Response(200, json=[{"tvdbId": 99}])
        if p == "/series/lookup":
            t = int(req.url.params["term"].split(":")[1])
            return httpx.Response(200, json=[{"tvdbId": t, "title": "S"}])
        if req.method == "POST":
            b = json.loads(req.content)
            series[b["tvdbId"]] = {"tvdbId": b["tvdbId"], "tags": b["tags"]}
            return httpx.Response(201, json={"id": 1})
        return httpx.Response(200, json=list(series.values()))
    send = lambda *n: arr.add_missing("show", [{"tvdb": str(i), "title": f"S{i}"} for i in n],
                                      transport=httpx.MockTransport(handler))
    assert len(send(1, 99)["added"]) == 1
    series.clear()
    assert len(send(1, 99)["removed"]) == 2 and not series
    assert arr_memory.count("radarr") == 0


def test_learns_from_the_saved_log_once(client):
    logs.folder().mkdir(parents=True, exist_ok=True)
    u = "INFO httpx: HTTP Request:"
    text = "\n".join([
        f'{u} GET http://r:7878/api/v3/movie/lookup/imdb?imdbId=tt0000001 "HTTP/1.1 200 OK"',
        f'{u} GET http://r:7878/api/v3/movie/lookup/imdb?imdbId=tt0000002 "HTTP/1.1 200 OK"',
        f'{u} POST http://r:7878/api/v3/movie "HTTP/1.1 201 Created"',
        f'{u} GET http://r:7878/api/v3/movie/lookup/tmdb?tmdbId=33 "HTTP/1.1 200 OK"',
        f'{u} POST http://r:7878/api/v3/movie "HTTP/1.1 201 Created"',
        f'{u} GET http://s:8989/api/v3/series/lookup?term=tvdb%3A44 "HTTP/1.1 200 OK"',
        f'{u} POST http://s:8989/api/v3/series "HTTP/1.1 201 Created"',
        f'{u} GET http://s:8989/api/v3/series/lookup?term=Some%20Show "HTTP/1.1 200 OK"',
        f'{u} POST http://s:8989/api/v3/series "HTTP/1.1 201 Created"'])
    (logs.folder() / "shelfwise.log.1").write_text(text)
    db.set_setting("arr_seen_from_log", None)
    assert arr_memory.learn_from_log() == 3
    assert arr_memory.known("radarr") == {"imdb:tt0000002", "tmdb:33"} and arr_memory.known("sonarr") == {"tvdb:44"}
    arr_memory.forget("radarr")
    assert arr_memory.learn_from_log() == 0 and arr_memory.count("radarr") == 0


def test_backup_keeps_them(client):
    arr_memory.remember("radarr", [{"tmdb:1", "imdb:tt1"}])
    bk = client.get("/api/backup").json()
    arr_memory.forget("radarr")
    arr_memory.remember("radarr", [{"tmdb:2"}])
    client.post("/api/restore", json={"data": bk})
    assert arr_memory.known("radarr") == {"tmdb:1", "imdb:tt1", "tmdb:2"} and arr_memory.count("radarr") == 2
