"""TV networks. Plex keeps one for each show, but only as a filter: it isn't in the list of shows. So the
backend asks Plex which networks a library has and which shows belong to them (`networks`,
`network_keys`, `network_counts`). Needs the "Plex TV Series" agent."""
from __future__ import annotations

# The big ones, in the order the starter pack shows them: collection name -> the names Plex may use.
# Every name is kept in the collection's filter, so a show from BBC Three still lands in BBC later on.
MAJOR: list[tuple[str, list[str]]] = [
    ("HBO", ["HBO"]),
    ("NBC", ["NBC"]),
    ("ABC", ["ABC", "ABC (US)"]),
    ("CBS", ["CBS"]),
    ("FOX", ["FOX"]),
    ("The CW", ["The CW"]),
    ("FX", ["FX", "FXX"]),
    ("AMC", ["AMC"]),
    ("Showtime", ["Showtime"]),
    ("Starz", ["Starz"]),
    ("PBS", ["PBS"]),
    ("BBC", ["BBC", "BBC One", "BBC Two", "BBC Three", "BBC Four", "BBC iPlayer", "BBC America"]),
    ("ITV", ["ITV", "ITV1", "ITV2", "ITVX"]),
    ("Channel 4", ["Channel 4", "E4", "More4"]),
    ("Sky", ["Sky", "Sky One", "Sky Atlantic", "Sky Max", "Sky Comedy"]),
    ("Adult Swim", ["Adult Swim"]),
    ("Cartoon Network", ["Cartoon Network"]),
    ("Nickelodeon", ["Nickelodeon", "Nick Jr."]),
    ("Disney Channel", ["Disney Channel", "Disney XD", "Disney Junior"]),
    ("Comedy Central", ["Comedy Central"]),
    ("USA Network", ["USA Network"]),
    ("Syfy", ["Syfy", "Sci-Fi Channel"]),
    ("TNT", ["TNT"]),
    ("TBS", ["TBS"]),
    ("Freeform", ["Freeform", "ABC Family"]),
    ("A&E", ["A&E"]),
    ("History", ["History", "History Channel", "The History Channel"]),
    ("Discovery", ["Discovery", "Discovery Channel"]),
    ("National Geographic", ["National Geographic", "National Geographic Channel"]),
    ("MTV", ["MTV"]),
    ("Bravo", ["Bravo"]),
    ("Lifetime", ["Lifetime"]),
    ("The WB", ["The WB"]),
    ("UPN", ["UPN"]),
    # Streaming services count as the network of their own shows. "On Netflix" is what's streaming there now.
    ("Netflix Originals", ["Netflix"]),
    ("Prime Video Originals", ["Prime Video", "Amazon Prime Video", "Amazon", "Amazon Freevee"]),
    ("HBO Max Originals", ["HBO Max", "Max"]),
    ("Hulu Originals", ["Hulu"]),
    ("Apple TV Originals", ["Apple TV", "Apple TV+"]),
    ("Disney+ Originals", ["Disney+"]),
    ("Paramount+ Originals", ["Paramount+", "Paramount+ with Showtime", "CBS All Access"]),
    ("Peacock Originals", ["Peacock"]),
]
OTHERS = 12  # how many of the library's other networks the pack adds


def norm(name) -> str:
    """How names are compared: "[adult swim]" is "Adult Swim", but "Disney+" isn't "Disney"."""
    return "".join(c for c in str(name).lower() if c.isalnum() or c == "+")


def pack(counts: dict, least: int) -> list[tuple[str, list[str]]]:
    """(collection name, networks) for a library's {network: shows}, major ones first."""
    by_norm: dict = {}
    for name, n in counts.items():
        by_norm[norm(name)] = by_norm.get(norm(name), 0) + n
    out, used = [], set()
    for title, names in MAJOR:
        keys = {norm(n) for n in names}
        used |= keys
        if sum(by_norm.get(k, 0) for k in keys) >= least:
            out.append((title, names))
    rest = sorted((x for x in counts.items() if norm(x[0]) not in used and x[1] >= least), key=lambda x: (-x[1], x[0]))
    return out + [(name, [name]) for name, _ in rest[:OTHERS]]
