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
    "trakt_anticipated": "anticipated",
}
SORT_MAP = {
    "title.asc": "title", "title": "title", "release.desc": "year_desc", "year.desc": "year_desc",
    "release.asc": "year_asc", "year.asc": "year_asc", "added.desc": "added_desc",
    "audience_rating.desc": "rating_desc", "critic_rating.desc": "rating_desc",
    "user_rating.desc": "rating_desc", "random": "random",
}
ORDER_MAP = {"release": "year_asc", "alpha": "title", "custom": "source"}
KNOWN_UNSUPPORTED = (
    "imdb_", "letterboxd_", "anidb_", "anilist_", "mal_", "tautulli_", "icheckmovies_",
    "flixpatrol_", "reciperr_", "stevenlu_", "mojo_", "radarr_", "sonarr_", "tvdb_", "plex_pilots",
    "plex_watchlist", "plex_collectionless",
)
COSMETIC = ("url_poster", "file_poster", "url_background", "file_background", "tmdb_poster",
            "poster", "background", "label", "item_label", "item_overlay", "overlay",
            "collection_mode", "run_again", "build_collection",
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
                f["studio"] = [str(x) for x in _as_list(val)]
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
                f["min_rating"] = float(val)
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
            if nested:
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
                if k.split(".")[0] in ("genre", "studio", "actor", "director", "content_rating", "network"):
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
        for k in ("optional", "conditionals", "move_prefix"):
            tpl.pop(k, None)

        def sub(v):
            if isinstance(v, str):
                for pk, pv in params.items():
                    if v == f"<<{pk}>>":
                        return pv
                    v = v.replace(f"<<{pk}>>", str(pv))
                return v
            if isinstance(v, list):
                return [sub(x) for x in v]
            if isinstance(v, dict):
                return {sub(k) if isinstance(k, str) else k: sub(x) for k, x in v.items()}
            return v

        tpl = sub(tpl)
        if re.search(r"<<\w+>>", str(tpl)):
            notes.append("Some template variables couldn't be filled in.")
        merged.update(tpl)
    merged.update({k: v for k, v in col.items() if k != "template"})
    return merged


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
        elif k in ("tmdb_list", "tmdb_list_details"):
            rule["sources"].extend({"type": "tmdb", "list": "list", "id": i} for i in _ids(val))
        elif k in TMDB_CHARTS:
            limit = int(val) if str(val).isdigit() else 50
            rule["sources"].append({"type": "tmdb", "list": TMDB_CHARTS[k], "limit": limit})
            rule.setdefault("sort", "source")
        elif k == "tmdb_discover" and isinstance(val, dict) and val.get("with_keywords"):
            kw = _ids(val["with_keywords"])
            if kw:
                rule["sources"].append({"type": "tmdb", "list": "keyword", "id": kw[0],
                                        "limit": int(val.get("limit", 100))})
            others = [x for x in val if x not in ("with_keywords", "limit", "sort_by")]
            if others or len(kw) > 1:
                notes.append("Only the first keyword of tmdb_discover was used.")
        elif k in ("trakt_list", "trakt_list_details"):
            rule["sources"].extend({"type": "trakt", "url": u} for u in _as_list(val))
        elif k in TRAKT_CHARTS:
            limit = int(val) if str(val).isdigit() else 50
            rule["sources"].append({"type": "trakt", "chart": TRAKT_CHARTS[k], "limit": limit})
            rule.setdefault("sort", "source")
        elif k in ("mdblist_list",):
            for v in _as_list(val):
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
                rule["arr"] = {"add_missing": True, "max": 10}
        elif k == "filters" and isinstance(val, dict):
            rule["filters"] = _filters_from(val, notes)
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
        elif k in COSMETIC or k.startswith(("item_", "url_", "file_", "radarr_", "sonarr_")):
            notes.append(f"Skipped '{k}' (posters, labels and arr options aren't handled yet).")
        else:
            notes.append(f"Ignored unknown option '{k}'.")

    for b in skipped_builders:
        notes.insert(0, f"Source '{b}' isn't supported yet.")
    if not rule["sources"]:
        status = "unsupported"
    elif notes:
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
    for fname, data in docs:
        for name, col in (data.get("collections") or {}).items():
            c = convert_collection(str(name), col if isinstance(col, dict) else {}, templates)
            c["file"] = fname
            collections.append(c)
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
    return {"collections": collections, "packs": packs, "libraries": libraries,
            "file_refs": file_refs, "errors": errors, "summary": summary}
