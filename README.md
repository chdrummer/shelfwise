<p align="center">
  <img src="docs/logo.svg" alt="Shelfwise logo" width="112" height="112">
</p>

<h1 align="center">Shelfwise</h1>

<p align="center">The easy way to build and manage Plex collections. No YAML required.</p>

<p align="center"><img alt="Status: early development" src="https://img.shields.io/badge/status-early%20development-orange"></p>

<p align="center"><a href="#install-on-unraid">Install</a> · <a href="#sources">Sources</a> · <a href="#coming-from-kometa">Coming from Kometa</a> · <a href="CHANGELOG.md">Changelog</a></p>

![Collections page](docs/collections-v4.png)

> [!WARNING]
> **Shelfwise is in early development. Use it at your own risk.** Things may change or break between updates.
> If Plex already has a collection with the same name (from Kometa, for example), Shelfwise asks before changing it and saves the original so you can restore it. Still, back up your Plex database before your first big build, and keep a backup of your collections (Settings → Backup & restore).

## What it does

- **Starter packs.** Decades, genres, studios, trending lists and more. Tick the ones you want and you're done.
- **Preview first.** See every poster, and what will be added or removed, before anything changes in Plex.
- **Lists from anywhere.** TMDB, Trakt, MDBList, IMDb, Letterboxd, streaming services, or your own library.
- **Posters.** Matching collection posters in one click, or use MediUX, ThePosterDB or your own image.
- **Radarr & Sonarr.** Send titles you're missing, if you want to.
- **Seasonal collections.** Halloween shows up in October and Christmas in December, by themselves.
- **Always up to date.** Collections rebuild on a schedule, or when something new arrives.
- **Kometa import.** Drop in your files and keep the collections you already made.

<details>
<summary><b>More about each feature</b></summary>

- **Sign in with Plex.** Shelfwise finds your server and libraries on its own.
- **Starter packs.** Decades, genres, studios, TV networks, anime, universes (Marvel, Star Wars…), content ratings, "Recently Added", "Unwatched Gems", trending lists and more, built from what's actually in your library. Tick the ones you want and you're done.
- **Preview before anything changes.** Every collection shows its posters, what's new (+) and what will be removed (−), plus titles on a list that you don't own yet.
- **Posters.** Make collection posters in one click: a mosaic of the collection's own posters, a spotlight with a blurred backdrop, a clean title card, official TMDB franchise artwork, or your own image. Pick a color (or let it match the posters) and a lettering style, see it live, and apply it to one collection or a whole library. Posters update by themselves when a collection's contents change.
- **MediUX & TPDb artwork.** Pick a MediUX set for a franchise collection, or paste a poster link from ThePosterDB, MediUX or anywhere else.
- **Radarr & Sonarr.** Titles on a TMDB, Trakt, MDBList, IMDb or Letterboxd source that you don't own can be sent to Radarr (movies) or Sonarr (shows): per collection on each build, with a cap per build, or with one button from the preview. Titles already there are skipped, and everything added gets a tag so it's easy to find.
- **Seasonal collections.** Show a collection only part of the year (Halloween in October, Christmas in December, or any dates, even across New Year). In season it's built and pinned to Home; outside it's hidden from Home, removed until next year, or left alone. A Seasonal starter pack and Kometa's `schedule: range(...)` / `delete_not_scheduled` / `default: seasonal` carry over.
- **Arrange.** Drag collections into the order you want (arrows on phones). Shelfwise sets the sort titles in Plex for you.
- **Home screen.** Pick the rows on your Plex Home screen, drag them into order and see a preview before you save. Choose who sees each row. Collections on Home need a Plex Pass.
- **Discord notifications.** Hear when something's wrong, and get a daily summary of what changed.
- **Automatic franchises.** One collection for every TMDB franchise you own enough movies from, kept up to date by itself.
- **Updates when something new arrives.** Radarr and Sonarr can tell Shelfwise about each import, and only the collections that title belongs in are rebuilt. A new episode of a show you already have only rebuilds ones like Recently Added.
- **What changed.** After a build, see which titles were added to each collection and which were removed.
- **Backup & restore.** Download every collection (and optionally your settings and keys) as one file, or save backups to `appdata/shelfwise/backups`, by hand or automatically every day or week (keeping the last 10, or as many as you like). Restore on the same or a new server; libraries are matched by name.
- **Logs that survive updates.** Saved in `appdata/shelfwise/logs`, downloadable from Settings with keys and tokens blanked out.
- **Keeps itself up to date.** Each collection rebuilds every 6 hours, daily, weekly or only when you click Build, at the time of day you choose.
- **Unraid-first.** One container, one port, one appdata folder, PUID/PGID 99/100 by default.

</details>

| Start a collection | Live preview while you edit | On your phone |
| --- | --- | --- |
| ![New collection](docs/new-collection-v4.png) | ![Editor with preview](docs/editor-v4.png) | ![Phone](docs/mobile-v4.png) |

## Install on Unraid

Shelfwise is in **Community Applications**:

1. Open the **Apps** tab on your Unraid server and search for **Shelfwise**.
2. Click **Install**, check the settings (the defaults are fine for most people) and click **Apply**.
3. Open the Web UI (port **8765**) and click **Sign in with Plex**.

**Updating:** on the **Docker** tab, click **Check for Updates**, then **apply update** next to Shelfwise. Your collections and settings live in `appdata/shelfwise` and are kept.

<details>
<summary><b>Which version to use</b></summary>

| Tag | What you get |
| --- | --- |
| `latest` | The newest release. This is what Community Applications installs. |
| `0.6.1`, `0.6` | A fixed release, if you never want surprise updates. |
| `dev` | Every change as it lands, before it's released. Might be broken. |

Images are at `ghcr.io/chdrummer/shelfwise` for amd64 and arm64. What changed in each release is in the [changelog](CHANGELOG.md) and on the [releases page](https://github.com/chdrummer/shelfwise/releases).

</details>

<details>
<summary><b>Install with Docker or Compose</b></summary>

Change the volume path and time zone to suit your system, then run `docker compose up -d` and open `http://<server>:8765`.

```yaml
services:
  shelfwise:
    image: ghcr.io/chdrummer/shelfwise:latest
    container_name: shelfwise
    ports:
      - "8765:8765"
    volumes:
      - /mnt/user/appdata/shelfwise:/config
    environment:
      - TZ=America/New_York
      - PUID=99
      - PGID=100
      # - AUTH_PASSWORD=choose-one   # optional password for the UI
    restart: unless-stopped
```

**Environment variables**

| Variable | Default | What it does |
| --- | --- | --- |
| `PUID` / `PGID` | `99` / `100` | User and group the app runs as |
| `TZ` | `Etc/UTC` | Time zone |
| `AUTH_PASSWORD` | *(empty)* | Optional UI password (HTTP basic auth, any username) |
| `BUILD_WORKERS` | `3` | How many collections are built at the same time (1–8) |
| `DEMO` | `false` | Start on a pretend library so you can look around |
| `PORT` | `8765` | Port inside the container |

</details>

## Sources

| Source | Needs | Examples |
| --- | --- | --- |
| Your library | nothing | genre, decade, year range, studio, network (TV), actor, director, content rating, watched/unwatched, recently added, minimum rating |
| TMDB | free API key | trending, popular, top rated, now playing, any list, any collection (franchise), keyword |
| Trakt | free Client ID from [developer.trakt.tv/apps](https://developer.trakt.tv/apps) (needs a linked GitHub account) | trending, popular, most watched / recommended / collected by period, box office, any public list; signed in: recommended for you, your watchlist, your collection, your private lists |
| MDBList | nothing (free key optional) | any public list link; with a key, pick from your own lists, search MDBList or use its [franchise lists](https://mdblist.com/franchises/) |
| Streaming services | TMDB key | what's on Netflix, Disney+, Max, Prime Video and more in your country, mixed with genres, years and ratings (streaming data by [JustWatch](https://www.justwatch.com), through TMDB) |
| IMDb | nothing | award winners and nominees (Oscars, Golden Globes, BAFTA, Cannes, Emmys…), Top 250 and other charts, any public list |
| Letterboxd | nothing | any public list or watchlist (each film is looked up once, then remembered) |
| Hand-picked | nothing | search your library and pick titles |

You can combine several sources in one collection (they're merged), then narrow the result with
"only keep items that also match…" filters. For example: TMDB trending, but only unwatched titles.

## How it treats your Plex server

- Collections Shelfwise builds get the label **Shelfwise**, so you can always tell them apart.
- A collection it didn't make is never changed without asking. If you take one over, the original is saved in `appdata/shelfwise/originals`, and **Restore original** in its ⋯ menu puts it back.
- *Keep in sync* adds and removes items to match the rule. *Only add* never removes anything.
- Deleting a collection in Shelfwise asks whether to remove it from Plex too.
- Your Plex token stays on the server (`/config/shelfwise.db`) and is never sent to the browser. Posters are loaded through Shelfwise.
- Settings shows whether you have the newest version. To find out, Shelfwise asks GitHub when you open Settings or the panel under your server's name. Nothing about you or your library is sent.

## Coming from Kometa

Paste or drop your Kometa / Plex Meta Manager files. Each collection is marked *ready*, *partly supported* or *not supported yet*, with notes on what was skipped. Imports arrive as drafts, and nothing is built until you preview it.

Shelfwise is happy to run alongside Kometa. If you keep using Kometa for overlays and metadata, just don't let both manage the same collection.

<details>
<summary><b>What's supported</b></summary>

| Kometa | Shelfwise |
| --- | --- |
| `plex_search`, `smart_filter`, `plex_all` (`all`/`any`; genre, year, decade, studio, network, actor, director, content_rating, unplayed, added, audience/critic rating, title) | library source |
| `tmdb_collection`, `tmdb_list`, `tmdb_trending_*`, `tmdb_popular`, `tmdb_top_rated`, `tmdb_now_playing`, `tmdb_upcoming`, `tmdb_airing_today`, `tmdb_on_the_air`, `tmdb_discover` (keywords) | TMDB source |
| `trakt_list`, `trakt_chart` (with time period and country/language/genre/year filters), `trakt_trending`, `trakt_popular`, `trakt_watched_*`, `trakt_recommended_*`, `trakt_anticipated`, `trakt_boxoffice` | Trakt source |
| `trakt_recommendations`, `trakt_watchlist`, `trakt_collection`, `trakt_userlist` | Trakt source (sign in to Trakt in Settings) |
| `mdblist_list` | MDBList source |
| `filters`, `sync_mode`, `summary`, `sort_title`, `collection_order`, `visible_library/home/shared` | collection options |
| `templates` with `<<variables>>` | expanded |
| `config.yml` `- default: genre / decade / studio / network / content_rating_* / basic / tmdb / trakt / universe` | matching starter pack |
| `radarr_add_missing`, `sonarr_add_missing` | "Send missing titles" turned on (10 per build) |
| `imdb_search` | award searches (`event`, `event.winning`) run on IMDb; others are rebuilt as a TMDB search (genres, keywords, years, rating, votes, language, studio) |
| `imdb_list`, `imdb_chart`, `imdb_award` | IMDb source |
| `letterboxd_list`, `letterboxd_list_details` | Letterboxd source (list filters like `note` and `rating` are left out) |
| `collection`, `filepath` filters, `filters:` lists | supported |
| `anidb_*`, `mal_*`, `tautulli_*`, posters, overlays, labels, other Radarr/Sonarr options | listed as "not supported yet" |

</details>

## More

Ideas for future versions are in the [roadmap](ROADMAP.md).

<details>
<summary><b>Development</b></summary>

```bash
pip install -r requirements-dev.txt
CONFIG_DIR=./data DEMO=true uvicorn app.main:app --reload --port 8765
pytest -q
```

The backend is FastAPI + python-plexapi + SQLite. The UI is plain HTML/CSS/JS in `app/static` (no build step).
API docs: `http://localhost:8765/api/docs`.

</details>

**License:** MIT. Bundled fonts (Anton, Montserrat, Playfair Display, Space Grotesk) are under the SIL Open Font License; see `app/fonts`.
