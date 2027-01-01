"""Discord notifications: what is sent, once, and never the webhook link itself."""
import datetime as dt
import json
import logging
import time

import httpx
import pytest

from app import db, logs, main, notify, rules, schedule, updates

URL = "https://discord.com/api/webhooks/123456789/abcDEF-ghi_JKL123"


@pytest.fixture()
def discord(client, monkeypatch):
    """A pretend Discord: what it got, and how it answers."""
    class D:
        got, answers = [], []

        def titles(self):
            out = [e["title"] for m in self.got for e in m["embeds"]]
            self.got.clear()
            return out
    d = D()
    d.got, d.answers = [], []

    def post(url, json=None, timeout=None):
        a = d.answers.pop(0) if d.answers else 204
        if isinstance(a, Exception):
            raise a
        if a < 400:
            assert url == URL or "other" in url
            d.got.append(json)
        return httpx.Response(a, json={"retry_after": 0.01} if a == 429 else None)
    monkeypatch.setattr(notify.httpx, "post", post)
    monkeypatch.setattr(notify, "_backup", None)
    monkeypatch.setattr(notify, "_update_looked", 0.0)
    notify._sent_titles.clear()
    client.post("/api/notifications", json={"url": URL})
    return d


def _add(client, name, build=True, **kw):
    return client.post("/api/collections", json={"build": build, "rule": {
        "name": name, "library": "1", "sources": [{"type": "plex", "filters": {"genres": ["Comedy"]}}], **kw}}).json()["id"]


def _state(**kw):
    db.set_setting(notify.STATE, {**db.get_setting(notify.STATE), **kw})


def _fail(cid, message="TMDB isn't answering", times=1):
    for _ in range(times):
        db.record_run(cid, "error", message)


# ---- settings
def test_settings_hide_the_link(client, discord):
    n = client.get("/api/notifications").json()
    assert n["url"] == "…JKL123" and n["on"] == {"problems": True, "summary": True, "seasons": True, "arr": False, "update": False}
    client.post("/api/notifications", json={"url": n["url"], "on": {"arr": True, "nonsense": True}})  # the hidden link comes back as it is
    assert notify.settings()["url"] == URL and notify.settings()["on"]["arr"] and "nonsense" not in notify.settings()["on"]
    client.post("/api/notifications", json={"url": ""})
    assert client.get("/api/notifications").json()["url"] == ""
    notify.look()
    assert discord.got == []


@pytest.mark.parametrize("url", ["http://192.168.1.1/api/webhooks/1/x", "https://evil.example/api/webhooks/1/x", "hello",
                                 "https://discord.com.evil.example/api/webhooks/1/x", "https://discord.com/channels/1/2"])
def test_only_discord_links(client, discord, url):
    assert client.post("/api/notifications", json={"url": url}).status_code == 400
    r = client.post("/api/notifications/test", json={"url": url}).json()
    assert not r["ok"] and "Discord webhook link" in r["message"] and discord.got == []


def test_test_button(client, discord):
    assert client.post("/api/notifications/test", json={"url": "…JKL123"}).json()["ok"]
    m = discord.got[0]
    assert m["username"] == "Shelfwise" and m["allowed_mentions"] == {"parse": []} and m["embeds"][0]["title"] == "It works"
    discord.answers = [404]
    assert "Make a new one" in client.post("/api/notifications/test", json={}).json()["message"]
    discord.answers = [httpx.ConnectError("no")]
    assert "Couldn't reach Discord" in client.post("/api/notifications/test", json={}).json()["message"]
    discord.answers = [429, 204]  # asked to wait: tries once more
    assert client.post("/api/notifications/test", json={}).json()["ok"]


def test_link_never_in_logs_or_plain_backups(client, discord):
    assert "abcDEF" not in logs.clean(f'HTTP Request: POST {URL} "HTTP/1.1 204"')
    assert "abcDEF" not in json.dumps(client.get("/api/backup").json())
    data = client.get("/api/backup?keys=true").json()
    client.post("/api/notifications", json={"url": "", "on": {"seasons": False}})
    out = client.post("/api/restore", json={"data": data}).json()
    assert "notifications" in out["settings"] and notify.settings() == {"url": URL, "on": {**notify.KINDS}}


# ---- problems
def test_a_problem_is_told_once_and_again_when_fixed(client, discord):
    a, b, c = (_add(client, n) for n in ("On Netflix", "On Hulu", "A24"))
    _fail(a)
    notify.look()
    assert discord.got == []  # one hiccup, it's retried first
    _fail(a), _fail(b, times=2), _fail(c, "Couldn't find that list", times=2)
    notify.look()
    e = discord.got[0]["embeds"][0]
    assert e["title"] == "Couldn't build 3 collections"
    assert "**On Netflix, On Hulu**\nTMDB isn't answering" in e["description"] and "**A24**\nCouldn't find that list" in e["description"]
    discord.got.clear()
    _fail(a)
    notify.look()
    assert discord.got == []
    client.post(f"/api/collections/{a}/run")
    client.delete(f"/api/collections/{b}")  # not "fixed", just gone
    notify.look()
    assert discord.got[0]["embeds"][0] | {} == {"title": "Working again", "description": "On Netflix", "color": notify.GREEN}
    discord.got.clear()
    notify.look()
    assert discord.got == []


def test_half_read_lists_say_which_part_failed(client, discord):
    a = _add(client, "Mix")
    for _ in range(2):
        db.record_run(a, "ok", "Updated: 84 items (+0 / -0) (warnings: MDBList: too many requests), poster updated", failed=True)
    notify.look()
    assert discord.got[0]["embeds"][0]["description"] == "**Mix**\nMDBList: too many requests"


def test_paused_ones_and_drafts_are_not_news(client, discord):
    for kw in ({"enabled": False}, {"draft": True}):
        _fail(_add(client, str(kw), build=False, **kw), times=3)
    notify.look()
    assert discord.got == []


def test_plex_away(client, discord):
    notify.look(False)
    assert discord.got == []  # could be a restart
    _state(plex_since=time.time() - 16 * 60)
    notify.look(False), notify.look(False)
    assert discord.titles() == ["Can't reach Plex"]
    notify.look(True), notify.look(True)
    assert discord.titles() == ["Plex is answering again"]


def test_scheduled_look_says_plex_is_away(client, discord, monkeypatch):
    seen = []
    monkeypatch.setattr(notify, "look", seen.append)
    main.scheduled_tick()
    monkeypatch.setattr(main.backend(), "reachable", lambda: False, raising=False)
    main.scheduled_tick()
    monkeypatch.setattr(main, "backend", lambda *a, **k: None)
    main.scheduled_tick()
    db.set_setting("connection", None)
    main.scheduled_tick()  # nothing set up: nothing to say
    assert seen == [True, False, False]


def test_failed_backup(client, discord):
    notify.backup_done("No space left")
    notify.look(), notify.look()
    assert discord.titles() == ["The automatic backup failed"]
    notify.backup_done()
    notify.look()
    assert discord.titles() == ["Working again"]


# ---- the daily summary
def test_summary_after_the_daily_builds(client, discord, monkeypatch):
    a, b = _add(client, "Comedy *Gold*"), _add(client, "Same")
    notify.look()
    assert discord.got == []  # the daily builds haven't been yet
    slot = time.time() + 1
    monkeypatch.setattr(schedule, "last_slot", lambda *a, **k: slot)
    key = ("1", "Comedy *Gold*")
    have = main.backend()._collections[key]
    gone, have[:] = have[0], have[1:] + [next(i.key for i in main.backend().all_items("1") if i.key not in have)]
    client.post(f"/api/collections/{a}/run"), client.post(f"/api/collections/{b}/run")
    _state(summary_at=min(r["at"] for r in db.changes(a)))  # the summary before was right after the first build
    db.connect().execute("DELETE FROM changes WHERE collection_id=?", (b,))
    notify.look(False)
    assert discord.got == []  # Plex is away: the builds are still to come
    notify.look()
    e = discord.got[0]["embeds"][0]
    title = next(i.title for i in main.backend().all_items("1") if i.key == gone)
    assert e["title"] == "1 collection changed" and e["description"] == rf"**Comedy \*Gold\*** +1 −1: {title}"
    assert e["footer"]["text"] == "2 collections built since the last summary"
    discord.got.clear()
    notify.look()
    slot += 86400
    notify.look()
    assert discord.got == []  # nothing changed since: no message


def test_long_summary_fits(client, discord, monkeypatch):
    for n in range(30):
        _add(client, f"Collection number {n} " + "x" * 60)
    _state(summary_at=1.0)
    notify.look()
    e = discord.got[0]["embeds"][0]
    assert e["title"] == "30 collections changed" and "is new, with" in e["description"]
    assert e["description"].endswith(f"…and {30 - e['description'].count(chr(10))} more") and len(e["description"]) < 1500


# ---- the rest
def test_seasons(client, discord, monkeypatch):
    a = _add(client, "Christmas", season={"enabled": True, "start": "12-01", "end": "12-31", "outside": "hide"})
    b = _add(client, "Halloween", season={"enabled": True, "start": "10-01", "end": "10-31", "outside": "delete", "pin": False})
    day = lambda *d: dt.datetime(*d, 12).timestamp()

    def built(when):
        db.connect().execute("UPDATE collections SET last_run=?", (when,))
    built(day(2026, 12, 20))
    client.post("/api/notifications", json={"url": URL.replace("ghi", "other")})  # starts fresh: today's state isn't news
    notify.look()
    assert discord.got == []
    built(day(2027, 1, 2))
    notify.look(), notify.look()
    [m] = discord.got
    assert m["embeds"][0]["description"].startswith("**Christmas** is off your Home screen until Dec 1")
    discord.got.clear()
    built(day(2027, 10, 1))
    notify.look()
    assert discord.got[0]["embeds"][0]["description"] == "**Halloween** is in season until Oct 31"
    discord.got.clear()
    built(day(2027, 11, 1))
    notify.look()
    assert discord.got[0]["embeds"][0]["description"].startswith("**Halloween** is out of Plex until Oct 1")
    assert a and b


def test_sent_to_radarr(client, discord):
    notify.sent_to_arr("radarr", ["Dune (2021)"])
    notify.look()
    assert discord.got == []  # off by default, and not saved up
    client.post("/api/notifications", json={"on": {"arr": True}})
    notify.look()
    assert discord.got == []
    notify.sent_to_arr("radarr", ["Dune (2021)", "Heat (1995)"]), notify.sent_to_arr("sonarr", ["Dark (2017)"])
    notify.look(), notify.look()
    assert discord.titles() == ["Sent 2 movies to Radarr", "Sent 1 show to Sonarr"]


def test_update(client, discord, monkeypatch):
    client.post("/api/notifications", json={"on": {"update": True}})
    found = {"state": "behind", "latest": "9.9.9", "url": "https://github.com/x"}
    monkeypatch.setattr(updates, "check", lambda again=False: found)
    for _ in range(2):
        monkeypatch.setattr(notify, "_update_looked", 0.0)
        notify.look()
    assert discord.titles() == ["Shelfwise 9.9.9 is out"]


# ---- when Discord doesn't answer
def test_tries_again_later(client, discord):
    a = _add(client, "A")
    _fail(a, times=2)
    for answer in (httpx.ConnectTimeout("slow"), 503):
        discord.answers = [answer]
        notify.look()
        assert discord.got == []
    notify.look()
    assert discord.titles() == ["Couldn't build 1 collection"]


def test_stops_when_the_webhook_was_deleted(client, discord, caplog):
    a = _add(client, "A")
    _fail(a, times=2)
    discord.answers = [404]
    with caplog.at_level(logging.WARNING, "shelfwise.notify"):
        notify.look()
    notify.look()
    assert discord.got == [] and "Make a new one" in client.get("/api/notifications").json()["error"]
    client.post("/api/notifications", json={"url": URL.replace("ghi", "other")})
    notify.look()
    assert discord.titles() == ["Couldn't build 1 collection"] and client.get("/api/notifications").json()["error"] is None


def test_red_is_only_for_failures():
    import inspect
    red = [line for line in inspect.getsource(notify).splitlines() if "RED" in line and "_embed(" in line]
    assert len(red) == 2 and "keeps trying" in red[0] and "Can't reach Plex" in red[1]
    assert not hasattr(notify, "CORAL")
