from app.kometa_import import convert_collection, parse_files

YAML = """
templates:
  Studio:
    default:
      order: release
    plex_search:
      all:
        studio: <<studio>>
    collection_order: <<order>>
collections:
  80s Action:
    plex_search:
      all:
        genre: [Action, Adventure]
        decade: 1980
        audience_rating.gte: 7
      sort_by: audience_rating.desc
      limit: 40
    sync_mode: append
    visible_home: true
  A24:
    template: {name: Studio, studio: A24}
  MCU:
    tmdb_collection: https://www.themoviedb.org/collection/131292-marvel
  IMDb:
    imdb_chart: top_movies
  Mixed:
    tmdb_trending_weekly: 20
    url_poster: https://x/y.jpg
  Any:
    plex_search:
      any:
        decade: [1980, 1990]
"""


def by_name(res):
    return {c["name"]: c for c in res["collections"]}


def test_parse_collections():
    res = parse_files([{"name": "movies.yml", "content": YAML}])
    c = by_name(res)
    r = c["80s Action"]["rule"]
    assert c["80s Action"]["status"] == "ready"
    assert r["sources"][0]["filters"] == {"genres": ["Action", "Adventure"], "decade": 1980, "min_rating": 7.0}
    assert r["sort"] == "rating_desc" and r["limit"] == 40 and r["mode"] == "append"
    assert r["visibility"] == {"home": True}
    a24 = c["A24"]
    assert a24["status"] == "ready", a24["notes"]
    assert a24["rule"]["sources"][0]["filters"] == {"studio": ["A24"]}
    assert a24["rule"]["sort"] == "year_asc"
    assert c["MCU"]["rule"]["sources"] == [{"type": "tmdb", "list": "collection", "id": "131292"}]
    assert c["IMDb"]["status"] == "unsupported"
    assert c["Mixed"]["status"] == "partial"
    assert len(c["Any"]["rule"]["sources"]) == 2  # union of two decades
    assert res["summary"] == {"ready": 4, "partial": 1, "unsupported": 1}


def test_config_defaults():
    cfg = """
libraries:
  Movies:
    collection_files:
      - default: genre
      - default: decade
      - default: seasonal
      - file: config/Movies.yml
"""
    res = parse_files([{"name": "config.yml", "content": cfg}])
    packs = {p["default"]: p["pack"] for p in res["packs"]}
    assert packs == {"genre": "genres", "decade": "decades", "seasonal": "seasonal"}
    assert res["file_refs"][0]["file"] == "config/Movies.yml"


def test_bad_yaml():
    res = parse_files([{"name": "x.yml", "content": "collections: [unclosed"}])
    assert res["errors"]


def test_year_range():
    c = convert_collection("x", {"plex_search": {"all": {"year.gte": 1990, "year.lte": 1999}}}, {})
    assert c["rule"]["sources"][0]["filters"] == {"year_min": 1990, "year_max": 1999}
