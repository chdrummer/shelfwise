"""Building a batch of collections in the background, with progress for the page.

One batch runs at a time. Anything added while it runs joins the end of it."""
from __future__ import annotations

import threading
import time

from . import db, progress, rules

_lock = threading.Lock()
_queue: list[tuple[int, bool]] = []  # (collection id, only build if it's still a draft)
_active: dict[int, str] = {}         # building right now: id -> name
_results: dict[int, dict] = {}
_job: dict = {"running": False, "done": 0, "total": 0, "ok": 0, "errors": 0, "held": 0, "changed": 0,
              "finished": None}


def start(ids: list, backend, drafts_only: bool = False) -> dict:
    """Queue these collections, and start building if nothing is running."""
    with _lock:
        if not _job["running"]:
            _queue.clear()
            _active.clear()
            _results.clear()
            _job.update(done=0, total=0, ok=0, errors=0, held=0, changed=0, finished=None)
        waiting = {cid for cid, _ in _queue} | set(_active)
        new = [(cid, drafts_only) for cid in dict.fromkeys(ids) if cid not in waiting]
        _queue.extend(new)
        _job["total"] += len(new)
        begin = bool(new) and not _job["running"]
        if begin:
            _job["running"] = True
    if begin:
        threading.Thread(target=_run, args=(backend,), daemon=True).start()
    return status()


def waiting() -> set[int]:
    """Collections still waiting in the batch."""
    with _lock:
        return {cid for cid, _ in _queue}


def status() -> dict:
    snap = progress.snapshot()
    with _lock:
        active = {str(cid): {"name": name, **snap.get(str(cid), {"pct": 0, "step": "Starting"})}
                  for cid, name in _active.items()}
        part = sum(a["pct"] for a in active.values())
        total = _job["total"]
        return {**_job,
                "current": " · ".join(_active.values()) or None,
                "active": active,
                "waiting": [cid for cid, _ in _queue],
                "results": {str(cid): r for cid, r in _results.items()},
                "pct": min(100, int((_job["done"] * 100 + part) / total)) if total else 0}


def _started(cid):
    row = db.get_collection(cid)
    with _lock:
        _queue[:] = [q for q in _queue if q[0] != cid]
        _active[cid] = row["rule"]["name"] if row else f"#{cid}"


def _finished(cid, res):
    with _lock:
        _active.pop(cid, None)
        _results[cid] = {"status": res.get("status"), "message": res.get("message", "")}
        _job[{"error": "errors", "held": "held"}.get(res.get("status"), "ok")] += 1
        _job["changed"] += bool(res.get("change") and not res["change"]["new"])
        _job["done"] += 1


def _run(backend):
    try:
        while True:
            with _lock:
                batch = list(_queue)
                if not batch:
                    _job.update(running=False, finished=time.time())
                    return
            todo = []
            for cid, drafts_only in batch:
                row = db.get_collection(cid)
                if row and (row["rule"].get("draft") or not drafts_only):
                    todo.append(cid)
                    continue
                with _lock:  # deleted, or already built, since it was queued
                    _queue[:] = [q for q in _queue if q[0] != cid]
                    _job["done"] += 1
            rules.run_many(todo, backend, on_start=_started, on_done=_finished)
    finally:
        with _lock:
            if _job["running"]:  # something unexpected stopped it: don't leave the page waiting
                _queue.clear()
                _active.clear()
                _job.update(running=False, finished=time.time())
