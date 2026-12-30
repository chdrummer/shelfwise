"""New collections are filled in the right order, so few titles need moving afterwards."""
import logging
import random

import pytest

from app import plex_backend
from app.media import Item
from app.plex_backend import PlexBackend
from fake_plex import FakePlex


class Shuffling(FakePlex):
    """Answers lookups by id, and forgets the order of titles added before custom order was on.
    (Our best guess at a real server: its log showed new collections starting in random order.)"""

    def _read(self, path, q, as_json):
        head, _, ks = path.rpartition("/")
        if head == "/library/metadata" and "," in ks:
            path = f"{head}/{','.join(sorted(ks.split(','), key=int))}"
        return super()._read(path, q, as_json)

    def _write(self, method, path, q):
        before = {cid: c["mode"] for cid, c in self.cols.items()}
        answer = super()._write(method, path, q)
        for cid, c in self.cols.items():
            if c["mode"] == 2 and before.get(cid) != 2:
                c["keys"].sort(key=int)
        return answer


@pytest.fixture()
def plex(monkeypatch):
    monkeypatch.setattr(plex_backend, "BUSY_WAITS", (0.01,))
    p = Shuffling(patience=5)
    yield p
    p.close()


def _want(n):
    keys = [str(k) for k in range(1, n + 1)]
    random.Random(4).shuffle(keys)
    return keys, [Item(key=k, title=f"Movie {k}", year=2000) for k in keys]


def _moves(plex):
    return sum(path.endswith("/move") for _, path, _ in plex.writes)


def test_new_collection_needs_no_moves(plex, caplog):
    keys, items = _want(230)
    with caplog.at_level(logging.INFO, "shelfwise.plex"):
        r = PlexBackend(plex.url, "t").apply("1", "Big", items, {"mode": "sync", "sort": "rating_desc"})
    assert r["created"] and r["message"] == "Created: 230 items (+230 / -0)"
    assert plex.keys("Big") == keys and _moves(plex) == 0
    assert "Created 'Big': added 230 titles in" in caplog.text


def test_order_is_still_right_if_plex_ignores_ours(plex):
    keys, items = _want(120)
    save = plex._write

    def jumble(method, path, q):
        answer = save(method, path, q)
        if path.endswith("/items"):
            next(iter(plex.cols.values()))["keys"].sort(key=int)
        return answer
    plex._write = jumble
    PlexBackend(plex.url, "t").apply("1", "Big", items, {"mode": "sync", "sort": "rating_desc"})
    assert plex.keys("Big") == keys and _moves(plex) > 50


def test_switching_to_custom_order_can_fail_first(plex, monkeypatch):
    from plexapi.collection import Collection
    real, tries = Collection.sortUpdate, []

    def flaky(self, sort=None):
        tries.append(sort)
        if len(tries) == 1:
            raise RuntimeError("no")
        return real(self, sort)
    monkeypatch.setattr(Collection, "sortUpdate", flaky)
    keys, items = _want(60)
    PlexBackend(plex.url, "t").apply("1", "Big", items, {"mode": "sync", "sort": "title"})
    assert plex.keys("Big") == keys and len(tries) == 2


def test_no_order_chosen_leaves_plex_alone(plex):
    _, items = _want(60)
    PlexBackend(plex.url, "t").apply("1", "Plain", items, {"mode": "sync", "sort": None})
    col = next(iter(plex.cols.values()))
    assert col["mode"] == 0 and len(col["keys"]) == 60
