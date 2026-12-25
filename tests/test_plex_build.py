"""Building against a pretend Plex server: real python-plexapi, real HTTP, awkward answers."""
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

import pytest

from app import plex_backend, rules
from app.media import Item

ERR = "<html><head><title>Internal Server Error</title></head><body><h1>500 Internal Server Error</h1></body></html>"


class FakePlex:
    def __init__(self):
        self.titles = {n: f"Movie {n}" for n in range(1, 41)}
        self.members = [1, 2, 3, 4]
        self.exists = True
        self.hub = {"promotedToRecommended": 0, "promotedToOwnHome": 1, "promotedToSharedHome": 0}
        self.fail_remove = {}   # key -> how many times to answer 500 (-1 = always)
        self.fail_add = set()   # any add containing one of these answers 500
        self.remove_then_500 = set()  # does the work, then answers 500
        self.log = []

    def video(self, n):
        return f'<Video ratingKey="{n}" key="/library/metadata/{n}" type="movie" title="{self.titles[n]}" librarySectionID="1"/>'

    def collection(self):
        return ('<Directory ratingKey="900" key="/library/collections/900/children" type="collection" subtype="movie" '
                f'title="On Apple TV" titleSort="On Apple TV" librarySectionID="1" smart="0" childCount="{len(self.members)}">'
                '<Label tag="Shelfwise"/></Directory>')

    def hub_xml(self):
        a = " ".join(f'{k}="{v}"' for k, v in self.hub.items())
        return f'<Hub identifier="custom.collection.1.900" title="On Apple TV" {a}/>'

    def handle(self, method, path, q):
        self.log.append((method, path))
        box = lambda inner="", attrs="": (200, f'<MediaContainer size="1" librarySectionID="1" {attrs}>{inner}</MediaContainer>')
        if path == "/":
            return box(attrs='friendlyName="Fake" machineIdentifier="abc" version="1.42"')
        if path in ("/library", "/library/"):
            return box()
        if path in ("/library/sections", "/library/sections/"):
            return box('<Directory key="1" type="movie" title="Movies" uuid="u"/>')
        if path in ("/library/sections/1/all", "/library/sections/1/collections"):
            return box(self.collection() if self.exists else "", f'totalSize="{int(self.exists)}"')
        if m := re.fullmatch(r"/library/metadata/([\d,]+)", path):
            keys = [int(k) for k in m.group(1).split(",")]
            if keys == [900]:
                return box(self.collection()) if self.exists else (404, "gone")
            return box("".join(self.video(k) for k in keys))
        if path.startswith("/library/collections/900"):
            if not self.exists:
                return 404, "gone"
            if path.endswith("/children"):
                return box("".join(self.video(k) for k in self.members), f'totalSize="{len(self.members)}"')
            if method == "PUT" and path.endswith("/items"):
                keys = [int(k) for k in unquote(q["uri"][0]).rsplit("/", 1)[1].split(",")]
                if self.fail_add & set(keys):
                    return 500, ERR
                self.members += [k for k in keys if k not in self.members]
                return box()
            if method == "DELETE" and (m := re.search(r"/items/(\d+)$", path)):
                k = int(m.group(1))
                if self.fail_remove.get(k):
                    self.fail_remove[k] -= 1
                    return 500, ERR
                if k not in self.members:
                    return 500, ERR
                self.members.remove(k)
                self.exists = bool(self.members)
                return (500, ERR) if k in self.remove_then_500 else box()
            return box(self.collection())
        if path.startswith("/hubs/sections/1/manage"):
            if method == "PUT":
                self.hub = {k: int(q[k][0]) for k in self.hub}
            return box(self.hub_xml())
        return 404, "?"

    def removes(self, n):
        return self.log.count(("DELETE", f"/library/collections/900/items/{n}"))


@pytest.fixture
def plex(monkeypatch):
    fake = FakePlex()

    class H(BaseHTTPRequestHandler):
        def _go(self):
            u = urlparse(self.path)
            code, body = fake.handle(self.command, u.path, parse_qs(u.query))
            data = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", "text/xml")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        do_GET = do_PUT = do_POST = do_DELETE = _go

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(plex_backend, "RETRY_WAITS", (0, 0), raising=False)
    fake.backend = plex_backend.PlexBackend(f"http://127.0.0.1:{srv.server_port}", "t")
    yield fake
    srv.shutdown()
    srv.server_close()


def build(plex, want, vis=None, **rule):
    items = [Item(key=str(n), title=f"Movie {n}", year=2000, type="movie") for n in want]
    return plex.backend.apply("1", "On Apple TV", items, {"mode": "sync", "visibility": vis or {}, **rule})


OFF = {"library": False, "home": False, "shared": False}


def test_stuck_title_does_not_stop_home_change_or_other_titles(plex):
    """The reported bug: Plex answered 500 while removing one title, and the collection stayed on Home."""
    plex.fail_remove = {2: -1}
    res = build(plex, [1, 5], OFF)
    assert plex.hub["promotedToOwnHome"] == 0
    assert sorted(plex.members) == [1, 2, 5]  # 3 and 4 went, 5 came, only 2 is stuck
    assert res["status"] == "ok" and res["total"] == 3
    assert "wouldn't remove Movie 2" in res["message"] and "http" not in res["message"]


def test_hiccup_is_retried(plex):
    plex.fail_remove = {2: 1}
    res = build(plex, [1, 3, 4])
    assert plex.members == [1, 3, 4] and plex.removes(2) == 2
    assert res["message"] == "Updated: 3 items (+0 / -1)"


def test_error_after_the_work_was_done_counts_as_done(plex):
    plex.remove_then_500 = {2}
    res = build(plex, [1, 3, 4])
    assert res["message"] == "Updated: 3 items (+0 / -1)"


def test_one_bad_title_does_not_cost_the_batch(plex):
    plex.fail_add = {7}
    res = build(plex, [1, 2, 3, 4, 6, 7, 8])
    assert plex.members == [1, 2, 3, 4, 6, 8]
    assert res["status"] == "ok" and "wouldn't add Movie 7" in res["message"]


def test_gives_up_when_plex_is_struggling(plex):
    plex.members = list(range(1, 21))
    plex.fail_remove = {n: -1 for n in range(2, 21)}
    res = build(plex, [1], OFF)
    assert res["status"] == "error" and "and 16 more" in res["message"]
    assert sum(plex.removes(n) for n in range(2, 21)) == plex_backend.GIVE_UP_AFTER * 3  # the fixture allows 3 tries
    assert plex.hub["promotedToOwnHome"] == 0


def test_removing_the_last_title(plex):
    assert build(plex, [])["status"] == "empty" and not plex.exists


def test_visibility_is_left_alone_unless_set(plex):
    build(plex, [1, 2, 3, 4])
    assert plex.hub["promotedToOwnHome"] == 1
    assert plex.backend.get_visibility("1", "On Apple TV") == {"library": False, "home": True, "shared": False}


def test_errors_read_like_sentences():
    from plexapi.exceptions import BadRequest
    e = BadRequest(f"(500) internal_server_error; http://172.18.0.1:32400/library/collections/1/items/2 {ERR}")
    msg = rules.explain(e)
    assert "internal error (500)" in msg and "http" not in msg and "<" not in msg
    assert rules.explain(ValueError("odd")) == "ValueError: odd"


def test_visibility_endpoint(client):
    rule = {"name": "80s", "library": "1", "sources": [{"type": "plex", "filters": {"decade": 1980}}],
            "visibility": {"home": True}}
    cid = client.post("/api/collections", json={"rule": rule, "build": True}).json()["id"]
    assert client.get(f"/api/collections/{cid}/visibility").json() == {"library": False, "home": True, "shared": False}
    client.put(f"/api/collections/{cid}", json={"rule": {**rule, "visibility": OFF}, "build": True})
    assert client.get(f"/api/collections/{cid}/visibility").json() == OFF
    draft = client.post("/api/collections", json={"rule": {**rule, "name": "D", "draft": True}}).json()["id"]
    assert client.get(f"/api/collections/{draft}/visibility").json() is None
