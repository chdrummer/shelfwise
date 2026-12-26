"""Radarr and Sonarr: send titles a collection's lists have but the library doesn't."""
from __future__ import annotations

import logging
import re
from typing import Optional

import httpx

from . import arr_memory, config, db

log = logging.getLogger("shelfwise.arr")

SERVICES = ("radarr", "sonarr")
DEFAULTS = {
    "radarr": {"url": "", "api_key": "", "quality_profile_id": None, "root_folder": "",
               "minimum_availability": "released", "monitored": True, "search": True, "tag": "shelfwise"},
    "sonarr": {"url": "", "api_key": "", "quality_profile_id": None, "root_folder": "",
               "language_profile_id": None, "monitor": "all", "season_folder": True,
               "series_type": "standard", "search": True, "tag": "shelfwise"},
}
SONARR_MONITOR = {"all": "All episodes", "future": "Future episodes", "missing": "Missing episodes",
                  "firstSeason": "First season", "latestSeason": "Latest season", "pilot": "Pilot only",
                  "none": "Nothing (just add)"}
RADARR_AVAILABILITY = {"announced": "Announced", "inCinemas": "In cinemas", "released": "Released"}
DEFAULT_MAX_PER_BUILD = 10


class ArrError(Exception):
    pass


def service_for(lib_type: str) -> str:
    return "sonarr" if lib_type == "show" else "radarr"


def label(service: str) -> str:
    return "Sonarr" if service == "sonarr" else "Radarr"


# ---------------------------------------------------------------------------
# settings
# ---------------------------------------------------------------------------
def get_settings(service: str) -> dict:
    return {**DEFAULTS[service], **(db.get_setting(service) or {})}


def save_settings(service: str, values: dict) -> dict:
    cur = get_settings(service)
    for k in DEFAULTS[service]:
        if k not in values:
            continue
        v = values[k]
        if k == "api_key" and isinstance(v, str) and ("…" in v or v == "set"):
            continue  # masked value sent back unchanged
        if k == "url" and isinstance(v, str):
            v = v.strip().rstrip("/")
            if v and not v.startswith("http"):
                v = "http://" + v
        cur[k] = v
    db.set_setting(service, cur)
    return public_settings(service)


def public_settings(service: str) -> dict:
    s = get_settings(service)
    key = s.get("api_key") or ""
    return {**s, "api_key": (key[:4] + "…" + key[-4:]) if len(key) > 10 else ("set" if key else ""),
            "configured": configured(service), "remembered": arr_memory.count(service)}


def configured(service: str) -> bool:
    s = get_settings(service)
    return bool(s.get("url") and s.get("api_key") and s.get("quality_profile_id") and s.get("root_folder"))


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
class Client:
    def __init__(self, service: str, url: str, api_key: str, transport=None):
        if not url or not api_key:
            raise ArrError(f"Enter the {label(service)} address and API key first.")
        self.service = service
        self.http = httpx.Client(base_url=url.rstrip("/") + "/api/v3", timeout=30, transport=transport,
                                 headers={"X-Api-Key": api_key, "User-Agent": f"{config.APP_NAME}/{config.VERSION}"})

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.http.close()

    def req(self, method: str, path: str, **kw):
        name = label(self.service)
        try:
            r = self.http.request(method, path, **kw)
        except httpx.HTTPError as e:
            raise ArrError(f"Couldn't reach {name} ({e.__class__.__name__}). Check the address, and that "
                           f"the Shelfwise container can reach it.")
        if r.status_code == 401:
            raise ArrError(f"{name} rejected the API key. Copy it from {name} › Settings › General.")
        if r.status_code >= 400:
            detail = ""
            try:
                body = r.json()
                if isinstance(body, list) and body and isinstance(body[0], dict):
                    detail = body[0].get("errorMessage", "")
                elif isinstance(body, dict):
                    detail = body.get("message", "")
            except Exception:
                pass
            raise ArrError(f"{name} answered {r.status_code}{f': {detail}' if detail else ''}.")
        return r.json() if r.content else None

    def get(self, path, **params):
        return self.req("GET", path, params=params)


def client(service: str, overrides: Optional[dict] = None, transport=None) -> Client:
    s = {**get_settings(service), **(overrides or {})}
    return Client(service, s.get("url", ""), s.get("api_key", ""), transport=transport)


def test(service: str, url: str = "", api_key: str = "", transport=None) -> dict:
    """Connect and return what the settings pickers need."""
    saved = get_settings(service)
    url = (url or saved.get("url") or "").strip().rstrip("/")
    if url and not url.startswith("http"):
        url = "http://" + url
    key = api_key if api_key and "…" not in api_key and api_key != "set" else saved.get("api_key", "")
    with Client(service, url, key, transport=transport) as c:
        status = c.get("/system/status")
        profiles = [{"id": p["id"], "name": p["name"]} for p in c.get("/qualityprofile")]
        folders = [{"path": f["path"], "free": f.get("freeSpace")} for f in c.get("/rootfolder")]
        langs = []
        if service == "sonarr":
            try:
                langs = [{"id": p["id"], "name": p["name"]} for p in c.get("/languageprofile")]
            except ArrError:
                langs = []  # Sonarr v4 has no language profiles
    version = status.get("version", "?") if isinstance(status, dict) else "?"
    return {"ok": True, "message": f"{label(service)} {version} is working.", "version": version,
            "quality_profiles": profiles, "root_folders": folders, "language_profiles": langs}


# ---------------------------------------------------------------------------
# adding titles
# ---------------------------------------------------------------------------
def _tag_id(c: Client, name: str) -> Optional[int]:
    name = (name or "").strip().lower()
    if not name:
        return None
    name = re.sub(r"[^a-z0-9-]", "-", name)
    for t in c.get("/tag") or []:
        if t.get("label", "").lower() == name:
            return t["id"]
    return c.req("POST", "/tag", json={"label": name})["id"]


def _tmdb_to_tvdb(tmdb_id: str) -> Optional[str]:
    key = db.get_setting("tmdb_key", "")
    if not key or not tmdb_id:
        return None
    from .sources import external
    try:
        with external._tmdb_client(key) as t:
            r = t.get(f"/tv/{int(tmdb_id)}/external_ids")
            if r.status_code == 200 and r.json().get("tvdb_id"):
                return str(r.json()["tvdb_id"])
    except Exception:
        pass
    return None


def _exclusions(c: Client) -> set:
    """Titles on Radarr/Sonarr's own exclusion list ("Add List Exclusion" when deleting)."""
    try:
        rows = c.get("/exclusions" if c.service == "radarr" else "/importlistexclusion") or []
        return {i for x in rows if isinstance(x, dict)
                for i in arr_memory.ids(tmdb=x.get("tmdbId"), tvdb=x.get("tvdbId"))}
    except Exception as e:  # not worth failing a build over
        log.info("Couldn't read %s's exclusion list: %s", label(c.service), e)
        return set()


def add_missing(lib_type: str, rows: list[dict], options: Optional[dict] = None, transport=None) -> dict:
    """Send titles to Radarr (movies) or Sonarr (shows).

    rows: [{tmdb, imdb, tvdb, title, year}]. options may override quality_profile_id, root_folder
    and search, and set max (titles per call). Returns counts and per-title results.

    Titles you deleted from Radarr/Sonarr aren't sent again unless options has resend.
    """
    service = service_for(lib_type)
    options = options or {}
    s = get_settings(service)
    for k in ("quality_profile_id", "root_folder", "search"):
        if options.get(k) not in (None, ""):
            s[k] = options[k]
    if not (s.get("url") and s.get("api_key")):
        raise ArrError(f"Set up {label(service)} in Settings first.")
    if not s.get("quality_profile_id") or not s.get("root_folder"):
        raise ArrError(f"Pick a quality profile and root folder for {label(service)} in Settings.")
    limit = int(options.get("max") or DEFAULT_MAX_PER_BUILD)
    out = {"service": service, "added": [], "existing": [], "not_found": [], "failed": [], "skipped": 0, "removed": []}

    # de-duplicate the rows themselves
    seen, unique = set(), []
    for r in rows:
        key = r.get("tmdb") or r.get("imdb") or r.get("tvdb") or f"{r.get('title')}|{r.get('year')}"
        if key not in seen:
            seen.add(key)
            unique.append(r)

    with Client(service, s["url"], s["api_key"], transport=transport) as c:
        tag = None
        try:
            tag = _tag_id(c, s.get("tag", ""))
        except ArrError as e:
            log.warning("Couldn't create tag: %s", e)
        def ids_of(x: dict) -> set:
            return arr_memory.ids(tmdb=x.get("tmdbId"), imdb=x.get("imdbId"), tvdb=x.get("tvdbId"))

        have: dict = {}   # id -> every id of that title, for all titles there now
        noted: list = []  # titles to remember
        for x in c.get("/movie" if service == "radarr" else "/series") or []:
            these = ids_of(x)
            have.update((i, these) for i in these)
            if tag and tag in (x.get("tags") or []):
                noted.append(these)  # sent by Shelfwise earlier
        arr_memory.remember(service, noted)
        gone = set() if options.get("resend") else (arr_memory.known(service) | _exclusions(c)) - set(have)

        def known_title(these: set, name: str) -> bool:
            """Already there, or removed by you: nothing to send."""
            hit = next((i for i in these if i in have), None)
            if hit:
                arr_memory.remember(service, [these | have[hit]])
                out["existing"].append(name)
                return True
            if these & gone:
                out["removed"].append(name)
                return True
            return False

        for r in unique:
            name = f"{r.get('title')} ({r['year']})" if r.get("year") else str(r.get("title"))
            row_ids = arr_memory.ids(tmdb=r.get("tmdb"), imdb=r.get("imdb"), tvdb=r.get("tvdb"))
            if known_title(row_ids, name):
                continue
            if len(out["added"]) >= limit:
                out["skipped"] += 1
                continue
            try:
                if service == "radarr":
                    if r.get("tmdb"):
                        movie = c.get("/movie/lookup/tmdb", tmdbId=int(r["tmdb"]))
                    elif r.get("imdb"):
                        movie = c.get("/movie/lookup/imdb", imdbId=r["imdb"])
                    else:
                        out["not_found"].append(name)
                        continue
                    if isinstance(movie, list):
                        movie = movie[0] if movie else None
                    if not movie or not movie.get("tmdbId"):
                        out["not_found"].append(name)
                        continue
                    these = row_ids | ids_of(movie)
                    if known_title(these, name):
                        continue
                    if movie.get("id"):
                        out["existing"].append(name)
                        continue
                    movie.update({
                        "qualityProfileId": int(s["quality_profile_id"]),
                        "rootFolderPath": s["root_folder"],
                        "monitored": bool(s.get("monitored", True)),
                        "minimumAvailability": s.get("minimum_availability") or "released",
                        "tags": [tag] if tag else [],
                        "addOptions": {"searchForMovie": bool(s.get("search", True))},
                    })
                    c.req("POST", "/movie", json=movie)
                    have.update((i, these) for i in these)
                    arr_memory.remember(service, [these])
                    out["added"].append(name)
                else:
                    tvdb = r.get("tvdb") or _tmdb_to_tvdb(r.get("tmdb"))
                    row_ids |= arr_memory.ids(tvdb=tvdb)
                    if known_title(row_ids, name):
                        continue
                    if tvdb:
                        found = c.get("/series/lookup", term=f"tvdb:{tvdb}")
                    elif r.get("imdb"):
                        found = c.get("/series/lookup", term=f"imdb:{r['imdb']}")
                    else:
                        found = c.get("/series/lookup", term=f"{r.get('title', '')} {r.get('year') or ''}".strip())
                        if r.get("year"):
                            found = [x for x in found or [] if x.get("year") == r["year"]]
                    show = (found or [None])[0]
                    if not show or not show.get("tvdbId"):
                        out["not_found"].append(name)
                        continue
                    these = row_ids | ids_of(show)
                    if known_title(these, name):
                        continue
                    if show.get("id"):
                        out["existing"].append(name)
                        continue
                    show.update({
                        "qualityProfileId": int(s["quality_profile_id"]),
                        "rootFolderPath": s["root_folder"],
                        "monitored": s.get("monitor", "all") != "none",
                        "seasonFolder": bool(s.get("season_folder", True)),
                        "seriesType": s.get("series_type") or "standard",
                        "tags": [tag] if tag else [],
                        "addOptions": {"monitor": s.get("monitor", "all"),
                                       "searchForMissingEpisodes": bool(s.get("search", True)),
                                       "searchForCutoffUnmetEpisodes": False},
                    })
                    if s.get("language_profile_id"):
                        show["languageProfileId"] = int(s["language_profile_id"])
                    c.req("POST", "/series", json=show)
                    have.update((i, these) for i in these)
                    arr_memory.remember(service, [these])
                    out["added"].append(name)
            except ArrError as e:
                if "already" in str(e).lower():
                    out["existing"].append(name)
                else:
                    out["failed"].append(f"{name}: {e}")
    return out


def summary(result: dict) -> str:
    name = label(result["service"])
    bits = []
    if result["added"]:
        bits.append(f"sent {len(result['added'])} to {name}")
    if result["existing"]:
        bits.append(f"{len(result['existing'])} already in {name}")
    if result.get("removed"):
        bits.append(f"{len(result['removed'])} not sent again (you removed them from {name})")
    if result["not_found"]:
        bits.append(f"{len(result['not_found'])} not found")
    if result["failed"]:
        bits.append(f"{len(result['failed'])} failed")
    if result["skipped"]:
        bits.append(f"{result['skipped']} left for next time")
    return ", ".join(bits) if bits else f"nothing new for {name}"
