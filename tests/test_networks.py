"""TV networks: the filter, the starter pack and the Kometa import."""
import json
from urllib.parse import quote

import pytest

from app import kometa_import, main, networks, rules, starter_packs
from app.plex_backend import PlexBackend
from app.sources.external import SourceError
from fake_plex import FakePlex


class FakeTV(FakePlex):
    """A TV library: networks are only a filter, as on a real server."""
    aired = {"HBO": range(1, 8), "BBC One": range(8, 12), "BBC Two": range(11, 14), "[adult swim]": range(14, 20),
             "Tiny & Co": [20], "SVT": range(21, 28)}
    has_networks, broken = True, False

    def _read(self, path, q, as_json):
        if path.rstrip("/") in ("/library/sections", "/library/sections/all"):
            return 200, self._wrap('<Directory key="1" type="show" title="TV" uuid="u" agent="a" scanner="s" language="en"/>')
        if path == "/library/sections/1/network":
            if self.broken:
                return 500, "Internal Server Error"
            return 200, self._wrap("".join(
                f'<Directory fastKey="/library/sections/1/all?network={quote(n, safe="")}" key="{quote(n, safe="")}" '
                f'title="{n.replace("&", "&amp;")}" type="network"/>' for n in self.aired))
        if path == "/library/sections/1/all" and "includeMeta" in q:
            net = '<Filter filter="network" filterType="string" key="/library/sections/1/network" title="Network"/>'
            return 200, ('<MediaContainer size="0"><Meta><Type key="/library/sections/1/all?type=2" type="show" title="TV">'
                         f'<Filter filter="genre" filterType="string" key="/library/sections/1/genre" title="Genre"/>'
                         f'{net if self.has_networks else ""}</Type></Meta></MediaContainer>')
        if path == "/library/sections/1/all" and as_json:
            ks = [k for k in (self.aired[q["network"]] if "network" in q else range(1, 31))]
            at, n = int(q.get("X-Plex-Container-Start", 0)), int(q.get("X-Plex-Container-Size", 1000))
            rows = [{"ratingKey": str(k), "type": "show", "title": f"Show {k}", "year": 1980 + k} for k in ks[at:at + n]]
            return 200, json.dumps({"MediaContainer": {"totalSize": len(ks), "Metadata": rows}})
        return super()._read(path, q, as_json)


@pytest.fixture
def tv(client):
    f = FakeTV()
    yield f, PlexBackend(f.url, "t")
    f.close()


def _keys(items):
    return sorted(int(i.key) for i in items)


def test_filter_on_a_plex_server(tv):
    f, b = tv
    assert b.networks("1") == ["[adult swim]", "BBC One", "BBC Two", "HBO", "SVT", "Tiny & Co"]
    assert _keys(b.search("1", {"network": ["hbo"]})) == list(range(1, 8))
    assert _keys(b.search("1", {"network": ["BBC", "BBC One", "BBC Two", "BBC Three"]})) == list(range(8, 14))
    assert _keys(b.search("1", {"network": "Adult Swim, Tiny & Co"})) == list(range(14, 21))
    assert _keys(b.search("1", {"network": ["HBO"], "year_min": 1985})) == [5, 6, 7]
    assert b.search("1", {"network": ["Nobody"]}) == []  # never everything
    assert len(b.search("1", {})) == 30
    assert {"name": "HBO"} in b.options("1")["networks"]
    r = rules.resolve({"name": "X", "library": "1", "sources": [{"type": "plex", "filters": {"year_min": 1990}}],
                       "filters": {"network": ["BBC Two"]}}, b, {})
    assert _keys(r.items) == [11, 12, 13]


def test_a_library_without_networks_is_an_error_not_every_show(tv):
    f, b = tv
    f.has_networks = False
    assert b.networks("1") is None and b.options("1")["networks"] == []
    with pytest.raises(SourceError, match="Plex TV Series"):
        b.search("1", {"network": ["HBO"]})
    r = rules.resolve({"name": "X", "library": "1", "sources": [{"type": "plex", "filters": {"network": ["HBO"]}}]}, b, {})
    assert r.items == [] and r.incomplete and "Plex TV Series" in r.warnings[0]
    packs = {p["id"]: p for p in starter_packs.packs(b, "1", {})}
    assert "networks" not in packs


def test_plex_having_trouble_isnt_remembered_as_no_networks(tv):
    f, b = tv
    f.broken = True
    with pytest.raises(Exception):
        b.search("1", {"network": ["HBO"]})
    assert "networks" not in [p["id"] for p in starter_packs.packs(b, "1", {})]  # the other packs still work
    f.broken = False
    assert len(b.search("1", {"network": ["HBO"]})) == 7


def test_starter_pack(tv):
    f, b = tv
    p = next(p for p in starter_packs.packs(b, "1", {}) if p["id"] == "networks")
    # major ones in their order, close relatives together, then the library's others; small ones left out
    assert [r["name"] for r in p["rules"]] == ["HBO", "BBC", "Adult Swim", "SVT"]
    bbc = next(r for r in p["rules"] if r["name"] == "BBC")
    assert "BBC Three" in bbc["sources"][0]["filters"]["network"]
    assert _keys(rules.resolve(bbc, b, {}).items) == list(range(8, 14))


def test_names():
    assert networks.norm("[adult swim]") == networks.norm("Adult Swim") and networks.norm("Disney+") != networks.norm("Disney")
    every = [networks.norm(n) for _, names in networks.MAJOR for n in names]
    assert len(every) == len(set(every))  # no network in two collections
    titles = [t for t, _ in networks.MAJOR]
    assert len(titles) == len(set(titles))


def test_hbo_and_hbo_max_are_one():
    got = dict(networks.pack({"HBO": 3, "HBO Max": 1, "Max": 1, "Netflix": 9}, 5))
    assert got == {"HBO": ["HBO", "HBO Max", "Max"], "Netflix Originals": ["Netflix"]}


def test_demo_and_movies(client):
    b = main.backend()
    tv, movies = ([x.key for x in b.libraries() if x.type == t][0] for t in ("show", "movie"))
    packs = {p["id"]: p for p in client.get(f"/api/starter-packs/{tv}").json()}
    assert "HBO" in [r["name"] for r in packs["networks"]["rules"]] and packs["studios"]["title"] == "Studios"
    p = client.post("/api/preview", json=packs["networks"]["rules"][0]).json()
    assert 5 <= p["total"] < 60
    assert "networks" not in {p["id"] for p in client.get(f"/api/starter-packs/{movies}").json()}
    assert client.get(f"/api/libraries/{movies}/options").json()["networks"] == []


def test_kometa_networks_are_networks():
    f = kometa_import._filters_from({"network": "HBO, AMC", "studio": "A24"}, [])
    assert f == {"network": ["HBO", "AMC"], "studio": ["A24"]}
    assert starter_packs.KOMETA_DEFAULTS["network"] == "networks"
