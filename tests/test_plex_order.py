"""New collections are filled in the right order, so few titles need moving afterwards."""
import logging
import random

import pytest

from app import plex_backend
from app.media import Item
from app.plex_backend import PlexBackend
from fake_plex import FakePlex


class Shuffling(FakePlex):
    """Like the real server's log: titles added in a group, or before custom order was on, lose their
    order. `new_titles` is what happens to one added by itself: it goes last, first or anywhere."""
    new_titles = "last"

    def _read(self, path, q, as_json):
        head, _, ks = path.rpartition("/")
        if head == "/library/metadata" and "," in ks:
            path = f"{head}/{','.join(sorted(ks.split(','), key=int))}"
        return super()._read(path, q, as_json)

    def _write(self, method, path, q):
        before = {cid: (c["mode"], list(c["keys"])) for cid, c in self.cols.items()}
        answer = super()._write(method, path, q)
        for cid, c in self.cols.items():
            mode, had = before.get(cid, (0, []))
            new = [k for k in c["keys"] if k not in had]
            if (c["mode"] == 2 and mode != 2) or len(new) > 1 or (new and self.new_titles == "anywhere"):
                c["keys"].sort(key=int)
            elif new and self.new_titles == "first":
                c["keys"][:] = new + had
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


def _build(plex, n):
    keys, items = _want(n)
    r = PlexBackend(plex.url, "t").apply("1", "Big", items, {"mode": "sync", "sort": "rating_desc"})
    assert r["created"] and r["message"] == f"Created: {n} items (+{n} / -0)" and plex.keys("Big") == keys


def test_new_collection_needs_no_moves(plex, caplog):
    with caplog.at_level(logging.INFO, "shelfwise.plex"):
        _build(plex, 230)
    assert _moves(plex) == 0
    assert "Plex keeps the order" in caplog.text and "Created 'Big': added 230 titles in" in caplog.text


def test_plex_puts_new_titles_in_front(plex, caplog):
    plex.new_titles = "first"
    with caplog.at_level(logging.INFO, "shelfwise.plex"):
        _build(plex, 230)
    assert _moves(plex) <= 21 and "last one first" in caplog.text


def test_back_to_groups_if_plex_mixes_them_up(plex, caplog):
    plex.new_titles = "anywhere"
    with caplog.at_level(logging.INFO, "shelfwise.plex"):
        _build(plex, 230)
    assert "in groups" in caplog.text and _moves(plex) > 100
    adds = [n for method, path, n in plex.writes if path.endswith("/items")]
    assert adds == [1] * 20 + [50] * 4 + [9]


def test_small_collection_and_a_busy_plex(plex):
    plex.fail = [None] * 4 + [500, None, None, 500]
    _build(plex, 12)
    assert _moves(plex) == 0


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
