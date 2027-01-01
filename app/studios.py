"""Film studios. Plex keeps one studio per movie: the first company TMDB lists. So Shrek is filed under
Pacific Data Images, and Snow White under Walt Disney Productions. A studio collection therefore takes
every name a studio goes by in Plex, plus (with a TMDB key) everything TMDB credits to those companies."""
from __future__ import annotations

from typing import Optional

from . import db

ASK = None  # look the company up on TMDB by its name

# Collection name -> {name in Plex or on TMDB: its company numbers on TMDB, ASK, or () for a name only Plex may use}.
# The collection name is the studio's most common name in Plex. Older numbers stay in: TMDB merges companies.
GROUPS: dict[str, dict[str, Optional[tuple]]] = {
    "Walt Disney Pictures": {
        "Walt Disney Pictures": (2,), "Walt Disney Animation Studios": (6125,), "Walt Disney Feature Animation": (10217,),
        "Walt Disney Productions": (3166,), "Walt Disney Television Animation": (3475,), "DisneyToon Studios": (5391,),
        "Walt Disney": (), "Disney": ()},
    "Pixar": {"Pixar": (3,), "Pixar Animation Studios": ()},
    "DreamWorks Animation": {"DreamWorks Animation": (521,), "Pacific Data Images": (520,), "Pacific Data Images (PDI)": ()},
    "DreamWorks Pictures": {"DreamWorks Pictures": (7, 27, 7293), "DreamWorks": (), "DreamWorks SKG": ()},
    "Warner Bros. Pictures": {"Warner Bros. Pictures": (174, 6194), "Warner Bros.": (), "Warner Bros. Entertainment": ()},
    "Warner Bros. Animation": {"Warner Bros. Animation": (2785,), "Warner Animation Group": (25120,),
                               "Warner Bros. Pictures Animation": ()},
    "Universal Pictures": {"Universal Pictures": (33,), "Universal Studios": (), "Universal": ()},
    "Paramount Pictures": {"Paramount Pictures": (4,), "Paramount": ()},
    "Columbia Pictures": {"Columbia Pictures": (5, 441), "Columbia Pictures Corporation": ()},
    "20th Century Fox": {"20th Century Fox": (25, 306), "20th Century Studios": (127928,),
                         "Twentieth Century Fox Film Corporation": ()},
    "Metro-Goldwyn-Mayer": {"Metro-Goldwyn-Mayer": (21, 8411), "Metro-Goldwyn-Mayer (MGM)": (), "MGM": ()},
    "New Line Cinema": {"New Line Cinema": (12,), "New Line Productions": ()},
    "Lionsgate": {"Lionsgate": (1632,), "Lions Gate Films": (35,), "Lionsgate Films": (), "Lions Gate": ()},
    "A24": {"A24": (41077,), "A24 Films": ()},
    "Touchstone Pictures": {"Touchstone Pictures": (9195,)},
    "TriStar Pictures": {"TriStar Pictures": ASK, "Tri-Star Pictures": ()},
    "United Artists": {"United Artists": ASK},
    "Searchlight Pictures": {"Searchlight Pictures": ASK, "Fox Searchlight Pictures": (43,)},
    "Miramax": {"Miramax": ASK, "Miramax Films": ()},
    "Dimension Films": {"Dimension Films": (7405,)},
    "Focus Features": {"Focus Features": (10146,)},
    "Summit Entertainment": {"Summit Entertainment": ASK},
    "Castle Rock Entertainment": {"Castle Rock Entertainment": (97,)},
    "Screen Gems": {"Screen Gems": ASK},
    "Orion Pictures": {"Orion Pictures": ASK},
    "Hollywood Pictures": {"Hollywood Pictures": ASK},
    "Amblin Entertainment": {"Amblin Entertainment": (56,)},
    "Legendary Pictures": {"Legendary Pictures": ASK, "Legendary Entertainment": ()},
    "Blumhouse Productions": {"Blumhouse Productions": (3172,), "Blumhouse": ()},
    "Marvel Studios": {"Marvel Studios": (420,)},
    "Lucasfilm Ltd.": {"Lucasfilm Ltd.": (1,), "Lucasfilm": ()},
    "Illumination": {"Illumination": (6704,), "Illumination Entertainment": ()},
    "Blue Sky Studios": {"Blue Sky Studios": (9383,)},
    "Sony Pictures Animation": {"Sony Pictures Animation": (2251,)},
    "Studio Ghibli": {"Studio Ghibli": (10342,)},
    "Aardman": {"Aardman": (297,), "Aardman Animations": ()},
    "LAIKA": {"LAIKA": (11537,), "Laika Entertainment": ()},
    "NEON": {"NEON": (90733,)},
    "Shaw Brothers": {"Shaw Brothers": (5798,)},
}
_IDS = {n.lower(): ids for names in GROUPS.values() for n, ids in names.items() if ids}
_GROUP = {n.lower(): title for title, names in GROUPS.items() for n in names}
CHECK = 2000  # films per studio to look up, the best known first
FLAG = "studios_widened"


def company_ids(name: str) -> Optional[list[str]]:
    """TMDB's numbers for a studio we know by name, so a search can't pick a namesake."""
    ids = _IDS.get(name.strip().lower())
    return [str(i) for i in ids] if ids else None


def sources(title: str, has_tmdb: bool) -> list[dict]:
    names = GROUPS.get(title) or {title: ()}
    out = [{"type": "plex", "filters": {"studio": list(names)}}]
    companies = [n for n, ids in names.items() if ids != ()]
    if companies and has_tmdb:
        out.append({"type": "tmdb", "list": "discover", "companies": companies, "sort": "votes", "limit": CHECK})
    return out


def pack(found: list[dict], least: int, most: int) -> list[str]:
    """Collection names for a library's studios ({name, count}), the ones with the most movies first."""
    counts: dict = {}
    for s in found:
        title = _GROUP.get(s["name"].strip().lower(), s["name"])
        counts[title] = counts.get(title, 0) + s["count"]
    return [t for t, n in sorted(counts.items(), key=lambda x: -x[1]) if n >= least][:most]


def widen_saved() -> int:
    """Once: studio collections from older versions only looked for one exact name. Ones that were changed
    by hand are left alone, and so are ones that send titles to Radarr: they'd suddenly send a lot more."""
    if db.get_setting(FLAG):
        return 0
    n, has_tmdb = 0, bool(db.get_setting("tmdb_key"))
    for row in db.list_collections():
        rule = row["rule"]
        src = rule.get("sources") or []
        if len(src) != 1 or src[0].get("type") != "plex" or (rule.get("arr") or {}).get("add_missing"):
            continue
        filters = {k: v for k, v in (src[0].get("filters") or {}).items() if v}
        studio = filters.get("studio")
        studio = studio[0] if isinstance(studio, list) and len(studio) == 1 else studio
        name = str(rule.get("name") or "").strip().lower()
        if set(filters) != {"studio"} or not isinstance(studio, str) or studio.strip().lower() != name:
            continue
        title = next((t for t in GROUPS if t.lower() == name), None)
        if title:
            db.update_collection(row["id"], {**rule, "sources": sources(title, has_tmdb)})
            n += 1
    db.set_setting(FLAG, 1)
    return n
