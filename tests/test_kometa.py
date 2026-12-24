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
    assert a24["rule"]["sort"] == "release_asc"
    assert c["MCU"]["rule"]["sources"] == [{"type": "tmdb", "list": "collection", "id": "131292"}]
    assert c["IMDb"]["status"] == "ready"
    assert c["IMDb"]["rule"]["sources"][0]["type"] == "imdb"
    assert c["Mixed"]["status"] == "ready"  # a poster file alone is just a note
    assert len(c["Any"]["rule"]["sources"]) == 2  # union of two decades
    assert res["summary"] == {"ready": 6, "partial": 0, "unsupported": 0}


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


def test_optional_template_vars_and_collection_level_vars():
    yaml_text = """
templates:
  t:
    sort_title: "+010_<<num>>_<<collection_name>>"
    collection_mode: hide
    trakt_list:
      - <<extra_1>>
      - <<extra_2>>
    optional:
      - extra_1
      - extra_2
    mdblist_list:
      url: https://mdblist.com/lists/<<u>>/<<l>>/
collections:
  Popular:
    template: {name: t, num: "6", u: someone, l: popular}
    sort_title: "+010_<<num>>_<<collection_name>>"
    limit: 250
    radarr_add_missing: true
    radarr_search: true
  Random:
    smart_filter:
      any:
        audio_language: English, english
      limit: 250
      sort_by: random
"""
    res = parse_files([{"name": "s.yml", "content": yaml_text}])
    c = {x["name"]: x for x in res["collections"]}
    r = c["Popular"]["rule"]
    assert r["sources"] == [{"type": "mdblist", "url": "https://mdblist.com/lists/someone/popular/", "limit": None}]
    assert r["sort_title"] == "+010_6_Popular" and r["limit"] == 250 and r["collection_mode"] == "hide"
    assert r["arr"] == {"add_missing": True, "max": 10, "search": True}
    assert c["Popular"]["status"] == "ready", c["Popular"]["notes"]
    rr = c["Random"]["rule"]
    assert rr["sources"] == [{"type": "plex", "filters": {"audio_language": ["English", "english"]}}]
    assert rr["sort"] == "random" and rr["limit"] == 250


def test_templates_are_per_file_and_collection_filters():
    a = "templates:\n  plex:\n    sort_title: \"+010_<<collection_name>>\"\ncollections:\n  A:\n    template: {name: plex}\n    plex_all: true\n    filters:\n      - filepath: /mnt/fam\n      - filepath: /mnt/fam4k\n"
    b = "templates:\n  plex:\n    sort_title: \"+020_<<collection_name>>\"\ncollections:\n  B:\n    template: {name: plex}\n    smart_filter:\n      all:\n        collection: \"A\"\n        unplayed: true\n"
    res = parse_files([{"name": "a.yml", "content": a}, {"name": "b.yml", "content": b}])
    c = {x["name"]: x for x in res["collections"]}
    assert c["A"]["rule"]["sort_title"] == "+010_A" and c["B"]["rule"]["sort_title"] == "+020_B"
    assert c["A"]["rule"]["filters"] == {"path_contains": ["/mnt/fam", "/mnt/fam4k"]}
    assert c["B"]["rule"]["sources"][0]["filters"] == {"collection": ["A"], "unwatched": True}


def test_skipped_filter_never_imports_whole_library():
    c = convert_collection("X", {"plex_all": True, "filters": {"resolution": "4K"}}, {})
    assert c["status"] == "unsupported" and "whole library" in c["notes"][0]


def test_dynamic_collections_are_reported():
    res = parse_files([{"name": "d.yml", "content": "dynamic_collections:\n  Genres:\n    type: genre\n"}])
    assert res["collections"][0]["status"] == "unsupported"


def test_tmdb_collection_dynamic_becomes_franchises():
    content = ("default_template:\n  minimum_items: 3\ndynamic_collections:\n  TMDb Collections:\n"
               "    type: tmdb_collection\n    remove_suffix: Collection\n    remove_prefix: The\n")
    res = parse_files([{"name": "c.yml", "content": content}])
    assert res["collections"] == []
    assert res["franchise"] == {"name": "TMDb Collections", "min_items": 3, "remove_prefix": "The",
                                "remove_suffix": "Collection"}
