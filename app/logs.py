"""Shelfwise's log, also kept on disk in the appdata folder.

/config/logs/shelfwise.log rolls over at 1 MB and keeps four older files, so it never takes more
than about 5 MB. Keys, tokens and the webhook secret are blanked out of every line, on disk and in
the container log, so a log can be attached to a bug report as it is.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import config

FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
MAX_BYTES = 1_000_000
BACKUPS = 4
HIDDEN = "[hidden]"

# Patterns that look like secrets wherever they appear.
PATTERNS = [
    (re.compile(r"(X-Plex-Token[=:]\s*)[\w\-]+", re.I), r"\1" + HIDDEN),
    (re.compile(r"((?:api_?key|apikey|token|client_secret|access_token|refresh_token)[\"']?\s*[=:]\s*[\"']?)[\w\-.]{6,}", re.I),
     r"\1" + HIDDEN),
    (re.compile(r"(Bearer\s+)[\w\-.]+", re.I), r"\1" + HIDDEN),
    (re.compile(r"(/api/webhook/)[\w\-]+"), r"\1" + HIDDEN),
    (re.compile(r"(/api/(?:v\d+/)?webhooks/)\d+/[\w\-]+"), r"\1" + HIDDEN),  # Discord
]
_SETTING_SECRETS = ("tmdb_key", "trakt_client_id", "trakt_client_secret", "mdblist_key", "webhook_token")


def folder() -> Path:
    return Path(config.CONFIG_DIR) / "logs"


class Redact(logging.Filter):
    """Blanks out known secrets (the values saved in Settings) and anything shaped like one."""

    def __init__(self):
        super().__init__()
        self._values: list = []
        self._loaded = 0.0
        self._lock = threading.Lock()

    def _known(self) -> list:
        if time.time() - self._loaded > 60:
            with self._lock:
                vals = []
                try:
                    from . import db
                    for k in _SETTING_SECRETS:
                        v = db.get_setting(k)
                        if isinstance(v, str) and len(v) >= 6:
                            vals.append(v)
                    for svc in ("radarr", "sonarr"):
                        v = (db.get_setting(svc) or {}).get("api_key")
                        if isinstance(v, str) and len(v) >= 6:
                            vals.append(v)
                    conn = db.get_setting("connection") or {}
                    for k in ("token", "user_token"):
                        if isinstance(conn.get(k), str) and len(conn[k]) >= 6:
                            vals.append(conn[k])
                    auth = db.get_setting("trakt_auth") or {}
                    vals += [v for v in (auth.get("access_token"), auth.get("refresh_token")) if isinstance(v, str) and len(v) >= 6]
                except Exception:
                    pass
                if config.AUTH_PASSWORD and len(config.AUTH_PASSWORD) >= 4:
                    vals.append(config.AUTH_PASSWORD)
                self._values = sorted(set(vals), key=len, reverse=True)
                self._loaded = time.time()
        return self._values

    def clean(self, text: str) -> str:
        for v in self._known():
            if v in text:
                text = text.replace(v, HIDDEN)
        for pat, rep in PATTERNS:
            text = pat.sub(rep, text)
        return text

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:
            return True
        cleaned = self.clean(msg)
        if cleaned != msg:
            record.msg, record.args = cleaned, ()
        # Error details too: formatters print exc_text as it is when it's already set.
        if record.exc_info and record.exc_info[0] and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = self.clean(record.exc_text)
        return True


_redact = Redact()


def clean(text: str) -> str:
    """`text` with keys and tokens blanked out."""
    return _redact.clean(str(text or ""))


def _clean_old_files():
    """Blank out keys that older versions wrote to the log inside error details."""
    for p in files():
        try:
            old = p.read_text(encoding="utf-8", errors="replace")
            new = old
            for pat, rep in PATTERNS:
                new = pat.sub(rep, new)
            if new != old:
                p.write_text(new, encoding="utf-8")
        except OSError:
            continue


_handler: RotatingFileHandler | None = None


def setup():
    """Add the file log and the secret filter. Safe to call more than once."""
    global _handler
    root = logging.getLogger()
    want = str(folder() / "shelfwise.log")
    if _handler is not None and _handler.baseFilename != str(Path(want).resolve()) and _handler.baseFilename != want:
        root.removeHandler(_handler)
        logging.getLogger("uvicorn.error").removeHandler(_handler)
        _handler.close()
        _handler = None
    if _handler is None:
        try:
            folder().mkdir(parents=True, exist_ok=True)
            _clean_old_files()
            _handler = RotatingFileHandler(folder() / "shelfwise.log", maxBytes=MAX_BYTES, backupCount=BACKUPS,
                                           encoding="utf-8")
            _handler.setFormatter(logging.Formatter(FORMAT))
            _handler.setLevel(logging.INFO)
            _handler.addFilter(_redact)
            root.addHandler(_handler)
        except OSError as e:
            logging.getLogger("shelfwise").warning("Can't save the log to %s: %s", folder(), e)
    for h in root.handlers:
        if _redact not in h.filters:
            h.addFilter(_redact)
    # uvicorn keeps its own loggers: hide secrets there too (the webhook URL shows in access lines),
    # and copy its startup/error lines (not every request) into the file.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(name)
        if _redact not in lg.filters:
            lg.addFilter(_redact)
        for h in lg.handlers:
            if _redact not in h.filters:
                h.addFilter(_redact)
    err = logging.getLogger("uvicorn.error")
    if _handler is not None and _handler not in err.handlers and not err.propagate:
        err.addHandler(_handler)


def files() -> list[Path]:
    """Log files, oldest first."""
    base = folder() / "shelfwise.log"
    out = [folder() / f"shelfwise.log.{i}" for i in range(BACKUPS, 0, -1)]
    return [p for p in out + [base] if p.exists()]


def bundle() -> str:
    """Everything kept, oldest first, with a short header. Cleaned again on the way out."""
    from datetime import datetime, timezone
    head = (f"{config.APP_NAME} {config.VERSION} log, downloaded "
            f"{datetime.now(timezone.utc).isoformat(timespec='seconds')}\n"
            f"Keys and tokens are replaced with {HIDDEN}.\n" + "-" * 60 + "\n")
    parts = []
    for p in files():
        try:
            parts.append(p.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    body = "".join(parts) or "(nothing logged yet)\n"
    return head + _redact.clean(body)
