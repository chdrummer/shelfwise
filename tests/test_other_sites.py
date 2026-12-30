"""Other websites can't send commands to Shelfwise through someone's browser."""
import re
from pathlib import Path

import pytest

from app import db, main

HOST = "testserver"


def _disconnect(client, **headers):
    code = client.post("/api/disconnect", headers=headers).status_code
    still = db.get_setting("connection") is not None
    assert still == (code != 200)
    db.set_setting("connection", {"mode": "demo"})
    return code


@pytest.mark.parametrize("headers", [
    {"origin": "https://evil.example"},
    {"origin": "null"},
    {"origin": f"http://{HOST}:7878"},                       # another app on the same server
    {"origin": f"http://{HOST}", "sec-fetch-site": "cross-site"},
    {"sec-fetch-site": "same-site"},
    {"origin": f"https://{HOST}.evil.example"},
])
def test_other_sites_are_blocked(client, headers):
    assert _disconnect(client, **headers) == 403


@pytest.mark.parametrize("headers", [
    {},                                                                       # a script
    {"origin": f"http://{HOST}"},                                             # a page from before the update
    {"origin": "https://plex.example.com", "sec-fetch-site": "same-origin"},  # behind a proxy with https
    {"origin": "http://shelfwise.lan", "x-shelfwise": "1"},                   # behind a proxy that changes Host
    {"sec-fetch-site": "none"},
])
def test_our_pages_and_scripts_still_work(client, headers):
    assert _disconnect(client, **headers) == 200


def test_every_kind_of_change_and_plain_text(client):
    evil = {"origin": "https://evil.example"}
    assert client.delete("/api/collections/1", headers=evil).status_code == 403
    assert client.put("/api/collections/1", json={}, headers=evil).status_code == 403
    r = client.post("/api/setup/manual", content='{"url": "http://evil", "token": "x"}',
                    headers={**evil, "content-type": "text/plain"})
    assert r.status_code == 403 and "own pages" in r.json()["detail"]


def test_a_site_cannot_get_permission_for_our_header(client):
    r = client.options("/api/disconnect", headers={"origin": "https://evil.example", "access-control-request-method": "POST",
                                                   "access-control-request-headers": "x-shelfwise"})
    assert r.status_code >= 400 and not any(h.startswith("access-control-allow") for h in r.headers)


def test_reading_pages_and_webhooks_are_not_touched(client):
    evil = {"origin": "https://evil.example", "sec-fetch-site": "cross-site"}
    assert client.get("/", headers=evil).status_code == 200  # a link to Shelfwise
    path = client.get("/api/webhooks").json()["path"]
    assert client.post(path, json={"eventType": "Test"}, headers=evil).status_code == 200


def test_every_request_from_our_pages_has_the_header():
    js = (Path(main.__file__).parent / "static" / "app.js").read_text()
    calls = [js[m.start():m.start() + 200] for m in re.finditer(r"\bfetch\(", js)]
    assert calls and all("X-Shelfwise" in c for c in calls)
