"""A tiny pretend Plex server for testing builds over real HTTP.

It saves one title or one move at a time. A request that isn't done within `patience` seconds gets a
500, with whatever was saved so far left behind. That matches what a real server's log showed when
big builds overlapped: errors on large requests, and collections left with only a few titles."""
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse
from xml.sax.saxutils import quoteattr

ROOT = ('<MediaContainer friendlyName="Fake" machineIdentifier="m1" version="1.0" platform="Linux" '
        'myPlexSigninState="ok" size="0"/>')


class FakePlex:
    def __init__(self, titles=600, patience=0.3, per_title=0.0, per_move=0.0):
        self.titles, self.patience = titles, patience
        self.per_title, self.per_move = per_title, per_move
        self.cols: dict[int, dict] = {}
        self.hubs: dict[str, list] = {}  # rows of the library: [recommended, own home, friends' home]
        self.unlisted: set = set()     # rows Plex has but leaves out of its list
        self.fail: list = []          # statuses to answer the next changes with
        self.fail_after_saving = False
        self.writing = self.most_at_once = 0
        self.writes: list = []        # (method, path, number of titles)
        self._count, self._db = threading.Lock(), threading.Lock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            disable_nagle_algorithm = True  # otherwise every answer waits 40 ms

            def log_message(self, *a):
                pass

            def _answer(self):
                n = int(self.headers.get("Content-Length") or 0)
                if n:
                    self.rfile.read(n)
                status, body = fake.handle(self.command, self.path, "json" in (self.headers.get("Accept") or ""))
                data = body.encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = do_DELETE = _answer

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def keys(self, title):
        found = [c["keys"] for c in self.cols.values() if c["title"] == title]
        assert len(found) == 1, f"{len(found)} collections called {title}"
        return found[0]

    # -- answers
    def _video(self, k):
        return f'<Video ratingKey="{k}" key="/library/metadata/{k}" type="movie" title="Movie {k}" year="2000"/>'

    def _col(self, cid):
        c = self.cols[cid]
        labels = "".join(f"<Label tag={quoteattr(x)}/>" for x in c["labels"])
        return (f'<Directory ratingKey="{cid}" key="/library/collections/{cid}/children" type="collection" '
                f'title={quoteattr(c["title"])} titleSort={quoteattr(c["sort"])} subtype="movie" smart="{c.get("smart", 0)}" '
                f'collectionSort="{c["mode"]}" summary={quoteattr(c.get("summary", ""))} childCount="{len(c["keys"])}" librarySectionID="1">{labels}'
                f'<Preferences><Setting id="collectionSort" type="int" default="0" value="{c["mode"]}" '
                f'enumValues="0:Release date|1:Alphabetical|2:Custom"/></Preferences></Directory>')

    @staticmethod
    def _wrap(inner, n=1):
        return f'<MediaContainer size="{n}" totalSize="{n}" librarySectionID="1">{inner}</MediaContainer>'

    def handle(self, method, raw, as_json):
        u = urlparse(raw)
        path, q = u.path, {k: v[0] for k, v in parse_qs(u.query, keep_blank_values=True).items()}
        if method == "GET":
            return self._read(path, q, as_json)
        with self._count:
            self.writing += 1
            self.most_at_once = max(self.most_at_once, self.writing)
            forced = self.fail.pop(0) if self.fail else None
        try:
            if forced and not self.fail_after_saving:
                return forced, "Internal Server Error"
            answer = self._write(method, path, q)
            return (forced, "Internal Server Error") if forced else answer
        finally:
            with self._count:
                self.writing -= 1

    def _read(self, path, q, as_json):
        if path in ("/", "/identity"):
            return 200, ROOT
        if path in ("/library", "/library/"):
            return 200, '<MediaContainer identifier="com.plexapp.plugins.library" title1="Library"/>'
        if path.startswith("/library/sections") and re.fullmatch(r"/library/sections(/all)?/?", path):
            return 200, self._wrap('<Directory key="1" type="movie" title="Movies" uuid="u1" agent="a" scanner="s" language="en"/>')
        m = re.fullmatch(r"/library/metadata/([\d,]+)", path)
        if m:
            ks = m.group(1).split(",")
            return 200, self._wrap("".join(self._video(k) if int(k) not in self.cols else self._col(int(k)) for k in ks), len(ks))
        m = re.fullmatch(r"/library/collections/(\d+)(/children)?", path)
        if m:
            c = self.cols.get(int(m.group(1)))
            if c is None:
                return 404, "Not Found"
            if not m.group(2):
                return 200, self._wrap(self._col(int(m.group(1))))
            if as_json:
                import json
                return 200, json.dumps({"MediaContainer": {"Metadata": [{"ratingKey": k} for k in c["keys"]]}})
            return 200, self._wrap("".join(self._video(k) for k in c["keys"]), len(c["keys"]))
        if path == "/hubs/sections/1/manage" and "metadataItemId" not in q:
            return 200, self._wrap("".join(
                f'<Hub identifier="{h}" title={quoteattr(self.cols[int(h.rsplit(".", 1)[-1])]["title"] if h.startswith("custom") else h)} '
                f'promotedToRecommended="{v[0]}" promotedToOwnHome="{v[1]}" promotedToSharedHome="{v[2]}"/>' for h, v in self.hubs.items() if h not in self.unlisted))
        if path.startswith("/hubs/sections/1/manage"):
            cid = int(q.get("metadataItemId") or path.rsplit(".", 1)[-1])
            home = self.cols[cid].get("home", 0)
            return 200, self._wrap(f'<Hub identifier="custom.collection.1.{cid}" title="x" promotedToRecommended="0" '
                                   f'promotedToOwnHome="{home}" promotedToSharedHome="0"/>')
        if path.startswith("/library/sections/1/"):
            if q.get("type") == "18" or path.endswith("/collections"):
                t = q.get("title") or q.get("title=")
                hit = [cid for cid, c in self.cols.items() if t is None or c["title"].lower() == t.lower()]
                return 200, self._wrap("".join(self._col(c) for c in hit), len(hit))
        return 404, f"Not Found {path}"

    def _write(self, method, path, q):
        uri = re.search(r"metadata/([\d,]+)", unquote(q.get("uri", "")))
        ks = uri.group(1).split(",") if uri else []
        self.writes.append((method, path, len(ks)))
        end = time.time() + self.patience

        def save(keys):
            for k in ks:
                with self._db:
                    if time.time() > end:
                        return 500, "Internal Server Error"
                    time.sleep(self.per_title)
                    if k not in keys:
                        keys.append(k)
            return 200, self._wrap("", 0)
        if method == "POST" and path == "/library/collections":
            cid = 9000 + len(self.cols)
            self.cols[cid] = {"title": q["title"], "sort": q["title"], "keys": [], "labels": [], "mode": 0}
            status, body = save(self.cols[cid]["keys"])
            return (200, self._wrap(self._col(cid))) if status == 200 else (status, body)
        m = re.fullmatch(r"/library/collections/(\d+)/items(?:/(\d+)(/move)?)?", path)
        if m:
            keys = self.cols[int(m.group(1))]["keys"]
            if m.group(3):
                with self._db:
                    time.sleep(self.per_move)
                    keys.remove(m.group(2))
                    keys.insert(keys.index(q["after"]) + 1 if q.get("after") else 0, m.group(2))
            elif method == "DELETE":
                keys.remove(m.group(2))
            else:
                return save(keys)
            return 200, self._wrap("", 0)
        shown = [int(q.get(f"promotedTo{k}", 0)) for k in ("Recommended", "OwnHome", "SharedHome")]
        if path == "/hubs/sections/1/manage" and method == "POST":  # a new one goes last
            self.hubs[f"custom.collection.1.{q['metadataItemId']}"] = shown
            self.cols[int(q["metadataItemId"])]["home"] = shown[1]
            return 200, self._wrap("", 0)
        row = re.fullmatch(r"/hubs/sections/1/manage/([^/]+)(/move)?", path)
        if row and row[1] in self.hubs:
            if row[2]:
                if q.get("after") and q["after"] not in self.hubs:
                    return 400, "Bad Request"
                rest = [h for h in self.hubs if h != row[1]]
                rest.insert(rest.index(q["after"]) + 1 if q.get("after") else 0, row[1])
                self.hubs = {h: self.hubs[h] for h in rest}
            else:
                self.hubs[row[1]] = shown
            return 200, self._wrap("", 0)
        hub = re.search(r"/hubs/sections/1/manage/custom\.collection\.1\.(\d+)", path)
        if hub:
            self.cols[int(hub[1])]["home"] = int(q["promotedToOwnHome"])
            return 200, self._wrap("", 0)
        cid = q.get("id") or (re.search(r"/library/(?:collections|metadata)/(\d+)", path) or [None, None])[1]
        if cid and int(cid) in self.cols:
            c = self.cols[int(cid)]
            if "titleSort.value" in q:
                c["sort"] = q["titleSort.value"]
            if "summary.value" in q:
                c["summary"] = q["summary.value"]
            gone = q.get("label[].tag.tag-", "").split(",")
            c["labels"] = [x for x in c["labels"] if x not in gone]
            mode = q.get("collectionSort") or q.get("prefs[collectionSort]")
            if mode:
                c["mode"] = int(mode)
            c["labels"] += [v for k, v in q.items() if re.fullmatch(r"label\[\d+\]\.tag\.tag", k) and v not in c["labels"]]
        return 200, self._wrap("", 0)
