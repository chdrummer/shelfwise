"""Shelfwise web app: API + static UI."""
from __future__ import annotations

import base64
from contextlib import asynccontextmanager
import logging
import secrets
import threading
import time
from pathlib import Path
from typing import Optional

from apscheduler.schedulers.background import BackgroundScheduler
import httpx
import requests
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .sources import external
from .sources import imdb as imdb_source

from . import schedule as schedule_mod
from . import batch, changes, config, db, home_screen, kometa_import, notify, originals, plex_auth, poster_service, posters, rules, seasons, starter_packs
from .backend import Backend
from .demo_backend import DemoBackend
from .media import FILTER_KEYS, SORTS
from .sources.external import TMDB_LISTS, TRAKT_CHARTS, TRAKT_PERSONAL

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("shelfwise")
from . import logs as log_files  # noqa: E402  (after basicConfig, so the file log joins it)
log_files.setup()

STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(_app):
    startup()
    yield
    shutdown()


app = FastAPI(title=config.APP_NAME, version=config.VERSION, docs_url="/api/docs", redoc_url=None,
              lifespan=lifespan)

# ---------------------------------------------------------------------------
# Backend management
# ---------------------------------------------------------------------------
_backend: Optional[Backend] = None
_backend_lock = threading.Lock()
_backend_error: Optional[str] = None
_connect_lock = threading.Lock()  # one try at a time; the rest use its answer
_connect_failed = 0.0             # when connecting last failed (0: it hasn't)
_connect_again = 10               # seconds before looking again
_connection_no = 0                # goes up when someone connects or disconnects


def _connect_from_settings() -> Optional[Backend]:
    global _backend_error
    conn = db.get_setting("connection")
    if not conn:
        if config.DEMO:
            return DemoBackend()
        return None
    if conn.get("mode") == "demo":
        return DemoBackend()
    from .plex_backend import PlexBackend
    try:
        b = PlexBackend(conn["url"], conn["token"])
        _backend_error = None
        return b
    except Exception as e:
        from plexapi.exceptions import Unauthorized
        _backend_error = (f"Plex at {conn.get('url')} doesn't accept the saved sign-in any more. Sign in again."
                          if isinstance(e, Unauthorized) else
                          f"Couldn't reach Plex at {conn.get('url')}. Check that it's running.")
        log.warning("%s (%s)", _backend_error, e.__class__.__name__)
        return None


def backend(required: bool = True, wait: bool = False) -> Optional[Backend]:
    """The connection to Plex. If the last try failed, pages get that answer right away while another
    try runs in the background. wait: try now instead (for scheduled builds)."""
    b = _backend
    if b is None:
        if wait or not _connect_failed:
            b = _connect()
        elif time.time() - _connect_failed >= _connect_again and not _connect_lock.locked():
            threading.Thread(target=_connect, kwargs={"warm": True}, daemon=True).start()
    if b is None and required:
        raise HTTPException(409, _backend_error or "Not connected to Plex yet.")
    return b


def _connect(warm: bool = False) -> Optional[Backend]:
    global _backend, _connect_failed
    asked = time.time()
    with _connect_lock:
        if _backend is not None or _connect_failed > asked:  # settled while waiting for the lock
            return _backend
        no = _connection_no
        b = _connect_from_settings()
        with _backend_lock:
            if no != _connection_no:  # someone signed in or disconnected in the meantime
                return _backend
            _backend = b
            _connect_failed = time.time() if b is None and _backend_error else 0.0
    if b is not None and warm:
        log.info("Connected to Plex")
        b.warm(hidden_libraries())
    return b


def set_backend(b: Optional[Backend]):
    global _backend, _backend_error, _connect_failed, _connection_no
    with _backend_lock:
        _backend, _backend_error, _connect_failed = b, None, 0.0
        _connection_no += 1


# ---------------------------------------------------------------------------
# Optional password
# ---------------------------------------------------------------------------
@app.middleware("http")
async def basic_auth(request: Request, call_next):
    # The webhook URL carries its own secret, so Radarr/Sonarr don't need the UI password.
    if config.AUTH_PASSWORD and request.url.path != "/healthz" and not request.url.path.startswith("/api/webhook/"):
        header = request.headers.get("authorization", "")
        ok = False
        if header.lower().startswith("basic "):
            try:
                _, _, pw = base64.b64decode(header[6:]).decode().partition(":")
                ok = secrets.compare_digest(pw, config.AUTH_PASSWORD)
            except Exception:
                ok = False
        if not ok:
            return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="Shelfwise"'})
    return await call_next(request)


# ---------------------------------------------------------------------------
# Other websites
# ---------------------------------------------------------------------------
def from_another_site(request: Request) -> bool:
    """A change sent by a page that isn't Shelfwise. Browsers let any website send requests to addresses in
    your network, with your saved password. They don't let it add headers of its own though, so our pages
    add one. Scripts and other apps don't send what browsers do (Origin, Sec-Fetch-Site), and still work."""
    if request.method in ("GET", "HEAD", "OPTIONS") or request.url.path.startswith("/api/webhook/"):
        return False
    h = request.headers
    if h.get("x-shelfwise"):
        return False
    if h.get("sec-fetch-site"):
        return h["sec-fetch-site"] not in ("same-origin", "none")
    origin = h.get("origin")
    return bool(origin) and origin.partition("://")[2].lower() != h.get("host", "").lower()


@app.middleware("http")
async def only_our_pages(request: Request, call_next):
    if from_another_site(request):
        log.warning("Blocked a request to %s from another website (%s)", request.url.path,
                    request.headers.get("origin", "unknown")[:200])
        return JSONResponse({"detail": "Shelfwise only takes changes from its own pages. Reload the page and try again."},
                            status_code=403)
    return await call_next(request)


@app.exception_handler(requests.RequestException)
async def plex_error(request: Request, exc: requests.RequestException):
    from .plex_backend import error_text
    log.warning("%s: %s", request.url.path, log_files.clean(f"{exc.__class__.__name__}: {exc}")[:300])
    return JSONResponse({"detail": error_text(exc)}, status_code=503)


@app.exception_handler(rules.RuleError)
async def rule_error(_, exc: rules.RuleError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


# ---------------------------------------------------------------------------
# Status & setup
# ---------------------------------------------------------------------------
@app.get("/healthz")
def healthz():
    return {"ok": True}


def _arr_ok(service: str) -> bool:
    from . import arr
    return arr.configured(service)


@app.get("/api/status")
def status():
    b = backend(required=False)
    conn = db.get_setting("connection") or {}
    name = None
    if b is not None:
        try:
            name = b.server_name()
        except Exception as e:
            name = None
            log.warning("Server name failed: %s", e)
    return {
        "version": config.VERSION,
        "app_name": config.APP_NAME,
        "label": config.MANAGED_LABEL,
        "connected": b is not None,
        "demo": bool(b and b.demo),
        "server_name": name,
        "server_url": conn.get("url"),
        "error": _backend_error if b is None and conn else None,
        "has_tmdb": bool(db.get_setting("tmdb_key")),
        "has_trakt": bool(db.get_setting("trakt_client_id")),
        "trakt_user": (db.get_setting("trakt_auth") or {}).get("user") or (
            "you" if (db.get_setting("trakt_auth") or {}).get("access_token") else None),
        "has_mdblist": bool(db.get_setting("mdblist_key")),
        "has_radarr": _arr_ok("radarr"),
        "has_sonarr": _arr_ok("sonarr"),
        "collections": len(db.list_collections()),
    }


@app.get("/api/meta")
def meta():
    return {
        "sorts": SORTS,
        "schedules": {"daily": "Every day", "6h": "Every 6 hours", "weekly": "Every week",
                      "manual": "Only when I click Build"},
        "tmdb_lists": {k: v[0] for k, v in TMDB_LISTS.items()} | {
            "list": "A TMDB list (by link or ID)", "collection": "A TMDB collection (e.g. a franchise)",
            "keyword": "Movies with a TMDB keyword",
            "discover": "TMDB search (genres, keywords, years, rating…)"},
        "tmdb_genres": ["Action", "Adventure", "Animation", "Biography", "Comedy", "Crime", "Documentary", "Drama",
                        "Family", "Fantasy", "History", "Horror", "Music", "Musical", "Mystery", "Romance",
                        "Science Fiction", "Sport", "Thriller", "War", "Western"],
        "trakt_charts": TRAKT_CHARTS,
        "trakt_personal": TRAKT_PERSONAL,
        "imdb_charts": {k: v[0] for k, v in imdb_source.CHARTS.items()},
        "imdb_awards": {k: v[0] for k, v in imdb_source.EVENTS.items()},
        "filter_keys": FILTER_KEYS,
        "season_presets": seasons.PRESETS,
        "season_outside": seasons.OUTSIDE,
        "poster_styles": posters.STYLES,
        "poster_fonts": {k: v[2] for k, v in posters.FONTS.items()},
        "poster_palette": posters.PALETTE,
    }


@app.post("/api/auth/plex/start")
def plex_start(body: dict = Body(default={})):
    try:
        return plex_auth.start_pin(body.get("forward_url"))
    except Exception as e:
        raise HTTPException(502, f"Couldn't reach plex.tv: {e.__class__.__name__}")


_pending_servers: dict = {}


@app.get("/api/auth/plex/poll")
def plex_poll(pin_id: int):
    try:
        token = plex_auth.check_pin(pin_id)
    except Exception as e:
        raise HTTPException(502, f"Couldn't reach plex.tv: {e.__class__.__name__}")
    if not token:
        return {"status": "waiting"}
    servers = plex_auth.discover_servers(token)
    _pending_servers.clear()
    for s in servers:
        _pending_servers[s["id"]] = s
    public = [{"id": s["id"], "name": s["name"], "owned": s["owned"], "reachable": bool(s["url"]),
               "url": s["url"]} for s in servers]
    # One reachable server we own: connect straight away.
    reachable = [s for s in servers if s["url"]]
    if len(reachable) == 1:
        _save_connection(reachable[0]["url"], reachable[0]["token"])
        return {"status": "connected", "servers": public}
    return {"status": "choose", "servers": public}


def _save_connection(url: str, token: str):
    from .plex_backend import PlexBackend
    try:
        b = PlexBackend(url, token)
        b.libraries()
    except Exception as e:
        raise HTTPException(400, f"Couldn't connect to Plex at {url}: {log_files.clean(f'{e.__class__.__name__}: {e}')}")
    db.set_setting("connection", {"mode": "plex", "url": url, "token": token})
    set_backend(b)
    b.warm(hidden_libraries())


@app.post("/api/auth/plex/select")
def plex_select(body: dict = Body(...)):
    s = _pending_servers.get(body.get("id"))
    if not s:
        raise HTTPException(400, "Sign in again: that server list has expired.")
    url = body.get("url") or s["url"]
    if not url:
        raise HTTPException(400, "Shelfwise can't reach that server. Enter its address manually.")
    _save_connection(url, s["token"])
    return {"ok": True}


@app.post("/api/setup/manual")
def setup_manual(body: dict = Body(...)):
    url = str(body.get("url") or "").strip()
    token = str(body.get("token") or "").strip()
    if not url or not token:
        raise HTTPException(400, "Enter both the Plex address and token.")
    if not url.startswith("http"):
        url = "http://" + url
    _save_connection(url, token)
    return {"ok": True}


@app.post("/api/setup/demo")
def setup_demo():
    db.set_setting("connection", {"mode": "demo"})
    set_backend(DemoBackend())
    return {"ok": True}


@app.post("/api/disconnect")
def disconnect():
    db.set_setting("connection", None)
    set_backend(None)
    return {"ok": True}


@app.get("/api/settings")
def get_settings():
    def mask(v):
        return (v[:4] + "…" + v[-4:]) if v and len(v) > 10 else ("set" if v else "")
    return {"tmdb_key": mask(db.get_setting("tmdb_key", "")),
            "trakt_client_id": mask(db.get_setting("trakt_client_id", "")),
            "trakt_client_secret": mask(db.get_setting("trakt_client_secret", "")),
            "mdblist_key": mask(db.get_setting("mdblist_key", "")),
            "watch_region": db.get_setting("watch_region") or "US",
            "default_poster": rules.default_poster(),
            "default_poster_set": bool(db.get_setting("default_poster")),
            "schedule": schedule_mod.describe()}


@app.post("/api/settings")
def save_settings(body: dict = Body(...)):
    for k in ("tmdb_key", "trakt_client_id", "trakt_client_secret", "mdblist_key"):
        if k in body:
            v = str(body[k] or "").strip()
            if "…" in v:
                continue  # unchanged masked value
            db.set_setting(k, v or None)
    if body.get("watch_region"):
        db.set_setting("watch_region", str(body["watch_region"]).upper()[:2])
    if isinstance(body.get("schedule"), dict):
        schedule_mod.save(body["schedule"])
    if isinstance(body.get("default_poster"), dict):
        import json
        db.set_setting("default_poster", json.dumps(rules.clean_default_poster(body["default_poster"])))
    return get_settings()


@app.post("/api/settings/test")
def test_settings(body: dict = Body(...)):
    """Check a TMDB key or Trakt Client ID. Uses the typed value, or the saved one if unchanged."""
    from .sources import external
    service = body.get("service")
    settings_key = {"tmdb": "tmdb_key", "trakt": "trakt_client_id", "mdblist": "mdblist_key"}
    if service not in settings_key:
        raise HTTPException(400, "Unknown service.")
    setting = settings_key[service]
    key = str(body.get("key") or "").strip()
    if not key or "…" in key:
        key = db.get_setting(setting, "")
    try:
        return {"ok": True, "message": external.test_service(service, key)}
    except external.SourceError as e:
        return {"ok": False, "message": str(e)}


@app.get("/api/notifications")
def get_notifications():
    return notify.describe()


@app.post("/api/notifications")
def save_notifications(body: dict = Body(...)):
    """{"url": a Discord webhook link ("" turns it off), "on": {"problems": true, …}}"""
    url = body.get("url")
    try:
        notify.save(None if url is None or "…" in str(url) else str(url), body.get("on"))
    except notify.NotifyError as e:
        raise HTTPException(400, str(e))
    return notify.describe()


@app.post("/api/notifications/test")
def test_notifications(body: dict = Body(default={})):
    url = str(body.get("url") or "")
    try:
        return {"ok": True, "message": notify.test("" if "…" in url else url)}
    except notify.NotifyError as e:
        return {"ok": False, "message": str(e)}


@app.get("/api/logs")
def download_logs():
    """The saved log (about 5 MB at most), with keys and tokens blanked out."""
    name = time.strftime("shelfwise-log-%Y-%m-%d.txt")
    return Response(log_files.bundle(), media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ---------------------------------------------------------------------------
# Backup & restore
# ---------------------------------------------------------------------------
@app.get("/api/backup")
def get_backup(keys: bool = False):
    from . import backup
    data = backup.export(backend(required=False), include_secrets=keys)
    return JSONResponse(data, headers={"Content-Disposition": f'attachment; filename="{backup.filename()}"'})


@app.post("/api/restore")
def post_restore(body: dict = Body(...)):
    from . import backup
    try:
        return backup.restore(body.get("data"), backend(required=False), mode=body.get("mode", "merge"),
                              with_settings=bool(body.get("settings", True)))
    except backup.BackupError as e:
        raise HTTPException(400, str(e))


@app.get("/api/backups")
def list_backups():
    from . import backup
    return {"files": backup.list_folder(), "auto": backup.auto_settings(), "folder": str(backup.folder())}


@app.post("/api/backups")
def save_backup():
    from . import backup
    return backup.save_to_folder(backend(required=False))


@app.post("/api/backups/auto")
def set_auto_backup(body: dict = Body(...)):
    from . import backup
    return backup.set_auto(body)


@app.get("/api/backups/{name}")
def download_saved_backup(name: str):
    from . import backup
    try:
        path = backup.folder_file(name)
    except backup.BackupError as e:
        raise HTTPException(404, str(e))
    return FileResponse(path, media_type="application/json", filename=name)


@app.post("/api/backups/{name}/restore")
def restore_saved_backup(name: str, body: dict = Body(default={})):
    from . import backup
    try:
        data = backup.read_folder_file(name)
        return backup.restore(data, backend(required=False), mode=body.get("mode", "merge"),
                              with_settings=bool(body.get("settings", True)))
    except backup.BackupError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/backups/{name}")
def delete_saved_backup(name: str):
    from . import backup
    try:
        backup.folder_file(name).unlink()
    except backup.BackupError as e:
        raise HTTPException(404, str(e))
    return {"ok": True}


# ---------------------------------------------------------------------------
# Automatic franchise collections
# ---------------------------------------------------------------------------
@app.get("/api/franchises/job")
def franchise_job():
    from . import franchises
    return franchises.job()


@app.get("/api/franchises/{lib_key}")
def franchise_info(lib_key: str):
    from . import franchises
    b = backend()
    lib = b.library(lib_key)
    if lib is None:
        raise HTTPException(404, "No such library.")
    made = [c for c in db.list_collections()
            if str(c["rule"].get("library")) == lib_key and (c["rule"].get("auto") or {}).get("kind") == "franchise"]
    return {"settings": franchises.settings(lib_key), "library": {"key": lib.key, "title": lib.title, "type": lib.type},
            "made": len(made), "job": franchises.job(), "has_tmdb": bool(db.get_setting("tmdb_key")) or b.demo}


@app.post("/api/franchises/{lib_key}/settings")
def franchise_settings(lib_key: str, body: dict = Body(...)):
    from . import franchises
    return franchises.save_settings(lib_key, body)


@app.post("/api/franchises/{lib_key}/scan")
def franchise_scan(lib_key: str, body: dict = Body(default={})):
    from . import franchises
    b = backend()
    lib = b.library(lib_key)
    if lib is None or lib.type != "movie":
        raise HTTPException(400, "Franchise collections are for movie libraries.")
    if not (db.get_setting("tmdb_key") or b.demo):
        raise HTTPException(400, "Franchise collections need a TMDB API key (Settings → List services).")
    return franchises.start_job(b, lib_key, do_apply=bool(body.get("apply", False)),
                                take_over=bool(body.get("take_over")))


@app.post("/api/franchises/{lib_key}/include/{fid}")
def franchise_include(lib_key: str, fid: str):
    from . import franchises
    franchises.unexclude(lib_key, fid)
    return franchises.settings(lib_key)


# ---------------------------------------------------------------------------
# What's new after an update
# ---------------------------------------------------------------------------
@app.get("/api/whatsnew")
def whatsnew_get(all: bool = False):
    from . import whatsnew
    return whatsnew.recent() if all else whatsnew.pending()


@app.post("/api/whatsnew/seen")
def whatsnew_seen():
    from . import whatsnew
    whatsnew.mark_seen()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Radarr / Sonarr import webhooks
# ---------------------------------------------------------------------------
@app.post("/api/webhook/{token}")
async def webhook(token: str, request: Request):
    from . import webhooks
    if not webhooks.check(token):
        raise HTTPException(404, "Not found")
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(400, "Expected JSON from Radarr or Sonarr.")
    return webhooks.receive(payload)


@app.get("/api/webhooks")
def webhook_info():
    from . import webhooks
    return {"path": f"/api/webhook/{webhooks.token()}", "history": webhooks.history(),
            "pending": webhooks.pending()}


@app.post("/api/webhooks/token")
def webhook_new_token():
    from . import webhooks
    webhooks.new_token()
    return webhook_info()


# ---------------------------------------------------------------------------
# Trakt sign-in
# ---------------------------------------------------------------------------
@app.get("/api/trakt/auth")
def trakt_auth_status():
    from .sources import trakt_auth
    return trakt_auth.status()


@app.post("/api/trakt/auth/start")
def trakt_auth_start():
    from .sources import trakt_auth
    try:
        return trakt_auth.start()
    except trakt_auth.TraktAuthError as e:
        raise HTTPException(400, str(e))


@app.post("/api/trakt/auth/poll")
def trakt_auth_poll():
    from .sources import trakt_auth
    try:
        return trakt_auth.poll()
    except trakt_auth.TraktAuthError as e:
        raise HTTPException(400, str(e))


@app.post("/api/trakt/auth/signout")
def trakt_auth_signout():
    from .sources import trakt_auth
    trakt_auth.sign_out()
    return trakt_auth.status()


@app.get("/api/trakt/lists")
def trakt_lists():
    from .sources import external
    b = backend(required=False)
    if b is not None and b.demo:
        return [{"name": "Weekend picks", "slug": "weekend-picks", "items": 42, "privacy": "private"},
                {"name": "Comfort movies", "slug": "comfort-movies", "items": 18, "privacy": "public"},
                {"name": "Watch with the kids", "slug": "watch-with-the-kids", "items": 31, "privacy": "public"}]
    try:
        return external.trakt_my_lists(db.get_setting("trakt_client_id", ""))
    except external.SourceError as e:
        raise HTTPException(400, str(e))


@app.get("/api/arr/settings")
def arr_settings():
    from . import arr
    return {s: arr.public_settings(s) for s in arr.SERVICES} | {
        "sonarr_monitor": arr.SONARR_MONITOR, "radarr_availability": arr.RADARR_AVAILABILITY}


@app.post("/api/arr/settings")
def arr_save(body: dict = Body(...)):
    from . import arr
    service = body.get("service")
    if service not in arr.SERVICES:
        raise HTTPException(400, "Unknown service.")
    return arr.save_settings(service, body.get("values") or {})


@app.post("/api/arr/forget")
def arr_forget(body: dict = Body(...)):
    """Forget which titles were sent, so ones deleted from Radarr/Sonarr can be sent again."""
    from . import arr, arr_memory
    service = body.get("service")
    if service not in arr.SERVICES:
        raise HTTPException(400, "Unknown service.")
    arr_memory.forget(service)
    return arr.public_settings(service)


@app.post("/api/arr/test")
def arr_test(body: dict = Body(...)):
    from . import arr
    service = body.get("service")
    if service not in arr.SERVICES:
        raise HTTPException(400, "Unknown service.")
    try:
        return arr.test(service, body.get("url", ""), body.get("api_key", ""))
    except arr.ArrError as e:
        return {"ok": False, "message": str(e)}


@app.post("/api/arr/send")
def arr_send(body: dict = Body(...)):
    """Send a collection's missing titles to Radarr/Sonarr now (the editor's preview button)."""
    from . import arr
    rule = rules.normalize(body.get("rule") or {})
    b = backend()
    lib = b.library(rule["library"])
    res = rules.resolve_cached(rule, b, rules.settings_dict())
    rows = res.missing
    only = body.get("only")
    if only:
        want = {str(x) for x in only}
        rows = [r for r in rows if str(r.get("tmdb") or r.get("imdb") or r.get("tvdb")) in want]
    if not rows:
        raise HTTPException(400, "This collection has no missing titles to send.")
    opts = {**rule["arr"], "max": int(body.get("max") or len(rows)), "resend": bool(body.get("resend"))}
    try:
        out = arr.add_missing(lib.type if lib else "movie", rows, opts)
    except arr.ArrError as e:
        raise HTTPException(400, str(e))
    return {**out, "message": arr.summary(out)}


@app.get("/api/mdblist/lists")
def mdblist_lists(q: str = ""):
    """Your MDBList lists, or a search of public ones, for the editor's picker."""
    from .sources import external
    key = db.get_setting("mdblist_key", "")
    b = backend(required=False)
    if not key and b is not None and b.demo:  # let the picker be tried in demo mode
        sample = [("Top Watched Movies of the Week", "garycrawfordgc", "top-watched-movies-of-the-week", 25, "movie"),
                  ("Latest TV Shows", "garycrawfordgc", "latest-tv-shows", 100, "show"),
                  ("Halloween Classics", "demo", "halloween-classics", 64, "movie"),
                  ("Cozy Christmas", "demo", "cozy-christmas", 48, "movie"),
                  ("Netflix: Top 10", "demo", "netflix-top-10", 20, "mixed")]
        rows = [{"id": i + 1, "name": n, "user": u, "slug": sl, "url": f"https://mdblist.com/lists/{u}/{sl}",
                 "items": c, "mediatype": mt, "dynamic": True, "likes": None} for i, (n, u, sl, c, mt) in enumerate(sample)]
        return [r for r in rows if q.lower() in r["name"].lower()] if q else rows[2:]
    try:
        return external.mdblist_lists(key, q.strip())
    except external.SourceError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, f"Couldn't reach MDBList ({e.__class__.__name__}).")


# ---------------------------------------------------------------------------
# Libraries
# ---------------------------------------------------------------------------
def hidden_libraries() -> set:
    return {str(k) for k in (db.get_setting("hidden_libraries") or [])}


def visible_libraries(b: Backend) -> list:
    hidden = hidden_libraries()
    return [l for l in b.libraries() if str(l.key) not in hidden]


@app.post("/api/libraries/refresh")
def refresh_libraries():
    """Read every library again in full (catches anything the quick checks miss)."""
    b = backend()
    out = []
    for lib in visible_libraries(b):
        b.invalidate(lib.key)
        out.append({"key": lib.key, "title": lib.title, "items": len(b.all_items(lib.key, fresh=True))})
    return out


@app.get("/api/libraries")
def libraries(all: bool = False):
    """Libraries shown in the app. With all=true: every movie/TV library, for the picker in Settings."""
    b = backend()
    if not all:
        return [l.to_dict() for l in visible_libraries(b)]
    hidden = hidden_libraries()
    counts: dict = {}
    for c in db.list_collections():
        counts[c["rule"]["library"]] = counts.get(c["rule"]["library"], 0) + 1
    return [{**l.to_dict(), "hidden": str(l.key) in hidden, "collections": counts.get(str(l.key), 0)}
            for l in b.libraries()]


@app.post("/api/libraries/visibility")
def set_library_visibility(body: dict = Body(...)):
    b = backend()
    keys = {str(l.key) for l in b.libraries()}
    hidden = sorted({str(k) for k in body.get("hidden", [])} & keys)
    if keys and len(hidden) == len(keys):
        raise HTTPException(400, "Keep at least one library.")
    db.set_setting("hidden_libraries", hidden)
    return {"hidden": hidden}


@app.get("/api/libraries/{lib_key}/options")
def library_options(lib_key: str, fresh: bool = False):
    b = backend()
    if b.library(lib_key) is None:
        raise HTTPException(404, "Library not found.")
    if fresh:
        b.invalidate(lib_key)
        b.all_items(lib_key, fresh=True)
    return b.options(lib_key)


@app.get("/api/libraries/{lib_key}/plex-collections")
def library_collections(lib_key: str):
    return backend().plex_collections(lib_key)


@app.get("/api/libraries/{lib_key}/search")
def library_search(lib_key: str, q: str = ""):
    q = q.strip().lower()
    items = [i for i in backend().all_items(lib_key) if q in i.title.lower()] if q else []
    return [i.card() for i in items[:40]]


@app.get("/api/image")
def image(path: str):
    if not (path.startswith("/library/") or path.startswith("/demo/")):
        raise HTTPException(400, "Bad image path.")
    try:
        data, ctype = backend().image(path)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(404, "Image not available.")
    return Response(data, media_type=ctype, headers={"Cache-Control": "public, max-age=86400"})


# ---------------------------------------------------------------------------
# Collections
# ---------------------------------------------------------------------------
@app.get("/api/collections")
def list_collections():
    saved, changed = originals.saved_ids(), db.last_changes()
    return [{**row, "original": row["id"] in saved, "change": changed.get(row["id"])} for row in db.list_collections()]


@app.get("/api/changes")
def what_changed():
    """The last builds, with what they changed in each collection."""
    return {"rounds": changes.rounds()}


@app.get("/api/collections/{cid}/changes")
def collection_changes(cid: int):
    """What the last builds added to a collection and took out."""
    return {"changes": changes.for_collection(cid, backend(required=False))}


@app.post("/api/in-plex")
def already_in_plex(body: dict = Body(...)):
    """Which of these (rules, or ids) have the name of a collection in Plex that Shelfwise didn't make."""
    wanted = [r for r in body.get("rules") or [] if isinstance(r, dict) and r.get("library") and r.get("name")]
    wanted += [row["rule"] for row in (db.get_collection(i) for i in _ids(body.get("ids"))) if row]
    return {"collections": originals.find(wanted, backend())}


@app.post("/api/collections/{cid}/put-back")
def put_back_original(cid: int):
    return rules.put_back(cid, backend())


def _with_default_poster(r: dict) -> dict:
    """Collections sent without a poster (Kometa import, the API) start with the default look."""
    if isinstance(r, dict) and not (r.get("poster") or {}).get("style"):
        r = {**r, "poster": rules.default_poster()}
    return r


def _check_name(rule: dict, cid: Optional[int] = None):
    """Two collections with one name would fight over the same one in Plex."""
    if any(originals.spot(c["rule"]) == originals.spot(rule) for c in db.list_collections() if c["id"] != cid):
        raise HTTPException(400, f"You already have a collection called “{rule['name']}” in this library.")


def _build_saved(cid: int) -> dict:
    """Build a collection that was just saved. If that fails, say that saving worked."""
    try:
        res = rules.run_one(cid, backend())
    except HTTPException as e:  # not connected: note it like any failed build, so it's tried again
        res = {"status": "error", "message": str(e.detail)}
        db.record_run(cid, "error", res["message"])
    if res.get("status") == "error":
        rule = db.get_collection(cid)["rule"]
        alone = rule["enabled"] and rule["schedule"] != "manual" and not rule.get("draft")
        res["message"] = (f"Saved, but not built yet. {res['message'].rstrip('.')}. "
                          + ("Shelfwise will try again by itself." if alone else "Build it again later."))
    return res


@app.post("/api/collections")
def create_collection(body: dict = Body(...)):
    rule = rules.normalize(_with_default_poster(body.get("rule", body)))
    _check_name(rule)
    row = db.add_collection(rule)
    b = backend(required=False)
    moves = rules.place_new_last(rule["library"], [row["id"]])
    if b is not None:
        rules.push_sort_titles(moves, b)
    if body.get("build"):
        row["result"] = _build_saved(row["id"])
    return db.get_collection(row["id"]) | ({"result": row["result"]} if "result" in row else {})


@app.post("/api/collections/bulk")
def create_bulk(body: dict = Body(...)):
    """Add several collections. With build, builds them too: background=true returns right away (poll /api/job)."""
    b = backend(required=bool(body.get("build")))  # before saving anything, so an error leaves nothing half done
    created, skipped = [], []
    have = {(c["rule"]["library"], c["rule"]["name"].lower()) for c in db.list_collections()}
    for r in body.get("rules", []):
        try:
            rule = rules.normalize(_with_default_poster(r))
        except rules.RuleError as e:
            skipped.append({"name": r.get("name"), "reason": str(e)})
            continue
        if (rule["library"], rule["name"].lower()) in have:
            skipped.append({"name": rule["name"], "reason": "already exists"})
            continue
        have.add((rule["library"], rule["name"].lower()))
        created.append(db.add_collection(rule))
    results, job = [], None
    for lib in {row["rule"]["library"] for row in created}:
        moves = rules.place_new_last(lib, [row["id"] for row in created if row["rule"]["library"] == lib])
        if b is not None:
            rules.push_sort_titles(moves, b)
    if body.get("build"):
        ids = [row["id"] for row in created]
        if body.get("background"):
            job = batch.start(ids, b)
        else:
            results = [{"id": cid, **res} for cid, res in zip(ids, rules.run_many(ids, b))]
    return {"created": len(created), "skipped": skipped, "results": results, "job": job,
            "collections": [{"id": row["id"], "name": row["rule"]["name"]} for row in created]}


@app.get("/api/collections/{cid}")
def get_collection(cid: int):
    row = db.get_collection(cid)
    if not row:
        raise HTTPException(404, "Not found.")
    return row


@app.put("/api/collections/{cid}")
def update_collection(cid: int, body: dict = Body(...)):
    old = db.get_collection(cid)
    if not old:
        raise HTTPException(404, "Not found.")
    rule = rules.normalize(body.get("rule", body))
    renamed = old["rule"]["name"] != rule["name"] or old["rule"]["library"] != rule["library"]
    if renamed:
        _check_name(rule, cid)
    row = db.update_collection(cid, rule)
    note = None
    if renamed and old["rule"]["library"] == rule["library"]:
        home_screen.renamed(rule["library"], old["rule"]["name"], rule["name"])
    if renamed and body.get("remove_old"):
        try:
            if not originals.someone_elses(old["rule"], backend()):
                backend().delete_collection(old["rule"]["library"], old["rule"]["name"])
        except Exception as e:
            log.warning("Couldn't remove renamed collection: %s", e)
            note = f"The old “{old['rule']['name']}” couldn't be removed, so it's still in Plex. Delete it there."
    if body.get("build"):
        row["result"] = _build_saved(cid)
    return {**row, "note": note} if note else row


@app.post("/api/collections/selected")
def change_selected(body: dict = Body(...)):
    """One action for several collections: build, schedule, pause, resume or delete.

    Only the setting in question changes. One that fails doesn't stop the others."""
    action = body.get("action")
    rows = [r for r in (db.get_collection(i) for i in dict.fromkeys(_ids(body.get("ids")))) if r]
    if not rows:
        raise HTTPException(400, "Pick at least one collection.")
    if action == "build":
        b = backend()
        if body.get("take_over"):
            originals.allow([r["id"] for r in rows])
        return {"changed": len(rows), "failed": [], "job": batch.start([r["id"] for r in rows], b)}
    if action == "delete":
        failed = []
        if body.get("remove_from_plex"):
            backend()  # stops here, before deleting anything, if Plex isn't connected
        for r in rows:
            try:
                delete_collection(r["id"], remove_from_plex=bool(body.get("remove_from_plex")) and not r["rule"].get("draft"))
            except Exception as e:
                log.warning("Couldn't delete %s: %s", r["rule"]["name"], e)
                failed.append(r["rule"]["name"])
        return {"changed": len(rows) - len(failed), "failed": failed}
    if action == "schedule" and body.get("schedule") in rules.SCHEDULES:
        change = {"schedule": body["schedule"]}
    elif action in ("pause", "resume"):
        change = {"enabled": action == "resume"}
    else:
        raise HTTPException(400, "Unknown action.")
    for r in rows:
        db.update_collection(r["id"], {**r["rule"], **change})
    return {"changed": len(rows), "failed": []}


def _ids(v) -> list[int]:
    return [int(i) for i in (v if isinstance(v, list) else []) if str(i).isdigit()]


@app.delete("/api/collections/{cid}")
def delete_collection(cid: int, remove_from_plex: bool = False):
    row = db.get_collection(cid)
    if not row:
        raise HTTPException(404, "Not found.")
    removed = False
    if remove_from_plex and not originals.someone_elses(row["rule"], backend()):
        removed = backend().delete_collection(row["rule"]["library"], row["rule"]["name"])
    db.delete_collection(cid)
    poster_service.forget(cid)
    originals.forget(cid)
    from . import franchises
    franchises.forgot(row["rule"])
    return {"ok": True, "removed_from_plex": removed}


_thumb_memo: dict = {}


@app.get("/api/collections/{cid}/poster")
def collection_poster(cid: int):
    """The poster shown on the Collections page: ours if we made one, else Plex's."""
    row = db.get_collection(cid)
    if not row:
        raise HTTPException(404, "Not found.")
    cached = poster_service.cache_path(cid)
    if cached.exists():
        return FileResponse(cached, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})
    if row["rule"].get("draft"):
        raise HTTPException(404, "No poster yet.")
    try:
        memo = _thumb_memo.get(cid)
        if memo and time.time() - memo[0] < 600:
            thumb = memo[1]
        else:
            thumb = backend().collection_thumb(row["rule"]["library"], row["rule"]["name"])
            _thumb_memo[cid] = (time.time(), thumb)
        if thumb:
            data, ctype = backend().image(thumb, 400)
            return Response(data, media_type=ctype, headers={"Cache-Control": "max-age=300"})
    except HTTPException:
        raise
    except Exception as e:
        log.debug("collection poster failed: %s", e)
    raise HTTPException(404, "No poster yet.")


@app.post("/api/collections/{cid}/run")
def run_one(cid: int, take_over: bool = False):
    b = backend()
    if take_over:
        originals.allow([cid])
    return rules.run_one(cid, b)


@app.post("/api/libraries/{lib_key}/order")
def set_order(lib_key: str, body: dict = Body(...)):
    """Save the order of managed collections by giving each a numbered sort title."""
    ids = [int(i) for i in body.get("ids", [])]
    rows = {c["id"]: c for c in db.list_collections() if c["rule"]["library"] == str(lib_key)}
    unknown = [i for i in ids if i not in rows]
    if unknown:
        raise HTTPException(400, "Some of those collections no longer exist. Reload and try again.")
    b = backend()
    applied, waiting, failed = 0, 0, []
    for pos, cid in enumerate(ids, start=1):
        rule = dict(rows[cid]["rule"])
        rule["sort_title"] = rules.position_sort_title(pos, rule["name"])
        rule["position"] = pos
        db.update_collection(cid, rule)
        if rule.get("draft"):
            waiting += 1
            continue
        try:
            if b.set_sort_title(rule["library"], rule["name"], rule["sort_title"]):
                applied += 1
            else:
                waiting += 1  # not built yet; it gets the sort title on its first build
        except Exception as e:
            log.warning("Couldn't set sort title for %s: %s", rule["name"], e)
            failed.append(rule["name"])
    return {"applied": applied, "waiting": waiting, "failed": failed}


# ---------------------------------------------------------------------------
# Rows on Plex's Home screen
# ---------------------------------------------------------------------------
def _from_plex(ask):
    """Ask Plex something, with its errors in plain words."""
    from plexapi.exceptions import PlexApiException, Unauthorized

    from .plex_backend import PlexBusy, error_text
    try:
        return ask()
    except Unauthorized:
        raise HTTPException(403, "Plex only lets the server's owner change the Home screen.")
    except (PlexApiException, PlexBusy) as e:
        log.warning("Home screen: %s", log_files.clean(str(e))[:300])
        raise HTTPException(502, error_text(e))


def _one_library(b: Backend, lib_key) -> str:
    lib = next((l for l in visible_libraries(b) if str(l.key) == str(lib_key)), None)
    if lib is None:
        raise HTTPException(404, "Library not found.")
    return str(lib.key)


@app.get("/api/home")
def home_page():
    b = backend()
    return _from_plex(lambda: home_screen.page(b, visible_libraries(b)))


@app.get("/api/home/choices")
def home_choices(library: str):
    b = backend()
    return _from_plex(lambda: home_screen.choices(b, _one_library(b, library)))


@app.get("/api/home/items")
def home_items(id: str, library: str = ""):
    """Posters for one row of the preview. id=continue: Continue Watching."""
    b = backend()
    return {"thumbs": home_screen.items(b, None if id == "continue" else _one_library(b, library), id)}


@app.post("/api/home")
def save_home(body: dict = Body(...)):
    """{"libraries": [{"key", "rows": [{"id", "home", "shared"}], "removed": [id]}]}"""
    b = backend()
    wanted = [(_one_library(b, l.get("key")), [r for r in l.get("rows") or [] if r.get("id")], l.get("removed") or [])
              for l in body.get("libraries") or []]
    done = [_from_plex(lambda w=w: home_screen.save(b, *w)) for w in wanted]
    return {"changed": sum(d["changed"] for d in done), "moved": sum(d["moved"] for d in done),
            "failed": [f for d in done for f in d["failed"]], "why": next((d["why"] for d in done if d["why"]), None)}


@app.post("/api/build-drafts")
def build_drafts(body: dict = Body(default={})):
    """Build drafts in the background (an import can bring in hundreds). Poll /api/job for progress."""
    lib = str(body.get("library") or "")
    ids = [c["id"] for c in db.list_collections()
           if c["rule"].get("draft") and (not lib or c["rule"]["library"] == lib)]
    if not ids:
        raise HTTPException(400, "There are no drafts to build.")
    b = backend()
    if body.get("take_over"):
        originals.allow(ids)
    return batch.start(ids, b, drafts_only=True)


@app.get("/api/job")
def job_status():
    return batch.status()


@app.get("/api/progress")
def build_progress():
    """Running builds: {collection id: {pct, step}}."""
    from . import progress
    return progress.snapshot()


@app.get("/api/activity")
def activity():
    """What the top bar shows. Asked for often, so it doesn't read from Plex unless Plex was down."""
    from . import progress
    b = backend(required=False)
    if b is not None and _plex_away and time.time() - _plex_checked > 30:
        plex_answers(b)
    job = batch.status()
    n = {"done": job["done"], "total": job["total"]} if job["running"] else rules.round_status()
    names = []
    for cid in progress.snapshot():
        row = db.get_collection(int(cid))
        if row:
            names.append(row["rule"]["name"])
    return {"building": job["running"] or n["total"] > 0, **n, "names": names, "down": _plex_away}


@app.get("/api/update")
def update_status(again: bool = False):
    """Whether this is the newest Shelfwise on GitHub. again=true: look now instead of using the last answer."""
    from . import updates
    return updates.check(again)


@app.get("/api/server")
def server_details():
    """The panel under the server's name in the top bar."""
    from . import schedule
    b = backend()
    up = plex_answers(b)
    sizes = b.library_sizes()
    rows = [r for r in db.list_collections() if not r["rule"].get("draft")]
    built = [r for r in rows if r["last_run"]]
    plans = {r["rule"].get("schedule", "daily") for r in rows if r["rule"].get("enabled", True)}
    coming = [t for t in (schedule.next_slot(p) for p in plans) if t]
    rounds = [r for i, r in enumerate(changes.rounds()) if r["collections"] or not i]
    return {"up": up, "sizes": sizes, "last_build": max((r["last_run"] for r in built), default=None),
            "problems": sum(r["last_status"] == "error" for r in built),
            "changed": len(rounds[0]["collections"]) if rounds else 0, "rounds": len(rounds),
            "next_build": min(coming, default=None), "time_zone": schedule.zone_name()}


@app.post("/api/run-all")
def run_all(body: dict = Body(default={})):
    """Build every collection. background=true returns right away (poll /api/job)."""
    b = backend()
    rows = [r for r in db.list_collections() if r["rule"].get("enabled", True) and not r["rule"].get("draft")]
    if body.get("background"):
        return batch.start([r["id"] for r in rows], b)
    results = rules.run_many([r["id"] for r in rows], b)
    return [{"id": r["id"], "name": r["rule"]["name"], **res} for r, res in zip(rows, results)]


@app.post("/api/preview")
def preview(body: dict = Body(...)):
    return rules.preview(body.get("rule", body), backend(), rules.settings_dict())


@app.post("/api/poster/preview")
def poster_preview(body: dict = Body(...)):
    rule = rules.normalize(body.get("rule", body))
    if rule["poster"]["style"] == "none":
        raise HTTPException(400, "Pick a poster style first.")
    data, warnings = poster_service.render(rule, backend(), rules.settings_dict())
    headers = {"Cache-Control": "no-store"}
    if warnings:
        headers["X-Poster-Warning"] = " ".join(warnings).encode("ascii", "replace").decode()
    return Response(data, media_type="image/jpeg", headers=headers)


@app.post("/api/poster/upload")
def poster_upload(body: dict = Body(...)):
    try:
        return {"id": poster_service.save_upload(body.get("data", ""))}
    except poster_service.PosterError as e:
        raise HTTPException(400, str(e))


@app.get("/api/mediux/sets")
def mediux_sets(tmdb_collection: str):
    from .sources import mediux
    b = backend(required=False)
    if b is not None and b.demo:
        return {"sets": _demo_mediux_sets()}
    if not str(tmdb_collection).isdigit():
        raise HTTPException(400, "MediUX sets need a TMDB collection.")
    try:
        return {"sets": mediux.collection_sets(tmdb_collection)}
    except mediux.MediuxError as e:
        raise HTTPException(502, str(e))


def _demo_mediux_sets() -> list:
    import io
    from PIL import Image, ImageDraw
    out = []
    for i, (name, col) in enumerate((("NeonDreams", (220, 60, 120)), ("MinimalMike", (40, 120, 200)),
                                     ("RetroRay", (240, 170, 40)))):
        im = Image.new("RGB", (200, 300), col)
        d = ImageDraw.Draw(im)
        d.ellipse([50, 90, 150, 190], fill=(255, 255, 255))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=80)
        uri = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
        out.append({"id": 9000 + i, "title": f"Set #{9000 + i}", "creator": name, "downloads": 500 - i * 120,
                    "updated": None, "language": "xx" if i else "en", "thumb": uri, "image": uri,
                    "movie_posters": 3 + i, "url": "https://mediux.io"})
    return out


@app.post("/api/mediux/apply")
def mediux_apply(body: dict = Body(...)):
    from .sources import mediux
    set_id = body.get("set_id")
    b = backend(required=False)
    try:
        if b is not None and b.demo:
            info = next((x for x in _demo_mediux_sets() if x["id"] == int(set_id)), None)
            if not info:
                raise HTTPException(404, "No such set.")
            return {"id": poster_service.save_upload(info["image"]), "creator": info["creator"],
                    "set_id": info["id"], "url": info["url"]}
        info = mediux.set_poster(int(set_id))
        return {"id": poster_service.save_from_url(info["image"]), "creator": info["creator"],
                "set_id": int(set_id), "url": f"https://mediux.io/collection-set/{int(set_id)}"}
    except (mediux.MediuxError, poster_service.PosterError) as e:
        raise HTTPException(400, str(e))


@app.post("/api/poster/from-url")
def poster_from_url(body: dict = Body(...)):
    try:
        return {"id": poster_service.save_from_url(body.get("url", ""))}
    except poster_service.PosterError as e:
        raise HTTPException(400, str(e))


@app.post("/api/posters/apply")
def posters_apply(body: dict = Body(...)):
    """Give every built collection in a library (or just the ones in ids) the same poster style, and upload now."""
    lib = str(body.get("library") or "")
    only = set(_ids(body["ids"])) if "ids" in body else None
    style = dict(body.get("poster") or {})
    if style.get("style") not in posters.STYLES:
        raise HTTPException(400, "Pick a poster style.")
    style.pop("text", None)
    style.pop("upload_id", None)
    b = backend()
    settings = rules.settings_dict()
    done, skipped, failed = 0, 0, []
    for row in db.list_collections():
        rule = row["rule"]
        if rule["library"] != lib or (only is not None and row["id"] not in only):
            continue
        keep = {k: v for k, v in (rule.get("poster") or {}).items() if k in ("text",)}
        rule["poster"] = {**style, **keep}
        db.update_collection(row["id"], rule)
        if rule.get("draft") or style["style"] == "none":
            skipped += 1
            continue
        try:
            note = poster_service.apply(row["id"], rules.normalize(rule), b, settings, force=True)
            if note:
                done += 1
            else:
                skipped += 1
        except Exception as e:
            log.warning("Poster for %s failed: %s", rule["name"], e)
            failed.append(rule["name"])
    return {"updated": done, "skipped": skipped, "failed": failed}


@app.get("/api/runs")
def runs():
    return db.recent_runs()


# ---------------------------------------------------------------------------
# Starter packs & Kometa import
# ---------------------------------------------------------------------------
@app.get("/api/tmdb/providers")
def tmdb_providers(media: str = "movie", region: str = ""):
    """Streaming services in a country (TMDB's data comes from JustWatch)."""
    region = (region or db.get_setting("watch_region") or "US").upper()[:2]
    b = backend(required=False)
    if b is not None and b.demo:
        names = ["Netflix", "Amazon Prime Video", "Disney Plus", "HBO Max", "Hulu", "Apple TV Plus", "Paramount Plus", "Peacock Premium"]
        return {"region": region, "credit": external.JUSTWATCH_CREDIT,
                "providers": [{"id": i + 1, "name": n, "logo": None} for i, n in enumerate(names)]}
    try:
        return {"region": region, "credit": external.JUSTWATCH_CREDIT,
                "providers": external.watch_providers(db.get_setting("tmdb_key", ""), media, region)}
    except (external.SourceError, httpx.HTTPError) as e:
        raise HTTPException(400, external.friendly_error(e))


@app.get("/api/tmdb/regions")
def tmdb_regions():
    b = backend(required=False)
    if b is not None and b.demo:
        return [{"code": "CA", "name": "Canada"}, {"code": "GB", "name": "United Kingdom"}, {"code": "US", "name": "United States"}]
    try:
        return external.watch_regions(db.get_setting("tmdb_key", ""))
    except (external.SourceError, httpx.HTTPError) as e:
        raise HTTPException(400, external.friendly_error(e))


@app.get("/api/starter-packs/{lib_key}")
def get_packs(lib_key: str):
    return starter_packs.packs(backend(), lib_key, rules.settings_dict())


@app.post("/api/import/kometa")
def import_kometa(body: dict = Body(...)):
    files = body.get("files") or []
    if body.get("text"):
        files.append({"name": "pasted.yml", "content": body["text"]})
    if not files:
        raise HTTPException(400, "Paste some Kometa YAML or choose files.")
    result = kometa_import.parse_files(files)
    b = backend(required=False)
    libs = visible_libraries(b) if b else []
    by_title = {l.title.lower(): l for l in libs}
    # Turn config.yml defaults into starter-pack rules for the matching library.
    pack_rules = []
    if b:
        settings = rules.settings_dict()
        cache: dict = {}
        for p in result["packs"]:
            lib = by_title.get(p["library"].lower())
            p["library_key"] = lib.key if lib else None
            if not p["pack"] or not lib:
                continue
            if lib.key not in cache:
                cache[lib.key] = {x["id"]: x for x in starter_packs.packs(b, lib.key, settings)}
            pack = cache[lib.key].get(p["pack"])
            if pack:
                p["count"] = len(pack["rules"])
                for r in pack["rules"]:
                    pack_rules.append({**r, "draft": True, "_from": f"default: {p['default']}"})
    result["pack_rules"] = pack_rules
    result["plex_libraries"] = [l.to_dict() for l in libs]
    return result


# ---------------------------------------------------------------------------
# Static UI
# ---------------------------------------------------------------------------
app.mount("/static", StaticFiles(directory=STATIC), name="static")
app.mount("/fonts", StaticFiles(directory=Path(__file__).parent / "fonts"), name="fonts")


def _asset_version() -> str:
    import hashlib
    h = hashlib.sha1()
    for name in ("app.js", "style.css"):
        try:
            h.update((STATIC / name).read_bytes())
        except OSError:
            pass
    return h.hexdigest()[:10]


_INDEX_HTML: str | None = None


@app.get("/")
def index():
    # Stamp asset URLs with a content hash so browsers pick up new versions
    # right after the container updates, instead of serving cached JS/CSS.
    global _INDEX_HTML
    if _INDEX_HTML is None:
        v = _asset_version()
        _INDEX_HTML = ((STATIC / "index.html").read_text()
                       .replace('/static/app.js"', f'/static/app.js?v={v}"')
                       .replace('/static/style.css"', f'/static/style.css?v={v}"'))
    return Response(_INDEX_HTML, media_type="text/html", headers={"Cache-Control": "no-cache"})


# ---------------------------------------------------------------------------
# Scheduler
# ---------------------------------------------------------------------------
_scheduler: Optional[BackgroundScheduler] = None


_plex_away = False
_plex_checked = 0.0


def plex_answers(b: Backend) -> bool:
    """Check whether Plex answers, and note it when that changes."""
    global _plex_away, _plex_checked
    away = not b.reachable()
    _plex_checked = time.time()
    if away != _plex_away:
        log.info("Plex isn't answering; scheduled builds wait until it does" if away else "Plex is answering again")
        _plex_away = away
    return not away


def scheduled_tick():
    b = backend(required=False, wait=True)
    answers = False
    try:
        if b is not None:
            answers = _scheduled_work(b)
    finally:
        if b is not None or db.get_setting("connection"):  # not before Plex is set up
            try:
                notify.look(answers)
            except Exception:
                log.exception("Notifications failed")


def _scheduled_work(b: Backend) -> bool:
    """Everything that's due now. Returns whether Plex answers."""
    def done(cid, res):
        if res.get("status") != "skipped":
            log.info("Scheduled build of #%s: %s", cid, res.get("message"))
    # Leave out what's being built or waiting for it already: a new collection counts as due until its
    # first build is done, and would be built twice. `since` does the same for ones built in the meantime.
    since = time.time()
    busy = rules.in_progress() | batch.waiting()
    due = [d for d in rules.due_builds() if d[0] not in busy]
    # If Plex is restarting or down, wait: builds stay due and are looked at again in 5 minutes.
    away = not plex_answers(b)
    if not away:
        rules.run_many([cid for cid, send in due if send], b, on_done=done, since=since)
        rules.run_many([cid for cid, send in due if not send], b, on_done=done, send_missing=False, since=since)
    from . import franchises
    for lib_key in [] if away else franchises.due(b):
        try:
            res = franchises.apply(b, lib_key)
            log.info("Franchise check for library %s: %s new", lib_key, res["added"])
        except Exception as e:
            log.warning("Franchise check failed: %s", e)
    from . import backup
    if backup.auto_due():
        try:
            res = backup.save_to_folder(b, auto=True)
            log.info("Automatic backup saved: %s", res["name"])
            notify.backup_done()
        except Exception as e:
            log.warning("Automatic backup failed: %s", e)
            notify.backup_done(str(e))
    return not away


def startup():
    global _scheduler
    db.connect()
    from . import whatsnew
    whatsnew.first_start()
    rules.upgrade_saved_rules()
    from . import arr_memory
    arr_memory.learn_from_log()
    db.clean_messages(log_files.clean)  # results saved by older versions could hold an API key
    if not getattr(app.state, "no_scheduler", False):
        def warm():
            b = backend(required=False)
            if b is not None:
                b.warm(hidden_libraries())
        threading.Thread(target=warm, daemon=True).start()
    if _scheduler is None and not getattr(app.state, "no_scheduler", False):
        _scheduler = BackgroundScheduler(daemon=True)
        _scheduler.add_job(scheduled_tick, "interval", minutes=5, id="tick", max_instances=1,
                           coalesce=True)
        _scheduler.start()
        log_files.setup()  # uvicorn's own loggers exist by now
        from . import webhooks
        webhooks.start(lambda: backend(required=False))
        log.info("Shelfwise %s started (config: %s)", config.VERSION, config.CONFIG_DIR)


def shutdown():
    if _scheduler:
        _scheduler.shutdown(wait=False)
