"""Turn Kometa (Plex Meta Manager) YAML into Shelfwise collection drafts.

Every imported collection gets a status:
  ready        – everything in it maps cleanly
  partial      – it works, but some options were skipped (listed in notes)
  unsupported  – none of its builders can be used yet
"""
from __future__ import annotations

import copy
import re
from typing import Optional

import yaml

from .starter_packs import KOMETA_DEFAULTS

# Kometa attribute -> (Shelfwise filter key, transform)
_YEARISH = lambda v: int(str(v)[:4])

TMDB_CHARTS = {
    "tmdb_trending_weekly": "trending_week", "tmdb_trending_daily": "trending_day",
    "tmdb_popular": "popular", "tmdb_top_rated": "top_rated", "tmdb_now_playing": "now_playing",
    "tmdb_upcoming": "upcoming", "tmdb_airing_today": "airing_today", "tmdb_on_the_air": "on_the_air",
}
TRAKT_CHARTS = {
    "trakt_trending": "trending", "trakt_popular": "popular", "trakt_watched_weekly": "watched/weekly",
    "trakt_anticipated": "anticipated", "trakt_boxoffice": "boxoffice",
    **{f"trakt_{c}_{p}": f"{c}/{p}" for c in ("watched", "recommended", "collected") for p in ("daily", "weekly", "monthly", "yearly", "all")},
}
SORT_MAP = {
    "title.asc": "title", "title": "title", "release.desc": "release_desc", "year.desc": "release_desc",
    "release.asc": "release_asc", "year.asc": "release_asc", "added.desc": "added_desc",
    "audience_rating.desc": "rating_desc", "critic_rating.desc": "rating_desc",
    "user_rating.desc": "rating_desc", "random": "random",
}
ORDER_MAP = {"release": "release_asc", "alpha": "title", "custom": "source"}
KNOWN_UNSUPPORTED = (
    "imdb_", "letterboxd_", "anidb_", "anilist_", "mal_", "tautulli_", "icheckmovies_",
    "flixpatrol_", "reciperr_", "stevenlu_", "mojo_", "tvdb_", "plex_pilots",
    "plex_watchlist", "plex_collectionless",
)
COSMETIC = ("url_poster", "file_poster", "url_background", "file_background", "tmdb_poster",
            "poster", "background", "label", "item_label", "item_overlay", "overlay",
            "run_again", "build_collection",
            "minimum_items", "server_preroll", "missing_only_released", "show_missing", "save_report",
            "only_filter_missing", "radarr_add_missing", "sonarr_add_missing", "item_radarr_tag",
            "item_sonarr_tag", "delete_below_minimum", "item_assets", "ignore_ids",
            "ignore_imdb_ids", "tmdb_region", "builder_level", "translation_key", "key_name",
            "collection_section", "cache_builders", "sync_to_users", "exclude_users",
            "allowed_library_types", "tmdb_person", "name_mapping", "sort_prefix")


def _as_list(v) -> list:
    if v is None:
        return []
    if isinstance(v, list):
        return v
    if isinstance(v, str) and "," in v and not v.startswith("http"):
        return [s.strip() for s in v.split(",") if s.strip()]
    return [v]


def _ids(v) -> list[str]:
    out = []
    for x in _as_list(v):
        out.extend(re.findall(r"\d+", str(x))[:1])
    return out


def _bool(v) -> bool:
    return str(v).strip().lower() in ("true", "yes", "1")


def _filters_from(attrs: dict, notes: list) -> dict:
    """Map a Kometa filter/search block (one level) to Shelfwise filters."""
    f: dict = {}
    for raw_key, val in (attrs or {}).items():
        key = str(raw_key)
        base, _, mod = key.partition(".")
        mod = mod.lower()
        try:
            if base == "genre" and mod in ("", "is"):
                f["genres"] = [str(x) for x in _as_list(val)]
            elif base == "year":
                if mod in ("gte", "gt"):
                    f["year_min"] = _YEARISH(val) + (1 if mod == "gt" else 0)
                elif mod in ("lte", "lt"):
                    f["year_max"] = _YEARISH(val) - (1 if mod == "lt" else 0)
                elif mod in ("", "is"):
                    years = [_YEARISH(x) for x in _as_list(val)]
                    f["year_min"], f["year_max"] = min(years), max(years)
                else:
                    notes.append(f"Skipped '{key}'.")
            elif base == "decade" and mod in ("", "is"):
                d = _as_list(val)
                if len(d) == 1:
                    f["decade"] = int(str(d[0])[:4])
                else:
                    ys = [int(str(x)[:4]) for x in d]
                    f["year_min"], f["year_max"] = min(ys), max(ys) + 9
            elif base in ("studio", "network") and mod in ("", "is"):
                f[base] = [str(x) for x in _as_list(val)]
            elif base == "actor" and mod in ("", "is"):
                f["actor"] = [str(x) for x in _as_list(val)]
            elif base == "director" and mod in ("", "is"):
                f["director"] = [str(x) for x in _as_list(val)]
            elif base == "content_rating" and mod in ("", "is"):
                f["content_rating"] = [str(x) for x in _as_list(val)]
            elif base in ("unplayed", "unwatched") and mod == "":
                if _bool(val):
                    f["unwatched"] = True
                else:
                    f["watched"] = True
            elif base in ("played", "watched") and mod == "":
                if _bool(val):
                    f["watched"] = True
                else:
                    f["unwatched"] = True
            elif base == "added" and mod == "" and str(val).isdigit():
                f["added_within_days"] = int(val)
            elif base in ("audience_rating", "critic_rating", "user_rating") and mod in ("gte", "gt"):
                # ratings have one decimal, so "above 7" is "7.1 and up"
                f["min_rating"] = round(float(val) + (0.1 if mod == "gt" else 0), 2)
            elif base == "collection" and mod in ("", "is"):
                f["collection"] = [str(x) for x in _as_list(val)]
            elif base == "filepath" and mod in ("", "is", "begins", "regex") and mod != "regex":
                f["path_contains"] = [str(x) for x in _as_list(val)]
            elif base == "audio_language" and mod in ("", "is"):
                f["audio_language"] = [str(x) for x in _as_list(val)]
            elif base == "title" and mod in ("", "is"):
                f["title_contains"] = str(_as_list(val)[0])
            elif base in ("limit", "sort_by", "type"):
                continue
            else:
                notes.append(f"Skipped filter '{key}' (not supported yet).")
        except (TypeError, ValueError):
            notes.append(f"Couldn't read '{key}: {val}'.")
    return f


def _search_sources(block, notes: list) -> tuple[list, Optional[str], Optional[int]]:
    """plex_search / smart_filter -> list of plex sources (union for 'any')."""
    if not isinstance(block, dict):
        return [], None, None
    sort = SORT_MAP.get(str(block.get("sort_by", "")).lower())
    if block.get("sort_by") and not sort:
        notes.append(f"Sort '{block['sort_by']}' not supported; using default order.")
    limit = int(block["limit"]) if str(block.get("limit", "")).isdigit() else None
    if "all" in block or "any" in block:
        sources = []
        if "all" in block:
            sub = block["all"] or {}
            nested = {k: v for k, v in sub.items() if k in ("any", "all")}
            if any(isinstance(v, dict) and len(v) > 1 for v in nested.values()):
                notes.append("Nested any/all groups were flattened; check the preview.")
            flat = {k: v for k, v in sub.items() if k not in ("any", "all")}
            for v in nested.values():
                if isinstance(v, dict):
                    flat.update({k: x for k, x in v.items() if k not in ("any", "all")})
            sources.append({"type": "plex", "filters": _filters_from(flat, notes)})
        if "any" in block:
            sub = block["any"] or {}
            if "all" in block:
                notes.append("Combined 'all' and 'any' groups: treated as separate searches.")
            for k, v in sub.items():
                if k in ("any", "all"):
                    notes.append("Nested any/all groups were skipped.")
                    continue
                vals = _as_list(v)
                if k.split(".")[0] in ("genre", "studio", "actor", "director", "content_rating", "network",
                                       "audio_language", "collection"):
                    sources.append({"type": "plex", "filters": _filters_from({k: vals}, notes)})
                else:
                    for one in vals:
                        sources.append({"type": "plex", "filters": _filters_from({k: one}, notes)})
        return sources, sort, limit
    flat = {k: v for k, v in block.items() if k not in ("sort_by", "limit", "type")}
    return [{"type": "plex", "filters": _filters_from(flat, notes)}], sort, limit


def _expand_template(col: dict, templates: dict, name: str, notes: list) -> dict:
    tpl_refs = _as_list(col.get("template"))
    if not tpl_refs:
        return col
    merged: dict = {}
    last_params: dict = {}
    for ref in tpl_refs:
        if isinstance(ref, str):
            ref = {"name": ref}
        if not isinstance(ref, dict) or ref.get("name") not in templates:
            notes.append(f"Template '{ref.get('name') if isinstance(ref, dict) else ref}' not found in the pasted files.")
            continue
        tpl = copy.deepcopy(templates[ref["name"]])
        params = dict(tpl.pop("default", {}) or {})
        params.update({k: v for k, v in ref.items() if k != "name"})
        params.setdefault("collection_name", name)
        params.setdefault("title", name)
        optional = {str(o) for o in _as_list(tpl.pop("optional", None))}
        for k in ("conditionals", "move_prefix"):
            tpl.pop(k, None)
        last_params = params
        tpl = _fill(tpl, params, optional)
        merged.update(tpl)
    own = {k: v for k, v in col.items() if k != "template"}
    if last_params:
        own = _fill(own, last_params, set())
    merged.update(own)
    if re.search(r"<<[\w.]+>>", str(merged)):
        notes.append("Some template variables couldn't be filled in.")
    return merged


_DROP = object()


def _fill(value, params: dict, optional: set):
    """Substitute <<vars>>. Anything that uses an optional var that wasn't given is dropped,
    the way Kometa does it."""
    if isinstance(value, str):
        used = re.findall(r"<<([\w.]+)>>", value)
        if any(u in optional and u not in params for u in used):
            return _DROP
        for pk, pv in params.items():
            if value == f"<<{pk}>>":
                return pv
            value = value.replace(f"<<{pk}>>", str(pv))
        return value
    if isinstance(value, list):
        out = [_fill(x, params, optional) for x in value]
        return [x for x in out if x is not _DROP]
    if isinstance(value, dict):
        out = {}
        for k, x in value.items():
            k2 = _fill(k, params, optional) if isinstance(k, str) else k
            v2 = _fill(x, params, optional)
            if k2 is _DROP or v2 is _DROP or (isinstance(v2, list) and not v2 and isinstance(x, list) and x):
                continue
            out[k2] = v2
        return out
    return value


IMDB_SORTS = {"rating.desc": "rating", "popularity.asc": "popularity", "popularity.desc": "popularity",
              "release.desc": "newest", "release.asc": "oldest", "votes.desc": "votes",
              "title.asc": "popularity", "boxoffice.desc": "revenue"}


def _split(v) -> list:
    out = []
    for x in _as_list(v):
        out.extend(p.strip() for p in str(x).split(",") if p.strip())
    return out


def _imdb_search_to_tmdb(block: dict, name: str, notes: list) -> Optional[dict]:
    """Rebuild a Kometa imdb_search as a TMDB Discover source (IMDb has no API)."""
    if not isinstance(block, dict):
        return None
    s: dict = {"type": "tmdb", "list": "discover"}
    left_out = []
    for k, v in block.items():
        k = str(k)
        if v in (None, ""):
            continue
        if k == "genre":
            s["genres"] = _split(v)
        elif k == "genre.any":
            s["genres"] = s.get("genres", []) + _split(v)
            s["genres_mode"] = "any"
        elif k == "genre.not":
            s["without_genres"] = _split(v)
        elif k in ("keyword", "keyword.any"):
            s["keywords"] = s.get("keywords", []) + [x.replace("-", " ") for x in _split(v)]
        elif k == "rating.gte":
            s["min_rating"] = float(v)
        elif k == "votes.gte":
            s["min_votes"] = max(1, round(int(v) / 10))
        elif k == "release.after":
            s["date_from"] = str(v)
        elif k == "release.before":
            s["date_to"] = str(v)
        elif k == "language":
            s["language"] = _split(v)[0]
        elif k == "sort_by":
            s["sort"] = IMDB_SORTS.get(str(v).lower(), "popularity")
        elif k == "limit":
            s["limit"] = int(v)
        elif k == "company":
            s["companies"] = [name]
            notes.append(f"IMDb company IDs were swapped for TMDB's companies named “{name}”; check the preview.")
        elif k in ("type",):
            continue
        else:
            left_out.append(k)
    if left_out:
        notes.append("Left out IMDb search options: " + ", ".join(left_out) + ".")
    if s.get("min_votes"):
        notes.append("Vote minimum scaled to TMDB (about a tenth of IMDb's vote counts).")
    if len(_split(block.get("keyword"))) > 1:
        notes.append("TMDB matches any of these keywords (IMDb required all of them).")
    s.setdefault("limit", 250)
    return s


def _imdb_award_search(block: dict, notes: list) -> dict:
    """Kometa imdb_search with award events: kept as a real IMDb search."""
    from .sources.imdb import SEARCH_KEYS
    search, left_out = {}, []
    for k, v in block.items():
        k = str(k)
        if v in (None, "", []):
            continue
        if k in SEARCH_KEYS:
            search[k] = ",".join(str(x) for x in v) if isinstance(v, list) else v
        else:
            left_out.append(k)
    if left_out:
        notes.append("Left out IMDb search options: " + ", ".join(left_out) + ".")
    search.setdefault("limit", 250)
    return {"type": "imdb", "mode": "search", "search": search}


def _imdb_sources(k: str, val, notes: list) -> list:
    out = []
    for v in _as_list(val):
        if k == "imdb_chart":
            chart = (v.get("chart") if isinstance(v, dict) else v) or ""
            from .sources.imdb import CHARTS
            if str(chart) in CHARTS:
                src = {"type": "imdb", "mode": "chart", "chart": str(chart)}
                if isinstance(v, dict) and str(v.get("limit", "")).isdigit():
                    src["limit"] = int(v["limit"])
                out.append(src)
            else:
                notes.append(f"IMDb chart '{chart}' isn't supported.")
        elif k == "imdb_award":
            if not isinstance(v, dict) or not v.get("event_id"):
                continue
            key = "event.winning" if _bool(v.get("winning")) else "event"
            out.append({"type": "imdb", "mode": "search", "search": {key: str(v["event_id"]), "limit": 1000}})
            if any(x in v for x in ("event_year", "category_filter", "award_filter")):
                notes.append("IMDb award year and category filters were left out (all years and categories are used).")
        else:  # imdb_list
            url = (v.get("list_id") or v.get("url")) if isinstance(v, dict) else v
            if not url:
                continue
            src = {"type": "imdb", "mode": "list", "url": str(url)}
            if isinstance(v, dict) and str(v.get("limit", "")).isdigit() and int(v["limit"]) > 0:
                src["limit"] = int(v["limit"])
            if isinstance(v, dict) and v.get("sort_by"):
                notes.append(f"IMDb list sort '{v['sort_by']}' left out; the list's own order is used.")
            out.append(src)
    return out


def _letterboxd_sources(val, notes: list) -> list:
    out = []
    for v in _as_list(val):
        url = v.get("url") if isinstance(v, dict) else v
        if not url or not str(url).startswith(("http", "boxd.it", "letterboxd.com")):
            continue
        src = {"type": "letterboxd", "url": str(url)}
        if isinstance(v, dict):
            if str(v.get("limit", "")).isdigit() and int(v["limit"]) > 0:
                src["limit"] = int(v["limit"])
            extra = [x for x in v if x not in ("url", "limit")]
            if extra:
                notes.append("Letterboxd list filters (" + ", ".join(extra) + ") were left out.")
        out.append(src)
    return out


def convert_collection(name: str, col: dict, templates: dict) -> dict:
    notes: list = []
    col = _expand_template(dict(col or {}), templates, name, notes)
    rule: dict = {"name": name, "sources": [], "draft": True, "mode": "sync", "schedule": "daily"}
    skipped_builders = []

    for key, val in col.items():
        k = str(key)
        if k in ("plex_search", "smart_filter"):
            srcs, sort, limit = _search_sources(val, notes)
            rule["sources"].extend(srcs)
            if sort:
                rule["sort"] = sort
            if limit:
                rule["limit"] = limit
            if k == "smart_filter":
                notes.append("Built as a regular collection that Shelfwise keeps in sync (not a Plex smart collection).")
        elif k == "plex_all" and _bool(val):
            rule["sources"].append({"type": "plex", "filters": {}})
        elif k in ("tmdb_collection", "tmdb_collection_details", "tmdb_movie_collection"):
            rule["sources"].extend({"type": "tmdb", "list": "collection", "id": i} for i in _ids(val))
            rule.setdefault("sort", "source")
        elif k == "imdb_search":
            for block in (val if isinstance(val, list) else [val]):
                if isinstance(block, dict) and any(str(x).split(".")[0] == "event" for x in block):
                    rule["sources"].append(_imdb_award_search(block, notes))
                    continue
                src = _imdb_search_to_tmdb(block, rule["name"], notes)
                if src:
                    rule["sources"].append(src)
                    notes.append("Rebuilt with TMDB's search (IMDb has no API), so results will be close "
                                 "to Kometa's but not identical.")
        elif k in ("imdb_list", "imdb_chart", "imdb_award"):
            rule["sources"].extend(_imdb_sources(k, val, notes))
        elif k in ("letterboxd_list", "letterboxd_list_details"):
            rule["sources"].extend(_letterboxd_sources(val, notes))
        elif k in ("tmdb_list", "tmdb_list_details"):
            rule["sources"].extend({"type": "tmdb", "list": "list", "id": i} for i in _ids(val))
        elif k in TMDB_CHARTS:
            limit = int(val) if str(val).isdigit() else 50
            rule["sources"].append({"type": "tmdb", "list": TMDB_CHARTS[k], "limit": limit})
            rule.setdefault("sort", "source")
        elif k == "tmdb_discover":
            for block in _as_list(val):
                if not isinstance(block, dict):
                    continue
                src = {"type": "tmdb", "list": "discover", "limit": int(block.get("limit") or 100) if str(block.get("limit") or "").isdigit() else 100}
                params = {str(x): y for x, y in block.items() if x != "limit" and y not in (None, "", [])}
                if "with_watch_providers" in params:
                    ids = [p for p in re.split(r"[|,]", str(params.pop("with_watch_providers"))) if p.strip().isdigit()]
                    src["providers"] = [int(p) for p in ids]
                    src["region"] = str(params.pop("watch_region", "US")).upper()
                    kinds = [x for x in re.split(r"[|,]", str(params.pop("with_watch_monetization_types", "flatrate"))) if x]
                    src["monetization"] = kinds
                if params:
                    src["params"] = params
                rule["sources"].append(src)
                if "sort_by" in params:
                    rule.setdefault("sort", "source")
        elif k in ("trakt_list", "trakt_list_details"):
            rule["sources"].extend({"type": "trakt", "url": u} for u in _as_list(val))
        elif k in TRAKT_CHARTS:
            limit = int(val) if str(val).isdigit() else 50
            rule["sources"].append({"type": "trakt", "chart": TRAKT_CHARTS[k], "limit": limit})
            rule.setdefault("sort", "source")
        elif k in ("mdblist_list",):
            for v in _as_list(val):
                if isinstance(v, dict) and v.get("sort_by"):
                    notes.append(f"MDBList sort '{v['sort_by']}' left out; the list's own order is used.")
                if isinstance(v, dict):
                    rule["sources"].append({"type": "mdblist", "url": v.get("url"), "limit": v.get("limit")})
                else:
                    rule["sources"].append({"type": "mdblist", "url": v})
        elif k == "schedule":
            from .seasons import from_kometa_schedule
            season, sched, more = from_kometa_schedule(val)
            notes.extend(more)
            if season:
                rule["season"] = {**rule.get("season", {}), **season}
            if sched:
                rule["schedule"] = sched
        elif k == "delete_not_scheduled":
            if _bool(val):
                rule.setdefault("season", {})["outside"] = "delete"
        elif k in ("radarr_add_missing", "sonarr_add_missing"):
            if _bool(val):
                rule["arr"] = {**rule.get("arr", {}), "add_missing": True, "max": rule.get("arr", {}).get("max", 10)}
        elif k in ("radarr_search", "sonarr_search"):
            rule.setdefault("arr", {})["search"] = _bool(val)
        elif k.startswith(("radarr_", "sonarr_", "item_radarr", "item_sonarr")):
            notes.append(f"Skipped '{k}' (only add-missing and search carry over; the rest comes from Settings).")
        elif k == "limit" and str(val).isdigit():
            rule["limit"] = int(val)
        elif k == "collection_mode":
            mode = str(val).lower().replace("-", "_")
            if mode in ("default", "hide", "hide_items", "show_items"):
                rule["collection_mode"] = mode
            else:
                notes.append(f"Collection mode '{val}' not recognised.")
        elif k == "trakt_chart":
            for ch in _as_list(val):
                ch = ch if isinstance(ch, dict) else {"chart": ch}
                chart = str(ch.get("chart", "")).lower()
                period = str(ch.get("time_period") or "weekly").lower()
                if chart in ("watched", "played", "collected", "recommended"):
                    chart = f"{chart}/{period if period in ('daily', 'weekly', 'monthly', 'yearly', 'all') else 'weekly'}"
                if chart in ("trending", "popular", "anticipated", "boxoffice") or "/" in chart:
                    src = {"type": "trakt", "chart": chart, "limit": int(ch.get("limit") or 50)}
                    flt = {}
                    for fk in ("genres", "languages", "countries", "years", "certifications"):
                        if ch.get(fk) not in (None, ""):
                            flt[fk] = str(ch[fk]).replace(" ", "") if fk == "years" else [
                                x.strip() for x in str(ch[fk]).split(",") if x.strip()] if not isinstance(ch[fk], list) else ch[fk]
                    if flt:
                        src["filters"] = flt
                    rule["sources"].append(src)
                    rule.setdefault("sort", "source")
                    left = [x for x in ch if x not in ("chart", "limit", "time_period", "genres", "languages",
                                                        "countries", "years", "certifications")]
                    if left:
                        notes.append("Trakt chart options left out: " + ", ".join(left) + ".")
                else:
                    notes.append(f"Trakt chart '{chart}' isn't supported.")
        elif k in ("trakt_recommendations", "trakt_watchlist", "trakt_collection", "trakt_userlist"):
            for v in _as_list(val):
                if k == "trakt_recommendations":
                    n = int(v) if str(v).isdigit() else 100
                    rule["sources"].append({"type": "trakt", "personal": "recommendations", "limit": n})
                    continue
                kind = k.split("_", 1)[1]
                user = "me"
                if isinstance(v, dict):
                    kind = str(v.get("userlist") or kind).lower()
                    user = str(v.get("user") or "me")
                elif k != "trakt_userlist":
                    user = str(v)
                if kind == "recommendations":
                    rule["sources"].append({"type": "trakt", "personal": "recommendations", "limit": 100})
                elif kind in ("watchlist", "collection") and user in ("me", ""):
                    rule["sources"].append({"type": "trakt", "personal": kind})
                elif kind == "watchlist":
                    rule["sources"].append({"type": "trakt", "url": f"https://trakt.tv/users/{user}/watchlist"})
                else:
                    notes.append(f"Trakt {kind} for '{user}' isn't supported.")
            if any(s_.get("personal") for s_ in rule["sources"] if s_.get("type") == "trakt"):
                notes.append("Uses your Trakt account: sign in to Trakt in Settings.")
        elif k == "filters" and isinstance(val, (dict, list)):
            merged_f: dict = {}
            for part in (val if isinstance(val, list) else [val]):
                if not isinstance(part, dict):
                    continue
                for fk, fv in _filters_from(part, notes).items():
                    if isinstance(fv, list) and isinstance(merged_f.get(fk), list):
                        merged_f[fk] = merged_f[fk] + [x for x in fv if x not in merged_f[fk]]
                    else:
                        merged_f[fk] = fv
            rule["filters"] = merged_f
        elif k == "sync_mode":
            rule["mode"] = "append" if str(val).lower() == "append" else "sync"
        elif k == "summary":
            rule["summary"] = str(val)
        elif k == "sort_title":
            rule["sort_title"] = str(val)
        elif k == "collection_order":
            o = str(val).lower()
            if o in ORDER_MAP:
                rule["sort"] = ORDER_MAP[o]
            elif o in SORT_MAP:
                rule["sort"] = SORT_MAP[o]
            else:
                notes.append(f"Collection order '{val}' not supported.")
        elif k in ("visible_library", "visible_home", "visible_shared"):
            rule.setdefault("visibility", {})[k.split("_")[1]] = _bool(val)
        elif k == "name":
            rule["name"] = str(val)
        elif k.startswith(KNOWN_UNSUPPORTED) or k.endswith(("_list", "_chart")):
            skipped_builders.append(k)
        elif k.split(".")[0] in ("label", "item_label"):
            notes.append("Labels aren't carried over.")
        elif k in ("file_poster", "url_poster", "tmdb_poster", "poster"):
            notes.append("Poster file not imported: pick a poster style or upload the image in the editor.")
        elif k in COSMETIC or k.startswith(("item_", "url_", "file_")):
            notes.append(f"Skipped '{k}' (backgrounds, labels and overlays aren't handled).")
        else:
            notes.append(f"Ignored unknown option '{k}'.")

    for b in skipped_builders:
        notes.insert(0, f"Source '{b}' isn't supported yet.")
    info_only = ("Uses your Trakt account", "Poster file not imported", "Built as a regular collection", "MDBList sort", "IMDb list sort",
                 "Labels aren't", "This collection has no source")
    if not rule["sources"] and not any(n.startswith(("Source", "Trakt chart", "Template", "IMDb award")) for n in notes):
        notes.insert(0, "This collection has no source in the file (maybe it's commented out), so there's nothing to build.")
    whole_library = any(s.get("type") == "plex" and not s.get("filters") for s in rule["sources"]) \
        and not rule.get("filters") and any(n.startswith("Skipped filter") for n in notes)
    if whole_library:
        notes.insert(0, "Without the skipped filter this would hold your whole library, so it isn't imported.")
    if not rule["sources"] or whole_library:
        status = "unsupported"
    elif any(not n.startswith(info_only) for n in notes):
        status = "partial"
    else:
        status = "ready"
    # de-duplicate notes, keep order
    notes = list(dict.fromkeys(notes))
    return {"name": rule["name"], "status": status, "notes": notes, "rule": rule}


def parse_files(files: list[dict]) -> dict:
    """files: [{name, content}]. Returns collections, default packs and libraries found."""
    templates: dict = {}
    docs = []
    errors = []
    for f in files:
        try:
            data = yaml.safe_load(f.get("content") or "") or {}
        except yaml.YAMLError as e:
            errors.append(f"{f.get('name', 'file')}: couldn't read YAML ({e.__class__.__name__}).")
            continue
        if not isinstance(data, dict):
            errors.append(f"{f.get('name', 'file')}: doesn't look like a Kometa file.")
            continue
        templates.update(data.get("templates") or {})
        docs.append((f.get("name", "file"), data))

    collections, packs, libraries, file_refs = [], [], [], []
    franchise = None
    for fname, data in docs:
        # Kometa templates belong to their own file; files often reuse names like "plex".
        local = {**templates, **(data.get("templates") or {})}
        for name, col in (data.get("collections") or {}).items():
            c = convert_collection(str(name), col if isinstance(col, dict) else {}, local)
            c["file"] = fname
            collections.append(c)
        for name, dyn in (data.get("dynamic_collections") or {}).items():
            kind = (dyn or {}).get("type", "?") if isinstance(dyn, dict) else "?"
            if kind == "tmdb_collection":
                def _first(v):
                    v = v[0] if isinstance(v, list) and v else v
                    return str(v).strip() if isinstance(v, (str, int)) else ""
                tmpl = data.get("default_template") or {}
                mins = dyn.get("minimum_items") or (dyn.get("template_variables") or {}).get("minimum_items") \
                    or tmpl.get("minimum_items") or 2
                franchise = {"name": str(name), "min_items": int(mins) if str(mins).isdigit() else 2,
                             "remove_prefix": _first(dyn.get("remove_prefix")),
                             "remove_suffix": _first(dyn.get("remove_suffix"))}
                continue
            note = f"Dynamic collections ('{kind}') aren't supported yet."
            collections.append({"name": f"{name} (dynamic)", "status": "unsupported", "notes": [note],
                                "rule": {"name": str(name), "sources": [], "draft": True}, "file": fname})
        # config.yml
        for lib_name, lib in (data.get("libraries") or {}).items():
            libraries.append(str(lib_name))
            lib = lib or {}
            entries = []
            for k in ("collection_files", "metadata_files", "metadata_path"):
                if isinstance(lib.get(k), list):
                    entries.extend(lib[k])
            for e in entries:
                if not isinstance(e, dict):
                    continue
                d = e.get("default") or e.get("pmm")
                if d:
                    pack = KOMETA_DEFAULTS.get(str(d))
                    packs.append({"library": str(lib_name), "default": str(d), "pack": pack})
                elif e.get("file"):
                    file_refs.append({"library": str(lib_name), "file": str(e["file"])})
                elif e.get("url") or e.get("git") or e.get("repo"):
                    file_refs.append({"library": str(lib_name),
                                      "file": str(e.get("url") or e.get("git") or e.get("repo"))})
    summary = {s: sum(1 for c in collections if c["status"] == s) for s in ("ready", "partial", "unsupported")}
    return {"collections": collections, "packs": packs, "libraries": libraries, "franchise": franchise,
            "file_refs": file_refs, "errors": errors, "summary": summary}
