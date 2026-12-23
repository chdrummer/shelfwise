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

from . import config, db, poster_service, rules
from .backend import Backend

KIND = "shelfwise-backup"
VERSION = 1
SECRET_SETTINGS = ("tmdb_key", "trakt_client_id", "trakt_client_secret", "mdblist_key", "trakt_auth")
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
    for svc in ("radarr", "sonarr"):
        cur = dict(db.get_setting(svc) or {})
        if cur:
            if not include_secrets:
                cur.pop("api_key", None)
            settings[svc] = cur
    if include_secrets:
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

    have = {(c["rule"]["library"], c["rule"]["name"].lower()) for c in db.list_collections()}
    added, skipped = [], []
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
        rule.pop("sort_title", None)  # set again by Arrange order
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
        db.add_collection(rule)
        have.add((lib, rule["name"].lower()))
        added.append(rule["name"])

    applied = []
    if with_settings:
        st = data.get("settings") or {}
        names = {str(n).lower() for n in st.get("hidden_libraries") or []}
        if names and libs:
            hidden = [k for k, l in libs.items() if l["name"].lower() in names]
            if len(hidden) < len(libs):
                db.set_setting("hidden_libraries", hidden)
                applied.append("library choices")
        for svc in ("radarr", "sonarr"):
            if isinstance(st.get(svc), dict):
                cur = dict(db.get_setting(svc) or {})
                new = dict(st[svc])
                if not new.get("api_key"):
                    new.pop("api_key", None)
                cur.update(new)
                db.set_setting(svc, cur)
                applied.append(svc.title())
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
