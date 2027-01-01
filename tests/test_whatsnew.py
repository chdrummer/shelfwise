"""The "What's new" window after an update."""
from app import config, db, whatsnew

LOG = """# Changelog

Intro text.

## 0.4.0 (unreleased)

- **Not out yet.** Hidden from releases.

## 0.3.0 (2027-02-01)

- **Big thing.** Long GitHub wording.
  <!-- app: link=#/franchises label="Try it" icon=franchise text="Short app wording." -->
- **Search and sort** by name or size.
- A small fix.

## 0.2.0 (2027-01-01)

Second release.

- **Webhooks.** Rebuild on import.
  <!-- app: link=javascript:alert(1) icon=nope -->

## 0.1.0 (2026-12-24)

- First release.
"""


def setup(monkeypatch, version):
    monkeypatch.setattr(config, "VERSION", version)
    monkeypatch.setattr(whatsnew, "changelog", lambda: whatsnew.parse(LOG))


def test_parse():
    v = whatsnew.parse(LOG)
    assert [x["version"] for x in v] == ["0.4.0", "0.3.0", "0.2.0", "0.1.0"]
    big, sort, small = v[1]["items"]
    assert big == {"title": "Big thing", "text": "Short app wording.", "icon": "franchise", "link": "#/franchises",
                   "label": "Try it", "minor": False}
    assert sort["title"] == "Search and sort by name or size." and sort["minor"]
    assert small["title"] == "A small fix." and small["minor"]
    hook = v[2]["items"][0]
    assert "link" not in hook and hook["icon"] == "spark"  # only in-app links and known icons
    assert v[2]["intro"] == "Second release."


def test_real_changelog_parses():
    v = whatsnew.parse(open("CHANGELOG.md").read())
    assert v and all(e["items"] for e in v)


def test_fresh_install_shows_nothing(client, monkeypatch):
    setup(monkeypatch, "0.3.0")
    db.set_setting("whatsnew_seen", None)
    monkeypatch.setattr(db, "get_setting", lambda k, d=None: None if k in ("connection", "whatsnew_seen") else d)
    monkeypatch.setattr(db, "list_collections", lambda: [])
    saved = {}
    monkeypatch.setattr(db, "set_setting", lambda k, v: saved.__setitem__(k, v))
    assert whatsnew.pending()["show"] is False
    assert saved["whatsnew_seen"] == "0.3.0"


def test_update_from_before_the_window_shows_newest_only(client, monkeypatch):
    setup(monkeypatch, "0.3.0")
    db.set_setting("whatsnew_seen", None)  # demo client is connected
    r = client.get("/api/whatsnew").json()
    assert r["show"] and [v["version"] for v in r["versions"]] == ["0.3.0"]


def test_skipped_versions_are_stacked_and_seen_once(client, monkeypatch):
    setup(monkeypatch, "0.3.0")
    db.set_setting("whatsnew_seen", "0.1.0")
    r = client.get("/api/whatsnew").json()
    assert [v["version"] for v in r["versions"]] == ["0.3.0", "0.2.0"]  # never the unreleased 0.4.0
    client.post("/api/whatsnew/seen")
    assert client.get("/api/whatsnew").json()["show"] is False
    # Settings can still open the notes
    allr = client.get("/api/whatsnew?all=1").json()
    assert [v["version"] for v in allr["versions"]] == ["0.3.0", "0.2.0", "0.1.0"]


def test_dev_builds_never_pop_up(client, monkeypatch):
    setup(monkeypatch, "dev-abc1234")
    db.set_setting("whatsnew_seen", "0.1.0")
    assert client.get("/api/whatsnew").json()["show"] is False
    client.post("/api/whatsnew/seen")
    assert db.get_setting("whatsnew_seen") == "0.1.0"
    assert client.get("/api/whatsnew?all=1").json()["versions"][0]["version"] == "0.4.0"


def test_a_new_install_has_no_news_once_plex_is_connected(client, monkeypatch):
    monkeypatch.setattr(config, "VERSION", "0.4.0")
    conn = db.get_setting("connection")
    db.set_setting("whatsnew_seen", None)
    db.set_setting("connection", None)
    whatsnew.first_start()  # the container starts before anyone has signed in
    db.set_setting("connection", conn or {"mode": "demo"})
    assert client.get("/api/whatsnew").json()["show"] is False
    # someone updating is already connected when it starts, so they still get the news
    db.set_setting("whatsnew_seen", None)
    whatsnew.first_start()
    assert client.get("/api/whatsnew").json()["show"] is True


def test_the_unraid_template_leaves_the_time_zone_to_unraid():
    xml = open("unraid/shelfwise.xml").read()
    assert 'Target="TZ"' not in xml and "America/New_York" not in xml


def test_every_icon_exists():
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    js = (root / "app/static/app.js").read_text().split("const NEWS_ICONS = {")[1].split("\n};")[0]
    known = set(re.findall(r"^  (\w+):", js, re.M))
    assert set(re.findall(r"<!-- app:.*?icon=(\w+)", (root / "CHANGELOG.md").read_text())) <= known
    assert known == whatsnew.ICONS
