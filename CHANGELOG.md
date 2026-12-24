# Changelog

Shelfwise uses version numbers like `0.2.1`: the middle number goes up for new features, the last one for fixes. While it's in early development the first number stays `0`.

## 0.2.0 (unreleased)

- **Update when something new arrives.** Point Radarr and Sonarr's webhook at Shelfwise (Settings shows the URL and steps). When they import a movie or show, Shelfwise waits for Plex to add it, then rebuilds only the collections it belongs in.
- **Automatic franchises.** New collection → Automatic franchises makes one collection for every TMDB franchise you own enough movies from (Star Wars, Toy Story, John Wick…), and can keep checking weekly for new ones. Delete one and it stays gone. Kometa's `tmdb_collection` dynamic collections import as this.
- **Search and sort the Collections page** by name, size, last built, newest or oldest. Your choice is remembered.
- **MediUX poster sets.** Franchise collections get a “MediUX set” poster style: pick from the sets MediUX's creators have made for that franchise (no account needed). Automatic franchises can also use each franchise's most downloaded set by themselves, falling back to TMDB artwork.
- **Posters from a link.** Under “My own image or a link”, paste a poster's link from ThePosterDB, MediUX or anywhere else, and Shelfwise downloads it and uses it. TPDb poster page links work as they are.
- Lists from TMDB, Trakt and MDBList are reused for 10 minutes, so building many collections in a row makes fewer requests.

## 0.1.0 (2026-12-24)

The first release, and the first version in Unraid Community Applications.

- Sign in with Plex; pick which libraries Shelfwise shows.
- Collections from your Plex library, TMDB (lists, collections, keywords, search), Trakt (charts, lists, and with sign-in: your recommendations, watchlist, collection and private lists), MDBList, IMDb (awards, charts, lists) and Letterboxd lists.
- Starter packs: essentials, decades, genres, studios, content ratings, seasonal, awards and more.
- Preview before anything changes; drafts; keep in sync or only add.
- Poster generator: mosaic, spotlight, title card, TMDB artwork or your own image.
- Arrange collections by dragging; Shelfwise sets the sort titles in Plex.
- Seasonal schedules: build and pin to Home in season, hide or remove outside it.
- Radarr and Sonarr: send titles you don't own.
- Kometa / Plex Meta Manager import, with notes on anything left out.
- Duplicate collections, refresh libraries on demand.
- Backup & restore, including automatic backups to the appdata folder.
- Fast with big libraries: the library is saved to disk and kept up to date with quick change checks; collections build a few at a time.
