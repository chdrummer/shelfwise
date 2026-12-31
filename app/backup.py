"""Backup and restore: every collection (and optionally settings) in one JSON file.

Libraries are matched by name on restore, so a backup moves to a new Plex server too.
The Plex sign-in itself is never included: on a new install you sign in again.
"""
from __future__ import annotations

import base64
import re
import time
from datetime import datetime, timezone
from typing import Optional

from . import arr_memory, config, db, franchises, home_screen, notify, originals, poster_service, rules, schedule
from .backend import Backend

KIND = "shelfwise-backup"
VERSION = 1
SECRET_SETTINGS = ("tmdb_key", "trakt_client_id", "trakt_client_secret", "mdblist_key", "trakt_auth")
# Plain settings copied as they are: key -> what the "Also restored" note calls it.
PLAIN_SETTINGS = {"default_poster": "default poster", "build_time": "build times", "build_day": "build times",
                  "watch_region": "streaming country"}
MAX_UPLOAD_BYTES = 20 * 1024 * 1024


class BackupError(Exception):
    pass


def _libraries(backend: Optional[Backend]) -> dict:
    if backend is None:
        return {}
    try:
        return {str(l.key): {"name": l.title, "type": l.type} for l in backend.libraries()}
    except Exception:
        return {}


def export(backend: Optional[Backend], include_secrets: bool = False) -> dict:
    libs = _libraries(backend)
    cols, uploads = [], {}
    for row in db.list_collections():
        rule = row["rule"]
        lib = libs.get(str(rule.get("library")), {})
        cols.append({"rule": rule, "library_name": lib.get("name"), "library_type": lib.get("type")})
        pid = (rule.get("poster") or {}).get("upload_id")
        if pid and pid not in uploads and re.fullmatch(r"[0-9a-f]{16}", pid):
            path = poster_service.upload_dir() / f"{pid}.jpg"
            if path.exists():
                uploads[pid] = base64.b64encode(path.read_bytes()).decode()

    settings: dict = {}
    hidden = [str(k) for k in (db.get_setting("hidden_libraries") or [])]
    settings["hidden_libraries"] = [libs[k]["name"] for k in hidden if k in libs]
    settings[home_screen.KEY] = {libs[k]["name"]: v for k, v in (db.get_setting(home_screen.KEY) or {}).items() if k in libs}
    for svc in ("radarr", "sonarr"):
        cur = dict(db.get_setting(svc) or {})
        if cur:
            if not include_secrets:
                cur.pop("api_key", None)
            settings[svc] = cur
    for k in PLAIN_SETTINGS:
        v = db.get_setting(k)
        if v is not None:
            settings[k] = v
    if db.get_setting(arr_memory.KEY):
        settings[arr_memory.KEY] = db.get_setting(arr_memory.KEY)
    auto = auto_settings()
    settings["auto_backup"] = {k: auto[k] for k in AUTO_DEFAULTS}
    # Automatic franchises, per library (with the ones you removed, so they stay gone)
    settings["franchises"] = [
        {"library": key, "library_name": libs.get(key, {}).get("name"), "library_type": libs.get(key, {}).get("type"),
         "settings": {k: v for k, v in s.items() if k in franchises.DEFAULTS}}
        for key, s in (db.get_setting("franchises") or {}).items()]
    told = notify.settings()
    settings[notify.KEY] = {"on": told["on"], **({"url": told["url"]} if include_secrets and told["url"] else {})}
    if include_secrets:
        if db.get_setting("webhook_token"):
            settings["webhook_token"] = db.get_setting("webhook_token")
        for k in SECRET_SETTINGS:
            v = db.get_setting(k)
            if v:
                settings[k] = v
    return {
        "kind": KIND, "version": VERSION, "app": config.APP_NAME, "app_version": config.VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "includes_keys": include_secrets,
        "libraries": libs, "collections": cols, "settings": settings, "poster_uploads": uploads,
    }


def _map_library(entry: dict, old_libs: dict, libs: dict) -> Optional[str]:
    """Find the library this collection belongs to on the current server."""
    key = str(entry["rule"].get("library", ""))
    name = (entry.get("library_name") or (old_libs.get(key) or {}).get("name") or "").strip().lower()
    typ = entry.get("library_type") or (old_libs.get(key) or {}).get("type")
    if not libs:
        return key or None
    if name:
        same = [k for k, l in libs.items() if l["name"].strip().lower() == name and (not typ or l["type"] == typ)]
        if key in same:
            return key
        if same:
            return same[0]
    if key in libs and not name and (not typ or libs[key]["type"] == typ):
        return key
    return None


def _keep_order(restored: list[dict]) -> None:
    """Put restored collections in their arranged order.

    In a library that's already arranged they go after the ones there, so nothing in Plex has to move."""
    by_lib: dict = {}
    for row in restored:
        if rules._ARRANGED.match(row["rule"].get("sort_title") or ""):
            by_lib.setdefault(row["rule"]["library"], []).append(row)
    ids = {row["id"] for row in restored}
    for lib, rows in by_lib.items():
        used = [int(c["rule"]["sort_title"][1:4]) for c in db.list_collections()
                if c["id"] not in ids and str(c["rule"]["library"]) == str(lib)
                and rules._ARRANGED.match(c["rule"].get("sort_title") or "")]
        if not used:
            continue  # nothing arranged here: their own numbers still fit
        rows.sort(key=lambda r: r["rule"]["sort_title"].lower())
        for pos, row in enumerate(rows, start=max(used) + 1):
            rule = dict(row["rule"], sort_title=rules.position_sort_title(pos, row["rule"]["name"]), position=pos)
            db.update_collection(row["id"], rule)


def _restore_franchises(entries: list, old_libs: dict, libs: dict, replace: bool) -> bool:
    done = False
    for e in entries:
        if not isinstance(e, dict) or not isinstance(e.get("settings"), dict):
            continue
        lib = _map_library({**e, "rule": {"library": e.get("library")}}, old_libs, libs)
        if not lib:
            continue
        s = e["settings"]
        try:
            franchises.save_settings(lib, s)
        except (TypeError, ValueError):
            continue
        all_ = db.get_setting("franchises") or {}
        cur = all_[str(lib)]
        gone = [str(x) for x in s.get("exclude") or [] if str(x).isdigit()]
        cur["exclude"] = list(dict.fromkeys(([] if replace else cur["exclude"]) + gone))
        # Next automatic check in a week, not right away: a restore shouldn't start building in Plex.
        cur["last_scan"] = time.time()
        db.set_setting("franchises", all_)
        done = True
    return done


def restore(data: dict, backend: Optional[Backend], mode: str = "merge", with_settings: bool = True) -> dict:
    if not isinstance(data, dict) or data.get("kind") != KIND:
        raise BackupError("That isn't a Shelfwise backup file.")
    if int(data.get("version") or 0) > VERSION:
        raise BackupError("This backup is from a newer Shelfwise. Update the container first.")
    libs = _libraries(backend)
    old_libs = data.get("libraries") or {}

    # poster images first, so restored rules can point at them
    for pid, b64 in (data.get("poster_uploads") or {}).items():
        if re.fullmatch(r"[0-9a-f]{16}", str(pid)) and isinstance(b64, str) and len(b64) < MAX_UPLOAD_BYTES * 2:
            try:
                (poster_service.upload_dir() / f"{pid}.jpg").write_bytes(base64.b64decode(b64))
            except (ValueError, OSError):
                pass

    if mode == "replace":
        for row in db.list_collections():
            db.delete_collection(row["id"])
            poster_service.forget(row["id"])
            originals.forget(row["id"])

    have = {(c["rule"]["library"], c["rule"]["name"].lower()) for c in db.list_collections()}
    added, skipped, rows = [], [], []
    for entry in data.get("collections") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("rule"), dict):
            continue
        name = entry["rule"].get("name") or "?"
        lib = _map_library(entry, old_libs, libs)
        if not lib:
            lib_name = entry.get("library_name") or (old_libs.get(str(entry["rule"].get("library"))) or {}).get("name") or "?"
            skipped.append({"name": name, "reason": f"no library called “{lib_name}” on this server"})
            continue
        rule = dict(entry["rule"], library=lib)
        try:
            rule = rules.normalize(rule)
        except rules.RuleError as e:
            skipped.append({"name": name, "reason": str(e)})
            continue
        if (lib, rule["name"].lower()) in have:
            skipped.append({"name": name, "reason": "already exists"})
            continue
        # Restored collections arrive as drafts: preview, then "Build drafts".
        rule["draft"] = True
        rule.pop("built_as", None)  # that was about the server the backup came from
        rule.pop("take_over", None)
        rows.append(db.add_collection(rule))
        have.add((lib, rule["name"].lower()))
        added.append(rule["name"])

    _keep_order(rows)

    applied = []
    if with_settings:
        st = data.get("settings") or {}
        names = {str(n).lower() for n in st.get("hidden_libraries") or []}
        if names and libs:
            hidden = [k for k, l in libs.items() if l["name"].lower() in names]
            if len(hidden) < len(libs):
                db.set_setting("hidden_libraries", hidden)
                applied.append("library choices")
        if isinstance(st.get(home_screen.KEY), dict) and libs:
            places = {k: [str(r) for r in v] for n, v in st[home_screen.KEY].items() if isinstance(v, list)
                      for k, l in libs.items() if l["name"].lower() == str(n).lower()}
            if places:
                db.set_setting(home_screen.KEY, {**(db.get_setting(home_screen.KEY) or {}), **places})
                applied.append("places on the Home screen")
        for svc in ("radarr", "sonarr"):
            if isinstance(st.get(svc), dict):
                cur = dict(db.get_setting(svc) or {})
                new = dict(st[svc])
                if not new.get("api_key"):
                    new.pop("api_key", None)
                cur.update(new)
                db.set_setting(svc, cur)
                applied.append(svc.title())
        if isinstance(st.get("default_poster"), str):
            try:
                db.set_setting("default_poster", json.dumps(rules.clean_default_poster(json.loads(st["default_poster"]))))
                applied.append(PLAIN_SETTINGS["default_poster"])
            except ValueError:
                pass
        times = {k: st[k] for k in ("build_time", "build_day") if st.get(k) is not None}
        if times:
            schedule.save(times)
            applied.append(PLAIN_SETTINGS["build_time"])
        if re.fullmatch(r"[A-Za-z]{2}", str(st.get("watch_region") or "")):
            db.set_setting("watch_region", st["watch_region"].upper())
            applied.append(PLAIN_SETTINGS["watch_region"])
        if isinstance(st.get("franchises"), list) and _restore_franchises(st["franchises"], old_libs, libs, mode == "replace"):
            applied.append("automatic franchises")
        if isinstance(st.get(arr_memory.KEY), dict) and arr_memory.restore(st[arr_memory.KEY]):
            applied.append("titles already sent to Radarr and Sonarr")
        if isinstance(st.get("auto_backup"), dict):
            set_auto(st["auto_backup"])
            applied.append("automatic backups")
        if isinstance(st.get(notify.KEY), dict):
            try:
                notify.save(st[notify.KEY].get("url") or None, st[notify.KEY].get("on") or {})
                applied.append("notifications")
            except notify.NotifyError:
                pass
        # The webhook address, so Radarr and Sonarr keep working. One already in use here stays.
        if isinstance(st.get("webhook_token"), str) and len(st["webhook_token"]) >= 16 and not db.get_setting("webhook_log"):
            db.set_setting("webhook_token", st["webhook_token"])
            applied.append("webhook address")
        keys = [k for k in SECRET_SETTINGS if st.get(k)]
        for k in keys:
            db.set_setting(k, st[k])
        if keys:
            applied.append("API keys")
    return {"added": len(added), "skipped": skipped, "settings": applied, "names": added[:50]}


def filename() -> str:
    return time.strftime("shelfwise-backup-%Y-%m-%d.json")


# ---- backups saved in the appdata folder ----------------------------------------------

import json  # noqa: E402
import os  # noqa: E402

AUTO_DEFAULTS = {"schedule": "off", "keep": 10}
AUTO_SCHEDULES = {"off": None, "daily": 86400, "weekly": 7 * 86400}
_FILE = re.compile(r"^shelfwise-backup-[\w.-]+\.json$")


def folder():
    d = config.CONFIG_DIR / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def auto_settings() -> dict:
    cur = {**AUTO_DEFAULTS, **(db.get_setting("auto_backup") or {})}
    cur.setdefault("last", None)
    cur["keep"] = max(1, min(int(cur.get("keep") or 10), 100))
    if cur["schedule"] not in AUTO_SCHEDULES:
        cur["schedule"] = "off"
    return cur


def set_auto(values: dict) -> dict:
    cur = auto_settings()
    if values.get("schedule") in AUTO_SCHEDULES:
        cur["schedule"] = values["schedule"]
    if str(values.get("keep", "")).isdigit():
        cur["keep"] = max(1, min(int(values["keep"]), 100))
    db.set_setting("auto_backup", {**{k: cur[k] for k in AUTO_DEFAULTS}, "last": cur.get("last")})
    return auto_settings()


def save_to_folder(backend: Optional[Backend], auto: bool = False) -> dict:
    """Write a backup (keys included: the folder is as private as the database) and prune old ones."""
    data = export(backend, include_secrets=True)
    name = time.strftime("shelfwise-backup-%Y-%m-%d-%H%M%S") + ("-auto" if auto else "") + ".json"
    path = folder() / name
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    os.replace(tmp, path)
    if auto:
        cur = auto_settings()
        db.set_setting("auto_backup", {**{k: cur[k] for k in AUTO_DEFAULTS}, "last": time.time()})
        autos = sorted((f for f in folder().glob("shelfwise-backup-*-auto.json")), key=lambda f: f.name, reverse=True)
        for old in autos[cur["keep"]:]:
            old.unlink(missing_ok=True)
    return {"name": name, "size": path.stat().st_size, "collections": len(data["collections"])}


def list_folder() -> list[dict]:
    out = []
    for f in sorted(folder().glob("shelfwise-backup-*.json"), key=lambda f: f.stat().st_mtime, reverse=True):
        st = f.stat()
        out.append({"name": f.name, "size": st.st_size, "modified": st.st_mtime, "auto": f.name.endswith("-auto.json")})
    return out


def folder_file(name: str):
    if not _FILE.match(name or "") or "/" in name or ".." in name:
        raise BackupError("Unknown backup file.")
    path = folder() / name
    if not path.exists():
        raise BackupError("That backup file is gone.")
    return path


def read_folder_file(name: str) -> dict:
    try:
        return json.loads(folder_file(name).read_text())
    except ValueError:
        raise BackupError("That backup file is damaged.")


def auto_due() -> bool:
    cur = auto_settings()
    every = AUTO_SCHEDULES.get(cur["schedule"])
    return bool(every) and time.time() - float(cur.get("last") or 0) >= every
