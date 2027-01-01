# Shelfwise: guide for working on this repo

Shelfwise is a web app, shipped as a Docker container, for making and managing Plex collections. It is aimed at Unraid users and is an easier alternative to Kometa. The owner (GitHub: chdrummer) runs it on Unraid with a Plex library of 11k+ movies. It is listed in Unraid Community Applications.

- Repo: https://github.com/chdrummer/shelfwise
- Image: `ghcr.io/chdrummer/shelfwise`
- The owner's own server runs the `:dev` tag.

## Stack

- **Backend:** Python 3.12, FastAPI + uvicorn, python-plexapi, SQLite (settings, collections, runs), APScheduler (tick every 5 minutes), httpx, curl_cffi (Letterboxd only), Pillow (posters), PyYAML.
- **Frontend:** vanilla JS single-page app in `app/static/` (`app.js`, `style.css`, `index.html`). There is no build step. Routing uses the URL hash: `#/`, `#/edit/<id>`, `#/settings/<section>`, `#/packs`, `#/franchises`.
- **Docker:** base image python:3.12-slim, port 8765. `docker-entrypoint.sh` drops to PUID:PGID (99:100 by default). Data lives in `/config`.

## Layout

| Path | What it is |
| --- | --- |
| `app/main.py` | All API routes, the scheduler and startup |
| `app/rules.py` | Collection rules: normalize, resolve (sources → items), `run_collection`, `run_many` (parallel builds), `due_collections`, arrange and sort titles |
| `app/backend.py` | Backend base class and the saved library cache in `/config/cache/library` |
| `app/plex_backend.py` | Plex: apply (add/remove/order), `plan_moves`, posters, collections |
| `app/demo_backend.py` | Fake server for `DEMO=true` |
| `app/studios.py` | Film studios: the names each goes by in Plex and its company numbers on TMDB (checked 2026-12-31 against seerr, Kometa community configs and a TMDB 5000 dataset) |
| `app/demo_posters.py` | Made-up movie posters for demo mode and the GitHub screenshots. The adjective in a title picks the colors, the noun picks the scene. No real posters in the repo: they belong to the studios |
| `app/media.py` | Item model, sorts (`sort_items`), filters |
| `app/sources/` | `external.py` (TMDB, Trakt, MDBList with paging), `imdb.py`, `letterboxd.py`, `trakt_auth.py`, `mediux.py` |
| `app/starter_packs.py` | Starter packs and the Kometa defaults mapping |
| `app/kometa_import.py` | Kometa YAML import |
| `app/franchises.py` | Automatic franchise collections |
| `app/arr.py`, `app/arr_memory.py` | Sending missing titles to Radarr/Sonarr, and remembering them so deleted ones aren't sent again |
| `app/webhooks.py` | Radarr/Sonarr webhook rebuilds |
| `app/posters.py`, `app/poster_service.py` | Poster generator and applying posters (including TPDb and MediUX) |
| `app/schedule.py` | Build time of day, using the container's `TZ` |
| `app/progress.py` | Build percentage shown in the card spinner (`GET /api/progress`) |
| `app/batch.py` | Background batch builds for starter packs, drafts and Build all (`GET /api/job`) |
| `GET /api/activity`, `GET /api/server` | Top bar: what is building (any build, counted in `rules.py`), and the panel under the server name |
| `POST /api/collections/selected` | One action for several collections (build, schedule, pause, resume, delete); the page side is "selecting several" in `app.js` |
| `app/logs.py` | Rotating log in `/config/logs`, with secrets blanked out |
| `app/backup.py` | Backup and restore |
| `app/networks.py` | TV networks: the major ones and their Plex names. Plex only offers networks as a filter, so `Backend.only_networks` applies them after everything else |
| `app/changes.py` | What each build added and removed: tables `changes` (last 10 per collection) and `rounds` (builds that ran together). Pages: `showChanges`, `showAllChanges` in `app.js` |
| `app/home_screen.py` | The Home screen page (`#/home-screen`, `viewHomeScreen`): rows on Plex's Home, their order and who sees them. Plex keeps one list per library and can't mix libraries. The order is remembered by name in the setting `home_order`, for collections that come back |
| `app/notify.py` | Discord notifications (Settings › Notifications). `look()` runs after every scheduled look and sends all news as one message; what was already told is in the setting `discord_state`. The webhook link is a secret: masked in the API, blanked in logs, in backups only with keys |
| `app/originals.py` | Collections in Plex that Shelfwise didn't make: a build stops ("held") unless the user allowed it, the original is saved in `/config/originals`, and `rules.put_back` restores it. Rule fields `built_as` and `take_over`; the page side is `askTakeOver` in `app.js`, called before every build someone starts |
| `app/updates.py` | "Up to date" check against GitHub: the latest release, or the newest `main` build for `dev-` versions (`GET /api/update`) |
| `app/whatsnew.py` | "What's new" window, read from `CHANGELOG.md` |
| `unraid/shelfwise.xml` | Unraid template |
| `ca_profile.xml` | Community Applications profile |

## Environment variables

| Variable | Purpose |
| --- | --- |
| `CONFIG_DIR` | Data folder (default `/config`) |
| `DEMO=true` | Fake Plex server, for trying the UI |
| `AUTH_PASSWORD` | Basic auth (webhooks are exempt) |
| `PORT` | Port to listen on (default 8765) |
| `BUILD_WORKERS` | Parallel builds (default 3) |
| `TZ` | Time zone for scheduled builds |
| `PUID`, `PGID` | User and group to run as |
| `SHELFWISE_VERSION` | Set from the build arg; not `VERSION` |

## Testing

- **Run the tests:** `pip install -r requirements-dev.txt && pytest -q`. All tests must pass. CI runs them before building the image.
- **Check the UI:** run `CONFIG_DIR=/tmp/sw DEMO=true python3 -m uvicorn app.main:app --port 8766`, then take Playwright screenshots on desktop (1440 wide) and phone (390 wide).
- **Universes pack:** uses MDBList's franchise lists (`/franchises/<slug>`, in the API the lists of user `system`, which only answer by number). Kometa's IMDb universe lists go episode by episode, so they don't work for TV libraries.
- **Trakt** (researched 2026-12-31): sign-in lives on auth.trakt.tv, data on api.trakt.tv. New apps have no Client Secret. Its rules allow personal, self-hosted use with your own key, but don't mention collections made from its lists (Kometa removed Trakt over this), so don't build more on Trakt without asking the owner.
- **Continue Watching** is missing from Plex's list of Home rows, so a row above it can't be seen. Moving a row "after" `movie.inprogress` / `tv.ondeck` puts it right below.
- **External services can't be reached from Claude's workspace** (Plex, TMDB, Trakt, IMDb, Letterboxd, MediUX, MDBList, JustWatch). Test them with mocked responses, and tell the owner when something was only tested that way.
- **Check JS syntax:** `node -e "new Function(require('fs').readFileSync('app/static/app.js','utf8'))"`

## Releases

- **Push to `main`:** builds `:dev` (version label `dev-<sha>`). Watch it with `gh run watch`.
- **Tag `vX.Y.Z`:** builds `:latest`, `:X.Y.Z` and `:X.Y`.
- **Claude can't push tags or create releases** from its workspace. For a release, Claude prepares `main`:
  1. Date the version in `CHANGELOG.md`.
  2. Add a `<Changes>` entry to `unraid/shelfwise.xml`.
  3. Update the versions table in `README.md`.
  4. Point the `<Screenshot>` lines in `unraid/shelfwise.xml` at the newest `docs/*-vN.png` files if the UI changed (now `-v4`). Keep the previous set for one more release, because Community Apps keeps using the old links until it refreshes.
  5. Update the locked versions in `requirements.txt` (the command is at its top; edit ranges in `requirements.in`) and run the tests with them. They don't update by themselves, so security fixes only arrive this way.
  6. Give the owner the release text.

  The owner then publishes at github.com/chdrummer/shelfwise/releases/new: tag `vX.Y.Z` ("Create new tag on publish"), title "Shelfwise X.Y.Z". Afterwards, Claude checks the tag build with `gh`.
- **Every change** gets a line under the newest "(unreleased)" heading in `CHANGELOG.md`. A hidden `<!-- app: link=… label=… icon=… text=… -->` note makes it a card in the What's new window. Icons are listed in `NEWS_ICONS` in `app.js` and `ICONS` in `app/whatsnew.py`.
- **Released so far:** 0.1.0, 0.2.0, 0.3.0, 0.3.1 (2026-12-26), 0.4.0 (2026-12-26), 0.4.1 (2026-12-27), 0.5.0 (2026-12-27), 0.6.0 (2026-12-29), 0.6.1 (2026-12-31).
- **Version numbers:** the owner decides. He chose 0.6.1 for an update with new features, so suggest small steps.

## Owner's decisions

- **Build time:** the owner's own server builds at midnight. The app's default stays 4:00 AM.
- **New collections:** go last in an arranged library (not first). Libraries never arranged stay A–Z.
- **Overlays:** not wanted.
- **MediUX:** for franchise collections only. MediUX categories for other collections were tried and dropped.
- **JustWatch:** no direct integration (no public API). Streaming collections use TMDB's watch-provider data, with JustWatch credited.
- **Silo media server:** on hold. Needs Silo's `/api/v2/openapi.json` to start.
- **Awards starter pack:** keep the existing Awards & IMDb pack as it is.
- **Smart collections and per-collection build times:** ideas on the roadmap (`ROADMAP.md`). Don't build them unless asked.
- **UI changes:** the owner sometimes wants renders before a build. Ask first when the change is large.
- **Commits:** fine to push to `main` (which builds `:dev`) once tests pass.

## Conventions

- **Keep the UI uncluttered:** thin lines instead of boxes inside boxes, one coral button per page, no badge for the normal state, and options closed until needed. The current look is the "Cleaner layer" at the end of `style.css`.
- Plain, friendly wording in the UI. No jargon.
- **API keys are masked** in the UI.
- **The Plex token stays on the server.**
- **Changes only come from our own pages** (`from_another_site` in `app/main.py`). Every `fetch` in `app.js` that changes something must send the `X-Shelfwise` header; `api()` does.
- **Moving a Home row** uses `/hubs/sections/{lib}/manage/{row}/move`. The `/manage/move` in Plex's documentation answers but does nothing.
- **Plex can be off.** `backend()` answers from the last try and reconnects in the background, and `PlexSession` fails reads right away for 10 seconds after Plex couldn't be reached. Don't make pages wait for Plex.
- **Logs blank out secrets.** Add any new secret setting to the Redact filter in `app/logs.py`.
- **The library cache** is refreshed by quick change checks, plus a full reload every 6 hours. Don't add per-build full library scans, because the library is large.
- **Plex can't handle overlapping changes.** `PlexSession` sends every change (not reads) one at a time, first come, first served. Wrap new changes made during a build in `_patiently`, which waits and retries when Plex is busy, and add titles with `_add` (50 at a time). `tests/fake_plex.py` is a pretend Plex server that fails the same way.
- **Plex calls are slow per request.** Move or remove only what changed: see `plan_moves` and `_remove`.
- **Filling a new collection in its final order doesn't save time.** Tried on the owner's server (Dec 2026, 500 titles): groups of 50 lose their order, and adding titles one at a time takes 0.9 seconds each, while a move takes about 0.5. So add in groups, then move.
