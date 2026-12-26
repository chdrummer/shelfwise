from types import SimpleNamespace as NS
from app.plex_backend import PlexBackend
from app.media import Item


class Col:
    def __init__(self, keys):
        self.title, self.ratingKey, self.keys = "Trending", 1, list(keys)
    def items(self):
        return [NS(ratingKey=int(k)) for k in self.keys]
    def removeItems(self, objs):
        raise Exception("(500) internal_server_error")


def make(col, bad):
    b = PlexBackend.__new__(PlexBackend)
    import threading
    b._cache_lock, b._cache = threading.Lock(), {"1": (0, [Item(key="9", title="Broken", year=2020)])}
    b._fetch = lambda keys: keys
    def one(c, k):
        if k in bad:
            raise Exception("500")
        c.keys.remove(k)
    b._remove_one = one
    return b


def test_skips_titles_plex_wont_remove():
    col = Col(["5", "9", "7"])
    b = make(col, bad={"9"})
    removed, stuck = b._remove(col, ["5", "9", "7"])
    assert removed == 2 and stuck == ["Broken (2020)"] and col.keys == ["9"]


def test_already_gone_counts_as_removed():
    col = Col(["5"])
    calls = []
    b = make(col, bad=set())
    def one(c, k):
        calls.append(k)
        if len(calls) == 1:
            c.keys.remove(k)  # Plex removed it but still answered with an error
            raise Exception("500")
    b._remove_one = one
    assert b._remove(col, ["5"]) == (1, [])
