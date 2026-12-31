"""Trakt sign-in with the device code flow (type a short code on Trakt's activate page).

Signing in, refreshing and signing out go to auth.trakt.tv; everything else goes to api.trakt.tv.
Newer Trakt apps have no Client Secret, so it's only sent if there is one.

Tokens live in the settings table and are refreshed before they run out.
"""
from __future__ import annotations

import threading
import time
from typing import Optional

import httpx

from .. import config, db

API = "https://api.trakt.tv"
AUTH = "https://auth.trakt.tv"
TIMEOUT = 20
REDIRECT = "urn:ietf:wg:oauth:2.0:oob"
UA = {"User-Agent": f"{config.APP_NAME}/{config.VERSION}", "Content-Type": "application/json",
      "trakt-api-version": "2"}

_lock = threading.Lock()
_pending: dict = {}  # the device code being waited on


class TraktAuthError(Exception):
    pass


def _creds() -> dict:
    cid = db.get_setting("trakt_client_id", "") or ""
    secret = db.get_setting("trakt_client_secret", "") or ""
    if not cid:
        raise TraktAuthError("Add your Trakt Client ID first.")
    return {"client_id": cid, **({"client_secret": secret} if secret else {})}


def _post(path: str, body: dict, client=None) -> httpx.Response:
    c = client or httpx
    try:
        return c.post(f"{AUTH}{path}", json=body, headers={**UA, "trakt-api-key": body["client_id"]}, timeout=TIMEOUT)
    except httpx.HTTPError as e:
        raise TraktAuthError(f"Couldn't reach Trakt from the container ({e.__class__.__name__}).")


def _error(r: httpx.Response) -> str:
    """The short name of what went wrong, like "invalid_grant", if Trakt sent one."""
    try:
        return str(r.json().get("error") or "")
    except (ValueError, AttributeError):
        return ""


def status() -> dict:
    auth = db.get_setting("trakt_auth") or {}
    return {"signed_in": bool(auth.get("access_token")), "user": auth.get("user"),
            "has_secret": bool(db.get_setting("trakt_client_secret"))}


def start(client=None) -> dict:
    r = _post("/oauth/device/code", {"client_id": _creds()["client_id"]}, client)
    if r.status_code in (401, 403):
        raise TraktAuthError("Trakt rejected the Client ID. Check it at developer.trakt.tv/apps, and that your GitHub "
                             "account is linked there: Trakt needs that for every app.")
    if r.status_code >= 400:
        raise TraktAuthError(f"Trakt answered with an error ({r.status_code}).")
    d = r.json()
    with _lock:
        _pending.clear()
        _pending.update(device_code=d["device_code"], interval=int(d.get("interval") or 5),
                        expires=time.time() + int(d.get("expires_in") or 600), next=0.0)
    return {"code": d["user_code"], "url": d.get("verification_url") or f"{AUTH}/activate",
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
    creds = _creds()
    with _lock:
        p = dict(_pending)
    if not p:
        return {"state": "expired"}
    if time.time() > p["expires"]:
        return {"state": "expired"}
    if time.time() < p["next"]:
        return {"state": "waiting"}
    r = _post("/oauth/device/token", {"code": p["device_code"], **creds}, client)
    with _lock:
        _pending["next"] = time.time() + p["interval"] - 0.5
    if r.status_code == 200:
        tok = r.json()
        _save_tokens(tok, _username(tok["access_token"], creds["client_id"], client))
        with _lock:
            _pending.clear()
        return {"state": "done", **status()}
    why = _error(r)
    if r.status_code == 429 or why == "slow_down":
        with _lock:
            _pending["interval"] = p["interval"] + 5
        return {"state": "waiting"}
    if r.status_code == 401 or why == "invalid_client":
        raise TraktAuthError("Trakt rejected the Client Secret. Copy it again from your Trakt app, or leave it empty if "
                             "the app doesn't have one." if creds.get("client_secret") else
                             "Trakt didn't accept the Client ID on its own. If your Trakt app has a Client Secret, add it too.")
    if r.status_code == 418 or why == "access_denied":
        return {"state": "denied"}
    if r.status_code == 400 and why != "expired_token":
        return {"state": "waiting"}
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
            creds = _creds()
        except TraktAuthError:
            return auth["access_token"]
        r = _post("/oauth/token", {"refresh_token": auth.get("refresh_token"), **creds, "redirect_uri": REDIRECT,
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
            _post("/oauth/revoke", {"token": auth["access_token"], **_creds()}, client)
        except TraktAuthError:
            pass
    db.set_setting("trakt_auth", None)
