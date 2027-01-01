"""Discord notifications: what happened while nobody was looking.

Everything is decided once per scheduled look (every 5 minutes), after the builds that were due, and goes
out as one message. What was already told is kept in the setting `discord_state`, so a problem is sent
once and not at every build. If Discord can't be reached, the same news is tried again at the next look."""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from typing import Optional

import httpx

from . import config, db, schedule, seasons

log = logging.getLogger("shelfwise.notify")

KEY, STATE = "discord", "discord_state"
KINDS = {  # what someone can turn on -> on by default
    "problems": True, "summary": True, "seasons": True, "arr": False, "update": False}
_URL = re.compile(r"^https://(?:\w+\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\d+/[\w-]+(?:\?thread_id=\d+)?$")
ICON = "https://raw.githubusercontent.com/chdrummer/shelfwise/main/app/static/icon.png"
RED, GREEN = 0xE5484D, 0x30A46C  # red only when something fails
FAILS = 2                 # tell about a collection when it fails this often in a row: one retry comes first
PLEX_AWAY = 15 * 60       # a restart or an update of Plex isn't news
UPDATE_EVERY = 6 * 3600
LINES, ROOM = 20, 1300    # per part; Discord takes 6000 characters for all of them together


class NotifyError(Exception):
    pass


# ---- settings -----------------------------------------------------------------------------------

def settings() -> dict:
    s = db.get_setting(KEY) or {}
    on = s.get("on") or {}
    return {"url": s.get("url") or "", "on": {k: bool(on.get(k, d)) for k, d in KINDS.items()}}


def clean_url(url: str) -> str:
    url = str(url or "").strip()
    if url and not _URL.match(url):
        raise NotifyError("That isn't a Discord webhook link. It starts with https://discord.com/api/webhooks/")
    return url


def save(url: Optional[str] = None, on: Optional[dict] = None):
    """url None: keep it, "": turn notifications off."""
    s = settings()
    if url is not None and clean_url(url) != s["url"]:
        s["url"] = clean_url(url)
        db.set_setting(STATE, None)  # start fresh: only news from now on
    if on is not None:
        s["on"].update({k: bool(v) for k, v in on.items() if k in KINDS})
    db.set_setting(KEY, s)
    if s["url"] and not db.get_setting(STATE):
        db.set_setting(STATE, _fresh())


def describe() -> dict:
    """For the Settings page. The link lets anyone post to the channel, so only its end is shown."""
    s, st = settings(), db.get_setting(STATE) or {}
    return {"url": f"…{s['url'][-6:]}" if s["url"] else "", "on": s["on"],
            "last": st.get("sent_at"), "error": st.get("error")}


# ---- sending ------------------------------------------------------------------------------------

def _post(url: str, embeds: list) -> httpx.Response:
    body = {"username": config.APP_NAME, "avatar_url": ICON, "embeds": embeds, "allowed_mentions": {"parse": []}}
    r = httpx.post(url, json=body, timeout=15)
    if r.status_code == 429:  # too many at once: Discord says how long to wait
        try:
            wait = float(r.json().get("retry_after") or 1)
        except (ValueError, AttributeError):
            wait = 1.0
        time.sleep(min(wait, 10))
        r = httpx.post(url, json=body, timeout=15)
    return r


def _why(r: httpx.Response) -> str:
    if r.status_code in (401, 403, 404):
        return "Discord doesn't know this webhook (any more). Make a new one in Discord and paste its link here."
    return f"Discord didn't take the message (error {r.status_code})."


def test(url: str = "") -> str:
    """Send a hello. Uses the typed link, or the saved one."""
    saved = settings()["url"]
    url = clean_url(url) or saved
    if not url:
        raise NotifyError("Paste a webhook link first.")
    try:
        r = _post(url, [_embed("It works", f"{config.APP_NAME} will post here.", GREEN)])
    except httpx.HTTPError as e:
        raise NotifyError(f"Couldn't reach Discord ({e.__class__.__name__}).")
    if not r.is_success:
        raise NotifyError(_why(r))
    if url == saved:
        db.set_setting(STATE, {**(db.get_setting(STATE) or _fresh()), "error": None})
    return "Sent. Look in your Discord channel."


# ---- writing ------------------------------------------------------------------------------------

def _plain(text) -> str:
    """Names as they are: Discord would read *, _ and such as formatting."""
    return re.sub(r"([\\*_~`|<>\[\]()#])", r"\\\1", str(text))


def _embed(title: str, text: str, color: int, footer: str = "") -> dict:
    e = {"title": title, "description": text, "color": color}
    return {**e, "footer": {"text": footer}} if footer else e


def _list(lines: list) -> str:
    """As many lines as fit, then how many more there are."""
    out, used = [], 0
    for n, line in enumerate(lines):
        if n == LINES or used + len(line) > ROOM:
            out.append(f"…and {len(lines) - n} more")
            break
        out.append(line)
        used += len(line) + 1
    return "\n".join(out)


def _count(n: int, word: str) -> str:
    return f"{n:,} {word}{'' if n == 1 else 's'}"


# ---- news ---------------------------------------------------------------------------------------

_lock = threading.Lock()
_sent_titles: list = []      # (service, title) sent to Radarr or Sonarr since the last message
_backup: Optional[dict] = None  # how the last automatic backup went, since the start: {"error"}
_update_looked = 0.0


def sent_to_arr(service: str, titles: list):
    with _lock:
        _sent_titles.extend((service, t) for t in titles)
        del _sent_titles[:-500]


def backup_done(error: Optional[str] = None):
    global _backup
    _backup = {"error": error}


def _live(row: dict) -> bool:
    return row["rule"].get("enabled", True) and not row["rule"].get("draft")


def _season_now(rows: list) -> dict:
    """{id: in season} as each collection was last built."""
    import datetime as dt
    out = {}
    for r in rows:
        s = r["rule"].get("season") or {}
        if s.get("enabled") and _live(r) and r["last_run"] and not r.get("fails"):
            out[str(r["id"])] = seasons.in_season(s, dt.date.fromtimestamp(r["last_run"]))
    return out


def _fresh() -> dict:
    return {"summary_at": time.time(), "seasons": _season_now(db.list_collections()), "told": {}}


def _problems(rows: list, st: dict, new: dict) -> list:
    """Collections that keep failing, and ones that work again."""
    now, by_id = {}, {f"c:{r['id']}": r for r in rows if _live(r)}
    for key, r in by_id.items():
        if (r.get("fails") or 0) >= FAILS:
            m = re.search(r"\(warnings: (.+?)\)(?:,|$)", r["last_message"] or "")
            now[key] = (r["rule"]["name"], (m[1] if m else r["last_message"] or "Unknown error")[:300])
    if _backup and _backup["error"]:
        now["backup"] = ("Automatic backup", _backup["error"][:300])
    told = st.get("told") or {}
    still, fixed = {}, []
    for key, name in told.items():
        if key in now or (key == "backup" and _backup is None) or (key in by_id and by_id[key].get("fails")):
            still[key] = name
        elif key == "backup" or key in by_id:  # not one that was deleted or paused
            fixed.append(name)
    fresh = {k: v for k, v in now.items() if k not in told}
    new["told"] = {**still, **{k: name for k, (name, _) in fresh.items()}}
    out = []
    if fresh:
        why: dict = {}
        for name, msg in fresh.values():
            why.setdefault(msg, []).append(name)
        lines = [f"**{_plain(', '.join(names[:8]))}{f' and {len(names) - 8} more' if len(names) > 8 else ''}**\n{_plain(msg)}"
                 for msg, names in why.items()]
        title = "The automatic backup failed" if set(fresh) == {"backup"} else (
            f"Couldn't build {_count(len(fresh) - ('backup' in fresh), 'collection')}")
        out.append(_embed(title, _list(lines), RED, f"{config.APP_NAME} keeps trying and says when it works again"))
    if fixed:
        out.append(_embed("Working again", _list([_plain(n) for n in sorted(fixed)]), GREEN))
    return out


def _plex(answers: bool, st: dict, new: dict, on: bool) -> list:
    since = st.get("plex_since")
    if answers:
        new["plex_since"], new["plex_told"] = None, False
        return [_embed("Plex is answering again", "Builds go on as planned.", GREEN)] if on and st.get("plex_told") else []
    new["plex_since"] = since = since or time.time()
    if on and not st.get("plex_told") and time.time() - since >= PLEX_AWAY:
        new["plex_told"] = True
        return [_embed("Can't reach Plex", f"It hasn't answered since <t:{int(since)}:t>. Builds wait until it does.", RED)]
    return []


def _seasons(rows: list, st: dict, new: dict) -> list:
    was = st.get("seasons") or {}
    now = _season_now(rows)
    ids = {str(r["id"]) for r in rows}
    new["seasons"] = {**{k: v for k, v in was.items() if k in ids}, **now}
    lines = []
    for r in rows:
        k = str(r["id"])
        if k not in now or was.get(k) in (None, now[k]):
            continue
        s, name = r["rule"]["season"], _plain(r["rule"]["name"])
        if now[k]:
            until = seasons.describe(s).split(" – ")[1]
            lines.append(f"**{name}** is in season{', and on your Home screen' if s.get('pin', True) else ''} until {until}")
        else:
            back = seasons.next_start(s)
            when = f" until {back.strftime('%b')} {back.day}" if back else ""
            did = {"delete": "is out of Plex", "hide": "is off your Home screen"}.get(s.get("outside", "hide"))
            lines.append(f"**{name}** {did}{when}" if did else f"**{name}** is out of season{when}")
    return [_embed("Seasonal collections", _list(lines), GREEN)] if lines else []


def _summary(rows: list, st: dict, new: dict, on: bool) -> list:
    """Once a day, after the daily builds: what changed since the last one."""
    since, slot = st.get("summary_at") or time.time(), schedule.last_slot("daily")
    if slot <= since:
        return []
    new["summary_at"] = time.time()
    if not on:
        return []
    total: dict = {}
    for h in db.changes():  # newest first
        if h["at"] <= since:
            continue
        t = total.setdefault(h["collection_id"], {"name": json.loads(h["rule"])["name"], "size": h["total"],
                                                  "new": False, "plus": 0, "minus": 0, "titles": []})
        t["new"] |= bool(h["new"])
        t["plus"] += h["n_added"]
        t["minus"] += h["n_removed"]
        t["titles"] += [x[1] for x in json.loads(h["added"]) if x[1]]
    if not total:
        return []
    lines = []
    for t in sorted(total.values(), key=lambda t: (not t["new"], -t["plus"] - t["minus"], t["name"].lower())):
        if t["new"]:
            lines.append(f"**{_plain(t['name'])}** is new, with {_count(t['size'], 'title')}")
            continue
        counts = " ".join(x for x in (f"+{t['plus']}" if t["plus"] else "", f"−{t['minus']}" if t["minus"] else "") if x)
        names = f": {_plain(', '.join(t['titles']))}" if 0 < t["plus"] == len(t["titles"]) <= 3 else ""
        lines.append(f"**{_plain(t['name'])}** {counts}{names}")
    built = sum(1 for r in rows if (r["last_run"] or 0) > since)
    return [_embed(f"{_count(len(total), 'collection')} changed", _list(lines), GREEN,
                   f"{_count(max(built, len(total)), 'collection')} built since the last summary")]


def _arr(titles: list) -> list:
    out = []
    for service in ("radarr", "sonarr"):
        mine = list(dict.fromkeys(t for s, t in titles if s == service))
        if mine:
            out.append(_embed(f"Sent {_count(len(mine), 'movie' if service == 'radarr' else 'show')} to {service.title()}",
                              _list([_plain(t) for t in mine]), GREEN))
    return out


def _update(st: dict, new: dict) -> list:
    global _update_looked
    if time.time() - _update_looked < UPDATE_EVERY:
        return []
    _update_looked = time.time()
    from . import updates
    u = updates.check()
    if u["state"] == "current":
        new["update"] = None
    if u["state"] != "behind" or st.get("update") == (u["latest"] or "dev"):
        return []
    new["update"] = u["latest"] or "dev"
    title = f"{config.APP_NAME} {u['latest']} is out" if u["latest"] else f"There's a newer test build of {config.APP_NAME}"
    return [_embed(title, f"[What's new]({u['url']})\nIn Unraid: Docker › Check for Updates", GREEN)]


def look(plex_answers: bool = True):
    """Send what's new since the last look."""
    global _update_looked
    s, st = settings(), db.get_setting(STATE)
    with _lock:
        titles = list(_sent_titles)
    if not s["url"] or (st or {}).get("error"):  # off, or the webhook is gone: wait for a new link
        with _lock:
            _sent_titles.clear()
        return
    st, on, rows = st or _fresh(), s["on"], db.list_collections()
    new = dict(st)
    embeds = _plex(plex_answers, st, new, on["problems"])
    if on["problems"]:
        embeds += _problems(rows, st, new)
    else:
        new["told"] = {}
    if plex_answers:
        season = _seasons(rows, st, new)
        embeds += (season if on["seasons"] else []) + _summary(rows, st, new, on["summary"])
    if on["arr"]:
        embeds += _arr(titles)
    if on["update"]:
        embeds += _update(st, new)
    if embeds:
        try:
            r = _post(s["url"], embeds)
        except httpx.HTTPError as e:
            log.warning("Couldn't reach Discord, trying again later: %s", e.__class__.__name__)
            _update_looked = 0.0
            return
        if r.status_code >= 500 or r.status_code == 429:
            log.warning("Discord is having trouble (error %s), trying again later", r.status_code)
            _update_looked = 0.0
            return
        if r.is_success:
            new["sent_at"] = time.time()
            log.info("Sent to Discord: %s", "; ".join(e["title"] for e in embeds))
        else:
            log.warning("Discord notifications stopped: %s", _why(r))
            new = {**st, "error": _why(r)}
    with _lock:
        del _sent_titles[:len(titles)]
    # Someone may have saved another link in the meantime: that one starts fresh.
    if new != st and settings()["url"] == s["url"]:
        db.set_setting(STATE, new)
