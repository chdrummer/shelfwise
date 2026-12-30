"""Plex is off or can't be reached: pages stay quick, and saving still works."""
import socket
import time

import pytest
import requests

from app import db, main, plex_backend, rules
from app.plex_backend import PlexAway, PlexBackend, error_text, is_busy
from fake_plex import FakePlex


@pytest.fixture()
def plex():
    p = FakePlex()
    yield p
    p.close()


@pytest.fixture()
def nowhere():
    """An address where nothing ever answers, like a server that's switched off."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(0)
    fill = []
    for _ in range(4):  # once its queue is full, new connections are ignored
        c = socket.socket()
        c.setblocking(False)
        c.connect_ex(s.getsockname())
        fill.append(c)
    yield f"http://127.0.0.1:{s.getsockname()[1]}"
    for c in fill + [s]:
        c.close()


def _took(f):
    t = time.time()
    out = f()
    return time.time() - t, out


def _rule(name, **kw):
    return {"name": name, "library": "1", "sources": [{"type": "plex", "filters": {"genres": ["Comedy"]}}], **kw}


# ---- pages stay quick
def test_only_the_first_request_waits(plex, nowhere, monkeypatch):
    monkeypatch.setattr(plex_backend, "CONNECT_TIMEOUT", 1.1)
    b = PlexBackend(plex.url, "t")
    good, b.url = b.url, nowhere
    first, _ = _took(lambda: pytest.raises(requests.ConnectTimeout, b.image, "/library/1"))
    rest, _ = _took(lambda: [pytest.raises(PlexAway, b.image, "/library/1") for _ in range(50)])
    assert 1 <= first < 3 and rest < 0.5
    assert is_busy(PlexAway()) and error_text(PlexAway()).startswith("Couldn't reach Plex")
    # the check in the top bar always really asks, and everything works again after it gets through
    assert not b.reachable()
    b.url = good
    assert b.reachable() and b.session.get(f"{good}/").ok


def test_a_restarting_plex_is_asked_again_at_once(plex):
    b = PlexBackend(plex.url, "t")
    good, b.url = b.url, "http://127.0.0.1:1"  # says no right away
    for _ in range(2):
        with pytest.raises(requests.ConnectionError) as e:
            b.session.get(b.url + "/x", timeout=5)
        assert not isinstance(e.value, PlexAway)
    assert b.session.get(f"{good}/").ok


def test_changes_are_always_tried(plex):
    b = PlexBackend(plex.url, "t")
    b.session._away_until = time.time() + 60
    b.session.put(f"{plex.url}/library/x", timeout=5)
    assert b.session._away_until == 0


# ---- Shelfwise started while Plex was off
def test_started_while_plex_was_off(client, plex, nowhere, monkeypatch):
    monkeypatch.setattr(plex_backend, "CONNECT_TIMEOUT", 1.1)
    db.set_setting("connection", {"mode": "plex", "url": nowhere, "token": "t"})
    main.set_backend(None)
    first, st = _took(lambda: client.get("/api/status").json())
    assert first >= 1 and not st["connected"] and "Couldn't reach Plex" in st["error"]
    rest, codes = _took(lambda: {client.get(p).status_code for p in ("/api/libraries", "/api/server", "/api/libraries/1/options")})
    assert codes == {409} and rest < 0.5
    # Plex is back: a page visit starts another try in the background, and the next one is connected
    db.set_setting("connection", {"mode": "plex", "url": plex.url, "token": "t"})
    monkeypatch.setattr(main, "_connect_again", 0)
    for _ in range(100):
        if client.get("/api/status").json()["connected"]:
            break
        time.sleep(0.05)
    assert client.get("/api/status").json()["error"] is None
    assert client.get("/api/libraries").json()[0]["title"] == "Movies"


def test_scheduled_builds_try_now(client, plex, monkeypatch):
    db.set_setting("connection", {"mode": "plex", "url": "http://127.0.0.1:1", "token": "t"})
    main.set_backend(None)
    assert main.backend(required=False) is None
    db.set_setting("connection", {"mode": "plex", "url": plex.url, "token": "t"})
    assert main.backend(required=False) is None  # a page gets the last answer
    assert main.backend(required=False, wait=True) is not None


def test_signing_in_beats_a_try_that_is_still_running(client, monkeypatch):
    new = object()
    main.set_backend(None)

    def slow():
        main.set_backend(new)
        return "old"
    monkeypatch.setattr(main, "_connect_from_settings", slow)
    assert main._connect() is new and main._backend is new
    main.set_backend(None)


def test_plain_words_when_plex_stops(client, monkeypatch):
    def gone(*a, **k):
        raise requests.ConnectionError("HTTPConnectionPool(host='10.0.0.1') X-Plex-Token=secret")
    monkeypatch.setattr(main.backend(), "foreign", gone)
    r = client.post("/api/in-plex", json={"rules": [_rule("A")]})
    assert r.status_code == 503 and r.json()["detail"] == "Couldn't reach Plex. Check that it's running."


# ---- Save and build
def test_save_and_build_without_plex_saves_and_says_so(client):
    done = client.post("/api/collections", json={"rule": _rule("Built"), "build": True}).json()
    assert done["result"]["status"] == "ok"
    db.set_setting("connection", {"mode": "plex", "url": "http://127.0.0.1:1", "token": "t"})
    main.set_backend(None)
    new = client.post("/api/collections", json={"rule": _rule("New"), "build": True})
    assert new.status_code == 200
    msg = new.json()["result"]["message"]
    assert msg.startswith("Saved, but not built yet. Couldn't reach Plex") and msg.endswith("Shelfwise will try again by itself.")
    changed = client.put(f"/api/collections/{done['id']}", json={"rule": {**done["rule"], "summary": "hi"}, "build": True}).json()
    assert changed["result"]["status"] == "error" and db.get_collection(done["id"])["rule"]["summary"] == "hi"
    # both are tried again a bit later, also the one that was built today
    assert {new.json()["id"], done["id"]} <= set(rules.due_collections(time.time() + 20 * 60))
    by_hand = client.post("/api/collections", json={"rule": _rule("By hand", schedule="manual"), "build": True}).json()
    assert by_hand["result"]["message"].endswith("Build it again later.")


def test_save_and_build_when_plex_stops_answering(client, monkeypatch):
    b = main.backend()

    def gone(*a, **k):
        raise requests.ConnectionError("no")
    monkeypatch.setattr(b, "apply", gone)
    r = client.post("/api/collections", json={"rule": _rule("New"), "build": True}).json()
    assert r["result"]["message"] == ("Saved, but not built yet. Couldn't reach Plex. Check that it's running. "
                                      "Shelfwise will try again by itself.")


# ---- names
def test_cannot_rename_onto_another_collection(client):
    a, b = (client.post("/api/collections", json={"rule": _rule(n)}).json() for n in ("Action", "Comedy"))
    r = client.put(f"/api/collections/{b['id']}", json={"rule": {**b["rule"], "name": " action "}})
    assert r.status_code == 400 and "already have a collection called “action”" in r.json()["detail"]
    assert db.get_collection(b["id"])["rule"]["name"] == "Comedy"
    # its own name in other letters, a free name, and the same name in another library are all fine
    for change in ({"name": "COMEDY"}, {"name": "Funny"}, {"name": "Action", "library": "2"}):
        assert client.put(f"/api/collections/{b['id']}", json={"rule": {**b["rule"], **change}}).status_code == 200
    # two that share a name from before can still be edited
    twin = db.add_collection(a["rule"])
    assert client.put(f"/api/collections/{twin['id']}", json={"rule": {**twin["rule"], "summary": "x"}}).status_code == 200


def test_says_when_the_old_name_is_still_in_plex(client, monkeypatch):
    a = client.post("/api/collections", json={"rule": _rule("Old"), "build": True}).json()
    monkeypatch.setattr(main.backend(), "delete_collection", lambda *x: 1 / 0)
    r = client.put(f"/api/collections/{a['id']}", json={"rule": {**a["rule"], "name": "New"}, "remove_old": True}).json()
    assert "still in Plex" in r["note"] and r["rule"]["name"] == "New"
