"""How far along each running build is, for the spinner on its card.

run_collection marks which collection this thread is building; code deeper down
(sources, Plex) calls report() without needing to know which one it is."""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager

_lock = threading.Lock()
_state: dict[int, dict] = {}
_local = threading.local()


@contextmanager
def building(cid: int):
    _local.cid = cid
    with _lock:
        _state[cid] = {"pct": 0, "step": "Starting", "t": time.time()}
    try:
        yield
    finally:
        _local.cid = None
        with _lock:
            _state.pop(cid, None)


def report(pct: float, step: str | None = None, *, lo: float | None = None, hi: float | None = None,
           done: int | None = None, total: int | None = None):
    """Set progress for this thread's build. With lo/hi/done/total, maps a sub-step onto a range."""
    cid = getattr(_local, "cid", None)
    if cid is None:
        return
    if lo is not None and hi is not None and total:
        pct = lo + (hi - lo) * min(done or 0, total) / total
    with _lock:
        cur = _state.get(cid)
        if cur is None:
            return
        cur["pct"] = max(cur["pct"], min(99, int(pct)))  # never goes backwards; 100 means gone
        if step:
            cur["step"] = step
        cur["t"] = time.time()


def snapshot() -> dict:
    with _lock:
        return {str(k): {"pct": v["pct"], "step": v["step"]} for k, v in _state.items()}
