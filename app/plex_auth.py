"""Sign in with Plex (PIN flow) and find the user's servers."""
from __future__ import annotations

import concurrent.futures
import urllib.parse
import uuid

import httpx

from . import config, db

PLEX_TV = "https://plex.tv/api/v2"


def client_id() -> str:
    cid = db.get_setting("client_id")
    if not cid:
        cid = f"shelfwise-{uuid.uuid4()}"
        db.set_setting("client_id", cid)
    return cid


def _headers(token: str | None = None) -> dict:
    h = {
        "Accept": "application/json",
        "X-Plex-Product": config.APP_NAME,
        "X-Plex-Version": config.VERSION,
        "X-Plex-Client-Identifier": client_id(),
        "X-Plex-Device-Name": config.APP_NAME,
    }
    if token:
        h["X-Plex-Token"] = token
    return h


def start_pin(forward_url: str | None = None) -> dict:
    r = httpx.post(f"{PLEX_TV}/pins", params={"strong": "true"}, headers=_headers(), timeout=15)
    r.raise_for_status()
    pin = r.json()
    params = {
        "clientID": client_id(),
        "code": pin["code"],
        "context[device][product]": config.APP_NAME,
    }
    if forward_url:
        params["forwardUrl"] = forward_url
    url = "https://app.plex.tv/auth#?" + urllib.parse.urlencode(params)
    return {"pin_id": pin["id"], "auth_url": url}


def check_pin(pin_id: int) -> str | None:
    r = httpx.get(f"{PLEX_TV}/pins/{int(pin_id)}", headers=_headers(), timeout=15)
    r.raise_for_status()
    return r.json().get("authToken") or None


def _probe(uri: str, token: str) -> bool:
    try:
        r = httpx.get(f"{uri.rstrip('/')}/identity", headers={"X-Plex-Token": token, "Accept": "application/json"},
                      timeout=4, verify=False)
        return r.status_code == 200
    except Exception:
        return False


def discover_servers(user_token: str) -> list[dict]:
    """List servers on the account, each with the best connection that actually answers."""
    r = httpx.get(f"{PLEX_TV}/resources", params={"includeHttps": 1, "includeRelay": 1},
                  headers=_headers(user_token), timeout=20)
    r.raise_for_status()
    servers = []
    for res in r.json():
        if "server" not in (res.get("provides") or ""):
            continue
        token = res.get("accessToken") or user_token
        candidates = []
        conns = sorted(res.get("connections", []),
                       key=lambda c: (c.get("relay", False), not c.get("local", False)))
        for c in conns:
            if c.get("local") and c.get("address") and c.get("port"):
                candidates.append(f"http://{c['address']}:{c['port']}")
            if c.get("uri"):
                candidates.append(c["uri"])
        candidates = list(dict.fromkeys(candidates))
        servers.append({"id": res.get("clientIdentifier"), "name": res.get("name"),
                        "owned": res.get("owned", False), "token": token,
                        "candidates": candidates})

    def best(s):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            ok = list(ex.map(lambda u: _probe(u, s["token"]), s["candidates"]))
        s["url"] = next((u for u, good in zip(s["candidates"], ok) if good), None)
        return s

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        servers = list(ex.map(best, servers))
    servers.sort(key=lambda s: (s["url"] is None, not s["owned"]))
    return servers
