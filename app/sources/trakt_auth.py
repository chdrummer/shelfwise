"""Trakt sign-in with the device code flow (type a short code at trakt.tv/activate).

Tokens live in the settings table and are refreshed before they run out.
"""
from __future__ import annotations

import threading
import time
from typing import Optional

import httpx

from .. import config, db

API = "https://api.trakt.tv"
TIMEOUT = 20
REDIRECT = "urn:ietf:wg:oauth:2.0:oob"
UA = {"User-Agent": f"{config.APP_NAME}/{config.VERSION}", "Content-Type": "application/json",
      "trakt-api-version": "2"}

_lock = threading.Lock()
_pending: dict = {}  # the device code being waited on


class TraktAuthError(Exception):
    pass


def _creds() -> tuple[str, str]:
    cid = db.get_setting("trakt_client_id", "") or ""
    secret = db.get_setting("trakt_client_secret", "") or ""
    if not cid:
        raise TraktAuthError("Add your Trakt Client ID first.")
    if not secret:
        raise TraktAuthError("Add your Trakt Client Secret first (it's on the same Trakt app page as the Client ID).")
    return cid, secret


def _post(path: str, body: dict, client=None) -> httpx.Response:
    c = client or httpx
    try:
        return c.post(f"{API}{path}", json=body, headers=UA, timeout=TIMEOUT)
    except httpx.HTTPError as e:
        raise TraktAuthError(f"Couldn't reach Trakt from the container ({e.__class__.__name__}).")


def status() -> dict:
    auth = db.get_setting("trakt_auth") or {}
    return {"signed_in": bool(auth.get("access_token")), "user": auth.get("user"),
            "has_secret": bool(db.get_setting("trakt_client_secret"))}


def start(client=None) -> dict:
    cid, _ = _creds()
    r = _post("/oauth/device/code", {"client_id": cid}, client)
    if r.status_code in (401, 403):
        raise TraktAuthError("Trakt rejected the Client ID.")
    if r.status_code >= 400:
        raise TraktAuthError(f"Trakt answered with an error ({r.status_code}).")
    d = r.json()
    with _lock:
        _pending.clear()
        _pending.update(device_code=d["device_code"], interval=int(d.get("interval") or 5),
                        expires=time.time() + int(d.get("expires_in") or 600), next=0.0)
    return {"code": d["user_code"], "url": d.get("verification_url") or "https://trakt.tv/activate",
            "interval": int(d.get("interval") or 5), "expires_in": int(d.get("expires_in") or 600)}


def _save_tokens(tok: dict, user: Optional[str] = None):
    auth = db.get_setting("trakt_auth") or {}
    created = float(tok.get("created_at") or time.time())
    auth.update(access_token=tok["access_token"], refresh_token=tok.get("refresh_token"),
                expires_at=created + float(tok.get("expires_in") or 86400),
                lifetime=float(tok.get("expires_in") or 86400))
    if user:
        auth["user"] = user
    db.set_setting("trakt_auth", auth)


def _username(token: str, cid: str, client=None) -> Optional[str]:
    c = client or httpx
    try:
        r = c.get(f"{API}/users/settings", headers={**UA, "trakt-api-key": cid,
                                                    "Authorization": f"Bearer {token}"}, timeout=TIMEOUT)
        if r.status_code == 200:
            u = r.json().get("user") or {}
            return u.get("username") or (u.get("ids") or {}).get("slug")
    except httpx.HTTPError:
        pass
    return None


def poll(client=None) -> dict:
    """Check once whether the code was entered. Returns {state: waiting|done|expired|denied}."""
    cid, secret = _creds()
    with _lock:
        p = dict(_pending)
    if not p:
        return {"state": "expired"}
    if time.time() > p["expires"]:
        return {"state": "expired"}
    if time.time() < p["next"]:
        return {"state": "waiting"}
    r = _post("/oauth/device/token", {"code": p["device_code"], "client_id": cid, "client_secret": secret}, client)
    with _lock:
        _pending["next"] = time.time() + p["interval"] - 0.5
    if r.status_code == 200:
        tok = r.json()
        _save_tokens(tok, _username(tok["access_token"], cid, client))
        with _lock:
            _pending.clear()
        return {"state": "done", **status()}
    if r.status_code == 400:
        return {"state": "waiting"}
    if r.status_code == 429:
        with _lock:
            _pending["interval"] = p["interval"] + 1
        return {"state": "waiting"}
    if r.status_code == 401:
        raise TraktAuthError("Trakt rejected the Client Secret. Copy it again from your Trakt app.")
    if r.status_code == 418:
        return {"state": "denied"}
    return {"state": "expired"}  # 404 invalid, 409 used, 410 expired


def token(client=None) -> Optional[str]:
    """A valid access token, refreshed if it's close to running out. None if not signed in."""
    auth = db.get_setting("trakt_auth") or {}
    if not auth.get("access_token"):
        return None
    lifetime = float(auth.get("lifetime") or 86400)
    margin = min(lifetime * 0.25, 86400)
    if time.time() < float(auth.get("expires_at") or 0) - margin:
        return auth["access_token"]
    with _lock:
        auth = db.get_setting("trakt_auth") or {}
        if time.time() < float(auth.get("expires_at") or 0) - margin:
            return auth["access_token"]
        try:
            cid, secret = _creds()
        except TraktAuthError:
            return auth["access_token"]
        r = _post("/oauth/token", {"refresh_token": auth.get("refresh_token"), "client_id": cid,
                                   "client_secret": secret, "redirect_uri": REDIRECT,
                                   "grant_type": "refresh_token"}, client)
        if r.status_code == 200:
            _save_tokens(r.json())
            return (db.get_setting("trakt_auth") or {}).get("access_token")
        if r.status_code in (400, 401):
            if time.time() > float(auth.get("expires_at") or 0):
                raise TraktAuthError("Your Trakt sign-in ran out. Sign in to Trakt again in Settings.")
        return auth["access_token"]


def sign_out(client=None):
    auth = db.get_setting("trakt_auth") or {}
    if auth.get("access_token"):
        try:
            cid, secret = _creds()
            _post("/oauth/revoke", {"token": auth["access_token"], "client_id": cid, "client_secret": secret}, client)
        except TraktAuthError:
            pass
    db.set_setting("trakt_auth", None)
