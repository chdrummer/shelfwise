# Changelog

Shelfwise uses version numbers like `0.2.1`: the middle number goes up for the biggest updates, the last one for smaller updates and fixes. While it's in early development the first number stays `0`.

## 0.6.2 (unreleased)

- **Universes.** A new starter pack with the Marvel Cinematic Universe, Star Wars, X-Men, DC, Middle-earth, the Wizarding World, Star Trek and more, each in release order. TV libraries get Marvel, Star Wars, Game of Thrones, Breaking Bad and The Walking Dead. The lists come from MDBList, so it needs a free MDBList key.
  <!-- app: link=#/packs label="See starter packs" icon=stack title="Universes" text="Marvel, Star Wars, DC, Middle-earth, the Wizarding World and more, each in one collection in release order." -->
- **More MDBList links work.** You can now paste MDBList's own franchise pages, its official charts and lists it copies from other sites.
- Discord messages are green now, and red only when something fails.
- Fixed: long IMDb lists were cut off after 1,000 titles. Now up to 2,000 are read.

## 0.6.1 (2026-12-31)

- **Home screen.** A new page to choose which rows show on your Plex Home screen and drag them into order, with a preview that changes as you go. Add your collections by their posters, move or hide Plex's own rows, and choose who sees each one: everyone, only you or only friends. Collections that come back, like Christmas every year, return to the spot you gave them. Open it from the ⋯ menu on the Collections page. Showing collections on Home needs a Plex Pass.
  <!-- app: link=#/home-screen label="Open Home screen" icon=home title="Arrange your Plex Home screen" text="Pick the rows on your Plex Home screen, drag them into order and see how it will look before you save." -->
- **Trakt sign-in keeps working after February 1, 2027.** Trakt is moving sign-ins to a new address, and Shelfwise now uses it. Newer Trakt apps don't get a Client Secret any more, so you can sign in with only a Client ID. If Shelfwise says your Trakt sign-in ran out, sign in once more in Settings › List services. Trakt also wants a GitHub account linked to every app from January 1: do that at [developer.trakt.tv/apps](https://developer.trakt.tv/apps).
  <!-- app: link=#/settings/lists label="Open List services" icon=list title="Using Trakt? Link your GitHub" text="From January 1, Trakt needs a GitHub account linked to your Trakt app. Do it at developer.trakt.tv/apps, or Trakt sign-ins stop working." -->
- **Discord notifications.** Get a message when a collection keeps failing or Plex can't be reached, a daily summary of what changed, and a note when seasonal collections come and go. You can also turn on messages for titles sent to Radarr or Sonarr and for new Shelfwise versions. Set it up in Settings › Notifications.
  <!-- app: link=#/settings/notify label="Set it up" icon=bell title="Discord notifications" text="Hear about problems, a daily summary of what changed, and seasonal collections in your own Discord channel." -->
- **Fixed: studio collections missed a lot of films.** Plex keeps only one studio per movie, so Shrek could be filed under Pacific Data Images and Snow White under Walt Disney Productions. Studio collections now look for every name a studio goes by, and with a TMDB key also for every film TMDB credits to it. Ones you made from the starter pack are fixed by themselves the next time they're built.
  <!-- app: link=#/ label="Go to Collections" icon=stack title="Studio collections are complete" text="Disney, DreamWorks, Warner Bros. and others now find films that Plex files under another studio. Yours update on their next build." -->
- **Pick several lists at once.** When you add MDBList or Trakt lists to a collection, tick as many as you like and add them together. Your ticks stay while you search for more, and lists that are already in the collection are marked.
  <!-- app: icon=list title="Pick several lists at once" text="Tick as many MDBList or Trakt lists as you like and add them to a collection in one go." -->
- **Other websites can't send commands to Shelfwise.** Before, a bad website open in your browser could have changed things in Shelfwise without you noticing, like disconnecting Plex. Changes are now only accepted from Shelfwise's own pages. Scripts, Radarr and Sonarr keep working as before.
- **Quicker when Plex is off.** Pages no longer hang while your Plex server is switched off or can't be reached. If Shelfwise starts before Plex does, it says so and opens by itself once Plex answers, instead of asking you to sign in again.
- **Fixed: Save and build with Plex off.** The collection was saved, but you only saw an error. Now it says it's saved but not built yet, and tries again by itself later.
- **Fixed: two collections with the same name.** Renaming a collection to a name you already use in that library is no longer possible, because both would change the same collection in Plex.
- Every build of Shelfwise now uses the same tested versions of the software it's made with, so an update to one of those can't break it by surprise.
- The log now says how long each new collection took to fill and to put in order.
- Fixed: some news in this window had the wrong icon.

## 0.6.0 (2026-12-29)

- **See what each build changed.** Collections that changed show a small **+4 −4** next to their title count until their next build. Click it for the posters that were added and removed, and earlier builds below. After a batch, "5 changed" in the message lists just those collections. For your nightly builds, open the panel under your server's name and click **Changed**. It keeps the last 10 changes per collection, starting with the first build after this update.
  <!-- app: link=#/ label="Go to Collections" icon=refresh title="See what changed" text="Collections that changed show a small +4 −4 after a build. Click it to see which titles came and went." -->
- **Shelfwise asks before changing a collection it didn't make.** If Plex already has one with the same name, from Kometa or made by hand, you choose whether to take it over or leave it alone. Before, it was changed without asking. The original is saved first, and **Restore original** in the collection's ⋯ menu puts it back. Scheduled builds never take one over, and Plex smart collections are always left alone.
  <!-- app: link=#/ label="Go to Collections" icon=backup title="Asks before taking over" text="If Plex already has a collection with the same name, Shelfwise asks first and saves the original, so you can restore it." -->
- **TV networks.** A new **Networks** starter pack for TV libraries: HBO, NBC, BBC, Adult Swim and the others you have at least 5 shows from. Netflix's and other services' own shows come as "Netflix Originals" and so on. There's a **Network** filter in the editor too. It uses the networks Plex keeps, so the library needs the "Plex TV Series" agent.
  <!-- app: link=#/packs label="See starter packs" icon=stack title="TV networks" text="New starter packs for HBO, NBC, BBC and more, and a Network filter for your own collections." -->
- **Anime.** A new **Anime** starter pack for movies and for TV: all the anime you own, the most popular and the top rated. It finds them with TMDB, because Plex often files anime under plain Animation, so it needs a TMDB key.
  <!-- app: link=#/packs label="See starter packs" icon=stack title="Anime" text="New starter packs collect your anime movies and shows, plus the most popular and top rated ones." -->
- **Fixed: networks in imported Kometa files** were matched against the studio. If you imported any before this, import those files again.
- **"Newest release first" now goes by the full release date.** Before, it only looked at the year, so titles from the same year weren't in order. The two separate choices for this are now one, the same goes for "Oldest release first", and the Studios, Networks and Decades starter packs use them. Collections you already have switch by themselves and are put in order at their next build. That build can take longer for big collections.
  <!-- app: link=#/ label="Go to Collections" icon=list title="Release order, done right" text="Newest and oldest release first now use the full release date, not just the year. Your collections switch at their next build." -->
- **HBO Max, Starz and Showtime** are in the Streaming services starter pack. HBO Max had dropped out when it changed its name back from Max. Showtime only shows up where TMDB still lists it: its own service has closed.
- **Fixed: file upgrades in Radarr and Sonarr rebuilt collections.** Only new imports do that now. You don't need to change anything in Radarr or Sonarr.
- **New episodes rebuild less.** A new episode of a show you already have now only rebuilds collections about time, like Recently Added or On the air. The others already have the show, so they're left alone. New shows still go into all of their collections right away.
- **Fixed: the editor said "null"** for collections with no order set, like Emmy Winners. It now says "Plex's order".
- **Type a number to arrange.** On the Arrange page, click a collection's number and type a new one to move it there. Handy for long lists. Dragging and the arrows still work.
- **Fixed: the preview said "since the last build"** for collections Shelfwise had never built.
- **Fixed: new installs on Unraid were set to New York time.** Shelfwise now uses your server's own time zone. If you installed it before this and builds run at the wrong hour, edit the Shelfwise template and change **TZ** under the advanced settings, or remove it.
- **Demo mode looks more like the real thing.** Its made-up movies now have illustrated posters.
- **Fixed: new installs showed "Updated to…"** and the news window on the first visit.

## 0.5.0 (2026-12-27)

- **Select several collections.** Pick **Select** in the ⋯ menu on the Collections page, or press and hold a poster on a phone. Then build them, give them the same poster style, change their schedule, pause, resume or delete them, all at once. Search first and use Select all to grab a whole group.
  <!-- app: link=#/ label="Go to Collections" icon=list title="Select several collections" text="Choose Select in the ⋯ menu, or press and hold a poster on a phone. Then build, pause, reschedule or delete them together." -->
- **Is it up to date?** Under the Settings menu you can see your version, whether it's the newest one on GitHub, and a link to the GitHub page. The panel under your server's name also says so when there's an update.
  <!-- app: link=#/settings label="See it in Settings" icon=refresh title="See if you're up to date" text="Settings now shows whether you have the newest version, with a link to the GitHub page." -->
- **See builds in the top bar.** The logo's tiles light up while anything is building, including scheduled builds, and the top right shows "Building 4 of 12". Click your server's name (the dot on phones) for its status, library sizes, last and next build, and a button to refresh your libraries. It turns red if Plex can't be reached.
  <!-- app: icon=spark title="See builds in the top bar" text="The logo lights up while anything builds. Click your server's name for its status, library sizes and next build." -->
- **Fixed: new collections could be built twice.** The check that runs every few minutes also picked up new collections that were still building or waiting, and built them again right after. It now skips anything that's already building or was just built.

## 0.4.1 (2026-12-27)

- **Fixed: building several big collections at once could fail.** Plex couldn't keep up when one build added a few hundred titles while others were being put in order, so most of a big starter pack could end in an error. Shelfwise now sends Plex one change at a time, adds titles in small groups, and waits and tries again when Plex is busy. If it still can't finish, the message says so in plain words.
  <!-- app: link=#/packs label="Browse starter packs" icon=refresh title="Big starter packs build properly" text="Building many large collections together no longer overwhelms Plex. If Plex is busy, Shelfwise waits and tries again." -->

## 0.4.0 (2026-12-26)

- **A cleaner look.** The same style with a lot less clutter, on every page:
  <!-- app: link=#/ label="See your collections" icon=spark title="A cleaner look" text="Less clutter on every page. Arrange, Change posters and Build all are now under the ⋯ button on the Collections page." -->
  - Collections: your libraries are the page title, only problems and drafts are marked, and Arrange, Change posters and Build all are in the ⋯ menu. Build all now runs in the background with a progress bar.
  - Editing: you see only the filters you're using, with "Add a filter" for the rest. Everything else is a short list that shows what each option is set to, and Save stays at the top.
  - Settings and Arrange: simple rows instead of boxes, and small posters in Arrange.
  - Phones: posters start near the top, with Collections, New and Settings in a bar at the bottom.
- **Titles you delete from Radarr or Sonarr stay deleted.** Shelfwise remembers what it has sent or found there, and doesn't send a title again after you remove it. It also skips anything on Radarr's or Sonarr's own exclusion list. To send one again, tick “Also send ones I've deleted” when you press Send in a preview, or use “Forget them” in Settings › Radarr & Sonarr.
  <!-- app: link=#/settings/arr label="See it in Settings" icon=refresh title="Deleted titles stay deleted" text="Titles you delete from Radarr or Sonarr aren't sent again by the next build." -->
- **Progress on the starter packs page.** When you add and build starter packs, each one shows whether it's waiting, how far along it is, and whether it was built. A bar at the bottom shows the total. The builds run in the background, so you can leave the page or add more while they run.
  <!-- app: link=#/packs label="Browse starter packs" icon=spark title="Progress for starter packs" text="See each starter pack collection build, with a percentage next to it and a bar for the total." -->
- **New collections go last.** In a library you've put in order with Arrange, a new collection now goes to the end instead of the top. Collections you already have stay where they are.
  <!-- app: link=#/arrange label="Arrange collections" icon=list text="In a library you've arranged, new collections now go to the end instead of the top." -->

## 0.3.1 (2026-12-26)

- **Pick when builds run.** Settings has a new Schedule section. Daily builds run at the time you choose (4:00 AM unless you change it), weekly ones on the day you pick, and "every 6 hours" lines up with that time. If the server was off, it catches up once when it's back. It uses the container's `TZ` time zone, and shows the container's clock so you can check it. Before, "every day" meant 24 hours after the last build, so the time drifted.
  <!-- app: link=#/settings/schedule label="Set a build time" icon=refresh text="Choose the time of day your collections build, in Settings > Schedule." -->
- **Failed builds are tried again.** If a scheduled build fails, or one of its lists can't be read, Shelfwise tries again after 15 minutes, 1 hour and 3 hours instead of waiting for the next day. If Plex itself isn't answering, scheduled builds wait until it does.
  <!-- app: icon=refresh text="A scheduled build that fails is tried again after 15 minutes, 1 hour and 3 hours." -->
- **Build progress on the card.** While a collection builds, its card shows a percentage inside the spinner and what it's doing (reading lists, adding titles, putting them in order, making the poster). Scheduled and Radarr/Sonarr builds show it too.
  <!-- app: link=#/ label="See your collections" icon=spark text="Each card shows how far along its build is, and what it's doing." -->
- **Default poster.** Settings has a new Posters section where you pick the look new collections start with: ones you make, starter packs and Kometa imports. "Use it on every collection" gives your existing collections the same look. Automatic franchises keep their own poster setting.
  <!-- app: link=#/settings/posters label="Set a default poster" icon=poster text="Pick the poster look new collections start with, in Settings > Posters." -->
- **Settings in sections.** Plex & libraries, Posters, Schedule, List services, Radarr & Sonarr, Backup & import, and Activity & logs, with a sidebar on computers and tabs on phones. Links elsewhere in the app open the right section.
  <!-- app: link=#/settings label="Open Settings" icon=list text="Settings is split into sections, with a sidebar on computers and tabs on phones." -->
- **Logs you can keep and send.** Shelfwise now also saves its log in `appdata/shelfwise/logs` (about 5 MB at most), so it survives updates. Settings has a Download logs button. Keys, tokens and the webhook URL's secret are blanked out, so a log can go straight into a bug report.
  <!-- app: link=#/settings/activity label="Find it in Settings" icon=backup title="Logs you can download" text="The log is now saved in appdata and survives updates. Download it from Settings, with keys and tokens blanked out." -->
- **Backups include more.** They now include the default poster, build times, streaming country, automatic backup settings and automatic franchises (with the ones you removed). Backups with keys also keep the Radarr/Sonarr webhook address. Restoring keeps the order you arranged. Save a new backup after updating, as older ones don't have these settings.
  <!-- app: link=#/settings/backup label="Save a new backup" icon=backup text="Newer settings and your arranged order are now included. Save a new backup, as older ones don't have them." -->
- Fixed: a list that failed or came back empty had its titles removed from the collection. Nothing is removed now until the list can be read again.
- Fixed: an error from TMDB or MDBList could show your API key in the build result. Keys saved that way are blanked out when Shelfwise starts.
- Fixed: Trakt lists, watchlists and charts stopped at 100 titles. Shelfwise now reads up to 20,000.
- Fixed: MDBList lists stopped at 1,000 titles (2,000 without a key). Shelfwise now reads up to 20,000.
- Fixed: TMDB keyword collections only checked the 50 most popular titles. They now check 500, and you can choose up to 2,000 for keywords and charts.
- Fixed: collections over 300 titles kept Plex's own order instead of the one you chose.
- Fixed: Random order kept the same shuffle all day. It now shuffles on every build.
- Fixed: year and minimum rating filters left out the edges (1980 to 1989 gave 1981 to 1988). Those collections may gain titles.
- Fixed: with the Radarr/Sonarr webhook on, each import could send more missing titles than "At most, per build" allows.
- Fixed: a title Plex refuses to remove no longer fails the whole build. It's skipped and named in the result.
- Fixed: a finishing build could pull you back to the Collections page and lose edits you hadn't saved.

## 0.3.0 (2026-12-25)

- **Top rated by year, decade and genre, and popular by genre.** Four new starter packs, built on IMDb searches (no key needed):
  “Top Rated of 2025” (1,000+ votes), “Top Rated of the 1980s” (1,000+ votes from the 2000s on, 100+ before), “Top Rated in Horror” for all 21 IMDb genres (rating 5+, 10,000+ votes, documentaries kept to their own) and “Popular in Horror”, what's popular on IMDb in each genre right now.
  <!-- app: link=#/packs label="See the packs" icon=list title="Top rated by year, decade and genre, and popular by genre" text="IMDb's best of each year, decade and genre, plus what's popular in each genre right now." -->
- Fixed: a collection made after you'd used Arrange landed below the arranged ones, A–Z, instead of at the top. New collections now take the top spots, and the rest move down.

## 0.2.0 (2026-12-24)

- **Update when something new arrives.** Point Radarr and Sonarr's webhook at Shelfwise (Settings shows the URL and steps). When they import a movie or show, Shelfwise waits for Plex to add it, then rebuilds only the collections it belongs in.
  <!-- app: link=#/settings/arr label="Set it up in Settings" icon=refresh text="Radarr and Sonarr tell Shelfwise about each import, and only the collections that title belongs in are rebuilt." -->
- **Automatic franchises.** New collection → Automatic franchises makes one collection for every TMDB franchise you own enough movies from (Star Wars, Toy Story, John Wick…), and can keep checking weekly for new ones. Delete one and it stays gone. Kometa's `tmdb_collection` dynamic collections import as this.
  <!-- app: link=#/franchises label="Find your franchises" icon=franchise text="One collection for every franchise you own a few movies from, kept up to date by itself." -->
- **Search and sort the Collections page** by name, size, last built, newest or oldest. Your choice is remembered.
  <!-- app: link=#/ label="Try it" icon=search title="Search and sort your shelves" text="Find any collection fast, by name, size or when it was last built." -->
- **MediUX poster sets.** Franchise collections get a “MediUX set” poster style: pick from the sets MediUX's creators have made for that franchise (no account needed). Automatic franchises can also use each franchise's most downloaded set by themselves, falling back to TMDB artwork.
  <!-- app: icon=poster text="Franchise collections can use designer poster sets from MediUX, no account needed." -->
- **Posters from a link.** Under “My own image or a link”, paste a poster's link from ThePosterDB, MediUX or anywhere else, and Shelfwise downloads it and uses it. TPDb poster page links work as they are.
  <!-- app: icon=poster text="Paste a poster link from ThePosterDB, MediUX or anywhere else." -->
- **Streaming services.** TMDB searches can keep only what's streaming on the services you pick (Netflix, Disney+, Max and more) in your country, alongside genres, years and ratings. A new “Streaming services” starter pack makes “On Netflix”, “On Disney+” and so on. Kometa's `tmdb_discover` now imports with all its options. Streaming data by JustWatch.
  <!-- app: link=#/packs label="See the Streaming pack" icon=list text="Make collections of what you own that's streaming on Netflix, Disney+, Max and more. Streaming data by JustWatch." -->
- **What's new after updates.** The first time you open Shelfwise after an update, a window shows what changed, with shortcuts to try the new things. If you skipped versions, it shows them all. Open it again any time from the bottom of Settings.
  <!-- app: icon=spark text="This window. It shows once after each update; reopen it from the bottom of Settings." -->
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
