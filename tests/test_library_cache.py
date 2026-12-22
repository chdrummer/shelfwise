"""The library is saved to disk and kept up to date with small change checks."""
import time

from app import backend as bmod
from app import config
from app.backend import Backend
from app.media import Item


class FakeBackend(Backend):
    def __init__(self, items):
        super().__init__()
        self.items = {i.key: i for i in items}
        self.full_reads = 0
        self.change_reads = 0
        self.changed = []

    def cache_id(self):
        return "srv1"

    def _fetch_all(self, lib_key):
        self.full_reads += 1
        return list(self.items.values())

    def _fetch_changes(self, lib_key, since):
        self.change_reads += 1
        return list(self.changed), len(self.items)


def _items(n):
    return [Item(key=str(i), title=f"Movie {i}", year=2000 + i % 20, genres=["Drama"]) for i in range(n)]


def test_saved_library_loads_without_plex(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    a = FakeBackend(_items(50))
    assert len(a.all_items("1")) == 50
    assert a.full_reads == 1
    assert list((tmp_path / "cache" / "library").glob("*.json.gz"))

    # a fresh start (new container) answers from disk straight away
    b = FakeBackend(_items(50))
    b._refresh_async = lambda k: None  # keep the test synchronous
    got = b.all_items("1")
    assert len(got) == 50 and b.full_reads == 0
    assert got[0].genres == ["Drama"]


def test_quick_check_merges_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    b = FakeBackend(_items(10))
    b.all_items("1")
    # one new movie and one edited title
    new = Item(key="99", title="Brand New")
    edited = Item(key="3", title="Renamed")
    b.items["99"] = new
    b.items["3"] = edited
    b.changed = [new, edited]
    with b._cache_lock:
        ts, cur = b._cache["1"]
        b._cache["1"] = (0, cur)  # make it stale
    items = b._load("1")
    assert b.full_reads == 1 and b.change_reads == 1
    titles = {i.key: i.title for i in items}
    assert titles["99"] == "Brand New" and titles["3"] == "Renamed" and len(items) == 11


def test_removed_items_trigger_full_read(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    b = FakeBackend(_items(10))
    b.all_items("1")
    del b.items["4"]
    with b._cache_lock:
        b._cache["1"] = (0, b._cache["1"][1])
    items = b._load("1")
    assert b.full_reads == 2
    assert "4" not in {i.key for i in items}


def test_full_read_after_a_while(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    b = FakeBackend(_items(5))
    b.all_items("1")
    b._sync["1"]["full"] = time.time() - bmod.FULL_RELOAD_SECONDS - 1
    with b._cache_lock:
        b._cache["1"] = (0, b._cache["1"][1])
    b._load("1")
    assert b.full_reads == 2 and b.change_reads == 0


def test_invalidate_forces_full_read(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    b = FakeBackend(_items(5))
    b.all_items("1")
    b.invalidate("1")
    b.all_items("1", fresh=True)
    assert b.full_reads == 2 and b.change_reads == 0


def test_plex_change_query(monkeypatch):
    from app.plex_backend import PlexBackend

    calls = []

    class Resp:
        def __init__(self, body):
            self.body = body

        def raise_for_status(self):
            pass

        def json(self):
            return self.body

    class Session:
        def get(self, url, params=None, headers=None, timeout=None):
            calls.append(dict(params))
            if params.get("X-Plex-Container-Size") == 0:
                return Resp({"MediaContainer": {"size": 0, "totalSize": 11000}})
            rows = [{"ratingKey": "7", "title": "Changed", "type": "movie"}]
            return Resp({"MediaContainer": {"size": 1, "totalSize": 1, "Metadata": rows}})

    b = PlexBackend.__new__(PlexBackend)
    Backend.__init__(b)
    b.url, b.token, b.session = "http://plex", "t", Session()
    b._libtypes = {"1": 1}
    changed, total = b._fetch_changes("1", 1700000000)
    assert total == 11000
    assert [i.title for i in changed] == ["Changed"]
    assert calls[0]["updatedAt>>"] == 1700000000
    assert calls[1]["lastViewedAt>>"] == 1700000000
