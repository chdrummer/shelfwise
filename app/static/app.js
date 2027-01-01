/* Shelfwise UI — plain JavaScript, no build step. */
"use strict";

const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
const app = $("#app");

const S = { status: null, meta: null, libs: [], lib: localStorage.getItem("sw.lib") || null, collections: [], options: {} };

// ---------------------------------------------------------------------------
// helpers
// ---------------------------------------------------------------------------
async function api(method, path, body) {
  const res = await fetch(path, {
    method, headers: { "X-Shelfwise": "1", ...(body ? { "Content-Type": "application/json" } : {}) },  // see from_another_site
    body: body ? JSON.stringify(body) : undefined,
  });
  let data = null;
  try { data = await res.json(); } catch (_) { /* empty */ }
  if (!res.ok) throw new Error((data && data.detail) || `Request failed (${res.status})`);
  return data;
}
/* Same, for something that builds: the top bar shows it right away instead of at its next check. */
function buildApi(...args) {
  setTimeout(pollActivity, 250);
  return api(...args).finally(() => pollActivity());
}
const APP = () => (S.status && S.status.app_name) || "Shelfwise";
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
function toast(msg, bad = false, act = null) {  // act: { label, run } adds a button
  const t = document.createElement("div");
  t.className = "toast" + (bad ? " bad" : "");
  t.textContent = msg;
  if (act) {
    const b = document.createElement("button");
    b.type = "button"; b.textContent = act.label;
    b.onclick = () => { t.remove(); act.run(); };
    t.classList.add("has-act"); t.appendChild(b);
  }
  $("#toasts").appendChild(t);
  setTimeout(() => t.remove(), act ? 10000 : bad ? 6000 : 3200);
}
function ago(ts) {
  if (!ts) return "never";
  const s = Date.now() / 1000 - ts;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}
const img = (thumb) => (thumb ? `/api/image?path=${encodeURIComponent(thumb)}` : "");
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
const clone = (o) => JSON.parse(JSON.stringify(o));

function modal(html, onMount) {
  const m = $("#modal");
  $("#modal-body").innerHTML = html;
  m.hidden = false;
  if (onMount) onMount($("#modal-body"));
}
function closeModal() { $("#modal").hidden = true; $("#modal").classList.remove("news", "chg", "wide"); $("#modal-body").innerHTML = ""; }
$("#modal").addEventListener("click", (e) => { if (e.target.id === "modal" || e.target.classList.contains("modal-x")) closeModal(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeModal(); });

function confirmBox(title, text, okLabel = "Confirm", extraHtml = "") {
  return new Promise((resolve) => {
    modal(`<h2>${esc(title)}</h2><p class="muted">${text}</p>${extraHtml}
      <div class="row end" style="margin-top:18px"><button data-a="no">Cancel</button><button class="primary" data-a="yes">${esc(okLabel)}</button></div>`,
    (el) => {
      el.querySelector('[data-a="no"]').onclick = () => { closeModal(); resolve(null); };
      el.querySelector('[data-a="yes"]').onclick = () => { const r = { el: el.cloneNode(true), checks: {} };
        $$("input[type=checkbox]", el).forEach((c) => (r.checks[c.name] = c.checked)); closeModal(); resolve(r); };
    });
  });
}

// ---------------------------------------------------------------------------
// what the last builds changed
// ---------------------------------------------------------------------------
const deltaHtml = (c) => (c.added ? `<i class="up">+${c.added.toLocaleString()}</i>` : "") + (c.removed ? `<i class="down">−${c.removed.toLocaleString()}</i>` : "");
const plural = (n, word) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;
const seeChange = (res, id) => (res.change && !res.change.new ? { label: "See changes", run: () => showChanges(id) } : null);
function whenBuilt(ts) {
  const d = new Date(ts * 1000), time = d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  const ago_ = (n) => { const x = new Date(); x.setDate(x.getDate() - n); return x.toDateString() === d.toDateString(); };
  return `${ago_(0) ? "Today" : ago_(1) ? "Yesterday" : d.toLocaleDateString(undefined, { weekday: "long", month: "short", day: "numeric" })} at ${time}`;
}
function changesWindow(html, onMount) {
  modal(html, onMount);
  $("#modal").classList.add("chg");
  $("#modal").scrollTop = 0;
}
const backBtn = () => '<button type="button" class="icon-btn chg-back" data-back aria-label="Back">' + svg('<path d="M15 5l-7 7 7 7"/>', 18, 2.4) + "</button>";
const chev = () => svg('<path d="M9 5l7 7-7 7"/>', 16, 2.4);

/* One collection: what a build added and removed. `id` picks an earlier build. */
async function showChanges(cid, id = null, back = null) {
  let list;
  try { list = (await api("GET", `/api/collections/${cid}/changes`)).changes; } catch (e) { return toast(e.message, true); }
  const c = S.collections.find((x) => x.id === cid), at = Math.max(0, list.findIndex((x) => x.id === id)), now = list[at];
  if (!now) return toast("Nothing has changed since Shelfwise started keeping track.");
  const part = (word, n, items, cls) => !n ? "" : `<h3>${word} <span class="${cls}">${n.toLocaleString()}</span></h3>
    <div class="posters ${cls}">${items.map((i) => { const h = nameHue(i.title); return `<div class="poster"><div class="img" style="background:linear-gradient(170deg,hsl(${h} 60% 42%),hsl(${h} 55% 12%))">${i.thumb ? `<img loading="lazy" alt="" src="${img(i.thumb)}" onerror="this.remove()">` : ""}</div>
      <div class="t">${esc(i.title || "No longer in your library")}</div><div class="y">${i.year || ""}</div></div>`; }).join("")}</div>
    ${n > items.length ? `<p class="small muted">and ${(n - items.length).toLocaleString()} more</p>` : ""}`;
  const older = list.slice(at + 1);
  changesWindow(`<div class="chg-head">${back ? backBtn() : ""}<div><h2>${esc(c?.rule.name || "Collection")}</h2><p class="muted">Built ${whenBuilt(now.at).replace(/^(Today|Yesterday)/, (x) => x.toLowerCase())} · ${plural(now.total, "title")}</p></div></div>
    ${now.new ? `<p>This was the first build, so all ${plural(now.total, "title")} were new.</p>` : part("Added", now.added, now.added_items, "up") + part("Removed", now.removed, now.removed_items, "down")}
    ${older.length ? `<h3>Earlier builds</h3><div class="chg-rows">${older.map((o) => `<button type="button" data-old="${o.id}"><span class="grow">${whenBuilt(o.at)}</span>${o.new ? `<span class="muted">New, ${plural(o.total, "title")}</span>` : deltaHtml(o)}${chev()}</button>`).join("")}</div>` : ""}`, (el) => {
    if (back) $("[data-back]", el).onclick = back;
    $$("[data-old]", el).forEach((b) => (b.onclick = () => showChanges(cid, Number(b.dataset.old), () => showChanges(cid, id, back))));
  });
}

/* Every collection that changed in builds that ran together. */
async function showAllChanges(at = null, back = null) {
  let rounds;
  try { rounds = (await api("GET", "/api/changes")).rounds; } catch (e) { return toast(e.message, true); }
  const i = Math.max(0, rounds.findIndex((r) => r.at === at)), r = rounds[i];
  if (!r) return toast("Nothing has been built yet.");
  const text = (c) => c.new ? `New collection, ${plural(c.total, "title")}` : [["Added", c.added, c.some_added], ["Removed", c.removed, c.some_removed]].filter(([, n]) => n)
    .map(([w, n, some], k) => { const more = n - some.length; return `${k ? w.toLowerCase() : w} ${some.length ? some.map(esc).join(", ") + (more ? ` and ${more.toLocaleString()} more` : "") : plural(n, "title")}`; }).join(" · ");
  const tally = (cs) => { const fresh = cs.filter((c) => c.new).length, old = cs.length - fresh; return [old && `${old.toLocaleString()} changed`, fresh && `${fresh.toLocaleString()} new`].filter(Boolean).join(", "); };
  const n = r.collections.length, older = rounds.slice(i + 1);
  changesWindow(`<div class="chg-head">${back ? backBtn() : ""}<div><h2>What changed</h2><p class="muted">${whenBuilt(r.at)} · ${n ? `${n.toLocaleString()} of ${plural(r.built, "collection")}` : `${plural(r.built, "collection")} built, no changes`}</p></div></div>
    ${n ? `<div class="chg-rows wide">${r.collections.map((c) => `<button type="button" data-c="${c.collection_id}" data-id="${c.id}">
      <span class="chg-art" style="background:hsl(${nameHue(c.name)} 55% 32%)"><img alt="" loading="lazy" src="/api/collections/${c.collection_id}/poster" onerror="this.remove()"></span>
      <span class="grow"><b>${esc(c.name)}</b><small>${text(c)}</small></span>${c.new ? "" : deltaHtml(c)}${chev()}</button>`).join("")}</div>` : ""}
    ${n && r.same ? `<p class="small muted">${r.same === 1 ? "The other one" : `The other ${r.same.toLocaleString()}`} had no changes.</p>` : ""}
    ${older.length ? `<h3>Earlier</h3><div class="chg-rows">${older.map((o) => `<button type="button" data-old="${o.at}"><span class="grow">${whenBuilt(o.at)}</span><span class="muted">${tally(o.collections)}</span>${chev()}</button>`).join("")}</div>` : ""}`, (el) => {
    if (back) $("[data-back]", el).onclick = back;
    const here = () => showAllChanges(r.at, back);
    $$("[data-c]", el).forEach((b) => (b.onclick = async () => {
      if (!S.collections.some((c) => c.id === Number(b.dataset.c))) S.collections = await api("GET", "/api/collections");
      showChanges(Number(b.dataset.c), Number(b.dataset.id), here);
    }));
    $$("[data-old]", el).forEach((b) => (b.onclick = () => showAllChanges(Number(b.dataset.old), here)));
  });
}

/* Before building: some names may belong to collections in Plex that Shelfwise didn't make.
   Asks what to do. Returns null to stop, or { take_over, leave }: leave holds the names to skip. */
async function askTakeOver(what, total = 1) {
  const found = (await api("POST", "/api/in-plex", what)).collections;
  if (!found.length) return { take_over: false, leave: new Set() };
  const can = found.filter((c) => !c.smart), smart = found.filter((c) => c.smart);
  const names = (l) => l.slice(0, 6).map((c) => `“${esc(c.name)}”`).join(", ") + (l.length > 6 ? ` and ${l.length - 6} more` : "");
  const one = found.length === 1, rest = total > found.length, app_ = esc(APP());
  const them = can.length === 1 ? "it" : "them", their = can.length === 1 ? "its" : "their";
  const smartNote = smart.length ? `<p class="muted">${names(smart)} ${smart.length === 1 ? "is a smart collection" : "are smart collections"} in Plex, which ${app_} can't change${total > 1 ? `, so ${smart.length === 1 ? "it's" : "they're"} skipped` : ". Pick another name for yours"}.</p>` : "";
  return new Promise((resolve) => {
    modal(`<h2>${one ? `${names(found)} is already in Plex` : `${found.length} of these are already in Plex`}</h2>
      ${can.length ? `<p class="muted">${app_} didn't make ${one ? `it (${found[0].count} title${found[0].count === 1 ? "" : "s"})` : `${names(can)}`}. If ${app_} takes ${them} over, ${their} titles, order and poster change to match what you set up here. Your files aren't touched.</p>
      <p class="muted">The original${can.length === 1 ? " is" : "s are"} saved first. To go back, choose <b>Restore original</b> in the collection's ⋯ menu.</p>
      <p class="muted">If Kometa still makes ${them}, turn ${them} off there too, or both will keep changing ${them}.</p>` : ""}${smartNote}
      <div class="row end" style="margin-top:18px"><button data-t="no">Cancel</button>
        ${rest ? `<button data-t="leave">${can.length ? `Leave ${them} alone` : "Continue without"}</button>` : ""}
        ${can.length ? `<button class="primary" data-t="take">Take ${them} over</button>` : ""}</div>`, (el) => {
      const done = (v) => () => { closeModal(); resolve(v); };
      const low = (l) => new Set(l.map((c) => c.name.toLowerCase()));
      $('[data-t="no"]', el).onclick = done(null);
      if (rest) $('[data-t="leave"]', el).onclick = done({ take_over: false, leave: low(found) });
      if (can.length) $('[data-t="take"]', el).onclick = done({ take_over: true, leave: low(smart) });
    });
  });
}

// Key field with a Test button (TMDB / Trakt).
function keyField(id, service, label, value = "", placeholder = "") {
  return `<div class="field"><span class="small muted" style="display:block;margin-bottom:4px">${label}</span>
    <div class="key-row"><input type="password" id="${id}" value="${esc(value)}" placeholder="${esc(placeholder)}" autocomplete="off">
      <button type="button" data-test="${service}" data-for="${id}">Test</button></div>
    <div class="test-result small" id="${id}-result"></div></div>`;
}
function wireKeyTests(root = document) {
  $$("[data-test]", root).forEach((b) => (b.onclick = async () => {
    const out = $(`#${b.dataset.for}-result`);
    b.disabled = true; out.className = "test-result small muted"; out.innerHTML = '<span class="spinner small-spin"></span> Testing…';
    try {
      const r = await api("POST", "/api/settings/test", { service: b.dataset.test, key: $(`#${b.dataset.for}`).value });
      out.className = "test-result small " + (r.ok ? "ok" : "bad");
      out.textContent = (r.ok ? "✓ " : "✗ ") + r.message;
    } catch (e) { out.className = "test-result small bad"; out.textContent = "✗ " + e.message; }
    b.disabled = false;
  }));
  $$("[data-for]", root).forEach((b) => {
    const inp = $(`#${b.dataset.for}`);
    if (inp) inp.addEventListener("input", () => { const o = $(`#${b.dataset.for}-result`); o.textContent = ""; o.className = "test-result small"; });
  });
}

// A few networks or studios by name, then how many more: "BBC" is seven of them.
const netList = (v) => { const a = [].concat(v || []); return a.length > 3 ? `${a.slice(0, 2).join(", ")} and ${a.length - 2} more` : joinList(a); };

function sourceLabel(s) {
  const m = S.meta || {};
  if (s.type === "plex") {
    const f = s.filters || {}, bits = [];
    if (f.genres?.length) bits.push(f.genres.join(f.genre_mode === "all" ? " + " : " / "));
    if (f.decade) bits.push(`${f.decade}s`);
    if (f.year_min || f.year_max) bits.push(`${f.year_min || "…"}–${f.year_max || "…"}`);
    if (f.studio) bits.push(netList(f.studio));
    if (f.network) bits.push(netList(f.network));
    if (f.actor) bits.push(`with ${[].concat(f.actor).join(", ")}`);
    if (f.director) bits.push(`by ${[].concat(f.director).join(", ")}`);
    if (f.content_rating?.length) bits.push([].concat(f.content_rating).join("/"));
    if (f.unwatched) bits.push("unwatched");
    if (f.watched) bits.push("watched");
    if (f.added_within_days) bits.push(`added ≤${f.added_within_days}d`);
    if (f.min_rating) bits.push(`★ ${f.min_rating}+`);
    if (f.title_contains) bits.push(`“${f.title_contains}”`);
    if (f.audio_language) bits.push(`${[].concat(f.audio_language)[0]} audio`);
    if (f.collection) bits.push(`in “${[].concat(f.collection).join("”/“")}”`);
    if (f.path_contains) bits.push(`path ${[].concat(f.path_contains).join(" / ")}`);
    return "Library" + (bits.length ? ": " + bits.join(", ") : ": everything");
  }
  if (s.type === "tmdb") {
    if (s.list === "discover") {
      const bits = [(s.genres || []).join(s.genres_mode === "any" ? "/" : " + "), (s.keywords || []).slice(0, 3).join(", "), netList(s.companies),
        s.date_from || s.date_to ? `${String(s.date_from || "").slice(0, 4)}–${String(s.date_to || "").slice(0, 4)}` : "", s.min_rating ? `★ ${s.min_rating}+` : ""].filter(Boolean);
      if ((s.providers || []).length) {
        const names = s.provider_names || s.providers.map((x) => `service ${x}`);
        return `On ${names.slice(0, 3).join(" or ")}${names.length > 3 ? "…" : ""}${bits.length ? " · " + bits.join(" · ") : ""}`;
      }
      return "TMDB search · " + (bits.join(" · ") || "everything");
    }
    const short = { list: "TMDB list", collection: "TMDB collection", keyword: "TMDB keyword" };
    return short[s.list] ? `${short[s.list]} ${s.id || ""}`.trim() : "TMDB · " + ((m.tmdb_lists || {})[s.list] || s.list);
  }
  if (s.type === "trakt") {
    if (s.personal) return "Trakt · " + ((m.trakt_personal || {})[s.personal] || s.personal);
    if (s.list_slug) return "Trakt · " + (s.name || s.list_slug);
    return s.url ? "Trakt list" : "Trakt · " + ((m.trakt_charts || {})[s.chart] || s.chart);
  }
  if (s.type === "mdblist") return s.name ? `MDBList · ${s.name}` : "MDBList list";
  if (s.type === "imdb") {
    if (s.mode === "list") return "IMDb list";
    if (s.mode === "chart") return "IMDb · " + ((m.imdb_charts || {})[s.chart] || s.chart);
    const q = s.search || {}, ev = q["event.winning"] || q.event;
    return ev ? `IMDb · ${(m.imdb_awards || {})[ev] || ev} ${q["event.winning"] ? "winners" : "nominees"}` : "IMDb search";
  }
  if (s.type === "letterboxd") {
    const mm = String(s.url || "").match(/letterboxd\.com\/([^/]+)\/(list|watchlist)(?:\/([^/?#]+))?/i);
    return mm ? (mm[2] === "watchlist" ? `Letterboxd · ${mm[1]}'s watchlist` : `Letterboxd · ${(mm[3] || "").replace(/-/g, " ")}`) : "Letterboxd list";
  }
  if (s.type === "items") return `${(s.keys || []).length} hand-picked titles`;
  return s.type;
}

// Plex lists collections by sort title (or name), so mirror that here.
const plexKey = (r) => (r.sort_title || r.name).toLowerCase();
const byPlexOrder = (a, b) => plexKey(a.rule).localeCompare(plexKey(b.rule), "en", { numeric: true });

// ---------------------------------------------------------------------------
// boot & routing
// ---------------------------------------------------------------------------
async function refreshStatus() {
  S.status = await api("GET", "/api/status");
  const name = S.status.app_name || "Shelfwise";
  document.title = name;
  $("#brand-name").innerHTML = `${esc(name.toLowerCase())}<b>.</b>`;
  $("#server-box").hidden = !S.status.connected;
  drawServer();
}

// ---------------------------------------------------------------------------
// top bar: the logo lights up while anything builds, and the server's name opens a panel
// ---------------------------------------------------------------------------
let activity = {}, actTimer = null, actBusy = false, update = {};
async function pollActivity() {
  clearTimeout(actTimer);
  if (actBusy) { actTimer = setTimeout(pollActivity, 300); return; }
  if (!document.hidden && S.status?.connected) {
    actBusy = true;
    const was = activity.building;
    try { activity = await api("GET", "/api/activity"); } catch { /* Shelfwise is restarting: look again */ }
    actBusy = false;
    drawServer();
    if (was && !activity.building && !$("#server-panel").hidden) loadServerPanel();
  }
  actTimer = setTimeout(pollActivity, activity.building ? 1200 : 5000);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) pollActivity(); });

function buildingText() {
  const { done, total, names } = activity;
  if (total > 1) return `Building ${Math.min(done + 1, total)} of ${total}`;
  return names?.length ? `Building ${names[0]}` : "Building";
}
function drawServer() {
  const st = S.status, pill = $("#server-pill"), on = !!activity.building, down = !!activity.down;
  document.body.classList.toggle("is-building", on);
  const text = down ? "Can't reach Plex" : on ? buildingText() : `${st.server_name || "Plex"}${st.demo ? " (demo)" : ""}`;
  $(".dot", pill).className = `dot ${down ? "down" : on ? "busy" : st.demo ? "demo" : ""}`;
  if ($(".server-text", pill).textContent !== text) $(".server-text", pill).textContent = text;
  pill.setAttribute("aria-label", `${text}. Server details`);
  const now = $("#server-panel .sp-now");
  if (now) { now.hidden = !on; now.textContent = on ? (activity.names || []).join(", ") || "Getting ready" : ""; }
}
async function loadServerPanel() {
  const box = $("#server-panel"), row = (k, v, cls = "") => `<dt>${k}</dt><dd class="${cls}">${v}</dd>`;
  let d;
  try {
    if (!S.libs.length) await loadLibs();
    d = await api("GET", "/api/server");
    // Mentioned only when there is one. GitHub can be slow to answer, so the panel doesn't wait for it.
    api("GET", "/api/update").then((u) => { const now = u.state === "behind" && update.state !== "behind"; update = u; if (now && !box.hidden) loadServerPanel(); }).catch(() => {});
  } catch (e) { if (!box.hidden) box.innerHTML = `<p class="small danger" style="margin:0">${esc(e.message)}</p>`; return; }
  if (box.hidden) return;
  const when = (ts) => {
    const day = (t) => new Date(t).toLocaleDateString("en-US", { timeZone: zone });
    let zone = d.time_zone; try { day(0); } catch { zone = undefined; }
    const t = new Date(ts * 1000).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit", timeZone: zone });
    return day(ts * 1000) === day(Date.now()) || (ts * 1000 > Date.now() && ts * 1000 - Date.now() < 864e5) ? t
      : `${new Date(ts * 1000).toLocaleDateString(undefined, { weekday: "short", timeZone: zone })} ${t}`;
  };
  const focus = box.contains(document.activeElement) ? document.activeElement.dataset.sp : null;
  box.innerHTML = `<b class="sp-name">${esc(S.status.server_name || "Plex")}</b><dl>
      ${row("Status", !d.up ? "Not answering" : S.status.demo ? "Demo data" : "Connected", d.up ? "good" : "bad")}
      ${S.libs.filter((l) => d.sizes[l.key] !== undefined).map((l) => row(esc(l.title), d.sizes[l.key].toLocaleString())).join("")}
      ${row("Last build", d.last_build ? `${when(d.last_build)}${d.problems ? `, <a href="#/settings/activity">${d.problems} problem${d.problems === 1 ? "" : "s"}</a>` : ", all good"}` : "Not yet")}
      ${d.changed || d.rounds > 1 ? row("Changed", `<button type="button" class="link" data-sp="changed">${d.changed ? plural(d.changed, "collection") : "Nothing. See earlier"}</button>`) : ""}
      ${row("Next build", d.next_build ? when(d.next_build) : "Only by hand")}
      ${update.state === "behind" ? row(esc(APP()), `<a href="${esc(update.url)}" target="_blank" rel="noopener">Update available</a>`) : ""}
    </dl>
    <p class="sp-now small muted" hidden></p>
    <div class="sp-acts"><button type="button" data-sp="refresh" ${d.up ? "" : "disabled"}>Refresh libraries</button></div>`;
  drawServer();
  if ($('[data-sp="changed"]', box)) $('[data-sp="changed"]', box).onclick = () => { $("#server-pill").click(); showAllChanges(); };
  $('[data-sp="refresh"]', box).onclick = async (e) => {
    const b = e.currentTarget; b.disabled = true; b.innerHTML = '<span class="spinner small-spin"></span> Reading…';
    try {
      const r = await api("POST", "/api/libraries/refresh"); S.options = {};
      toast("Up to date: " + r.map((l) => `${l.title} ${l.items.toLocaleString()}`).join(" · "));
    } catch (err) { toast(err.message, true); }
    if (!box.hidden) loadServerPanel();
  };
  if (focus) $(`[data-sp="${focus}"]`, box)?.focus();
}
function toggleServerPanel(open) {
  const box = $("#server-panel"), pill = $("#server-pill");
  if (open === !box.hidden) return;
  box.hidden = !open;
  pill.setAttribute("aria-expanded", open);
  if (open) { box.innerHTML = '<p class="small muted" style="margin:0"><span class="spinner small-spin"></span> Checking…</p>'; loadServerPanel(); }
}
$("#server-pill").onclick = () => toggleServerPanel($("#server-panel").hidden);
document.addEventListener("click", (e) => { if (!e.composedPath().includes($("#server-box"))) toggleServerPanel(false); });
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || $("#server-panel").hidden) return;
  toggleServerPanel(false); $("#server-pill").focus();
});
async function buildAllNow() {
  try { await buildApi("POST", "/api/run-all", { background: true }); jobSeen = true; watchJob(); pollProgress(); }
  catch (err) { toast(err.message, true); }
}

async function loadLibs() {
  S.libs = await api("GET", "/api/libraries");
  if (!S.libs.find((l) => l.key === S.lib)) S.lib = S.libs[0]?.key || null;
}
async function libOptions(key) {
  if (!S.options[key]) S.options[key] = await api("GET", `/api/libraries/${key}/options`);
  return S.options[key];
}
function setLib(key) { S.lib = key; localStorage.setItem("sw.lib", key); }

async function route() {
  closeModal();
  toggleServerPanel(false);
  const hash = location.hash.slice(1) || "/";
  const [path, query] = hash.split("?");
  const params = new URLSearchParams(query || "");
  try {
    if (!S.status) { await refreshStatus(); pollActivity(); }
    if (!S.meta) S.meta = await api("GET", "/api/meta");
    if (!S.status.connected && !path.startsWith("/setup")) { location.hash = "#/setup"; return; }
    $("#topbar").hidden = path.startsWith("/setup");
    const inHome = ["/", "/new", "/packs", "/import", "/arrange", "/home-screen", "/franchises"].includes(path) || path.startsWith("/edit");
    $$("[data-route]").forEach((a) => {
      const on = a.dataset.route === "home" ? inHome : path.startsWith("/settings");
      a.classList.toggle("active", on);
      if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    });
    if (document.body.dataset.page === "home") S.homeY = window.scrollY;  // where to come back to
    document.body.dataset.page = path.split("/")[1] || "home";
    if (path !== "/" && picked) stopPicking();
    if (path !== "/") window.scrollTo(0, 0);
    if (S.status.connected && !S.libs.length) await loadLibs();
    if (!S.newsChecked && S.status.connected && !path.startsWith("/setup")) { S.newsChecked = true; setTimeout(checkWhatsNew, 700); }
    if (path.startsWith("/setup")) return viewSetup(params);
    if (path === "/") { await viewHome(); window.scrollTo(0, S.homeY || 0); return; }
    if (path.startsWith("/edit/")) return viewEditor(path.split("/")[2], params);
    if (path === "/new") return viewNew();
    if (path === "/packs") return viewPacks();
    if (path === "/arrange") return viewArrange();
    if (path === "/home-screen") { await viewHomeScreen(); return; }
    if (path === "/franchises") return viewFranchises();
    if (path === "/import") return viewImport();
    if (path === "/settings" || path.startsWith("/settings/")) return viewSettings(path.split("/")[2]);
    app.innerHTML = `<div class="empty-state"><h2>Page not found</h2><a href="#/">Go home</a></div>`;
  } catch (e) {
    app.innerHTML = `<div class="card"><h2>Something went wrong</h2><p class="muted">${esc(e.message)}</p>
      <div class="row"><button onclick="location.reload()">Reload</button><a class="btn" href="#/settings">Settings</a></div></div>`;
  }
}
window.addEventListener("hashchange", route);

// ---------------------------------------------------------------------------
// setup
// ---------------------------------------------------------------------------
function viewSetup(params) {
  const step = params.get("step") || (S.status.connected ? "extras" : "connect");
  const dots = (n) => `<div class="steps">${[1, 2, 3].map((i) => `<i class="${i <= n ? "on" : ""}"></i>`).join("")}</div>`;
  if (step === "connect") {
    const away = S.status.error;  // connected before, but Plex can't be reached now
    app.innerHTML = `<div class="setup">${away ? "" : dots(1)}
      <img class="logo" src="/static/icon.svg" alt="">
      ${away ? `<h1>Can't connect to Plex</h1>
      <p class="lead">Your collections and settings are safe. ${esc(APP())} opens by itself as soon as Plex answers.</p>
      <p class="muted small"><span class="spinner small-spin"></span> ${esc(away)}</p>
      <button id="plex-signin">Sign in again</button>` : `<h1>Welcome to ${esc(APP())}</h1>
      <p class="lead">Build and manage Plex collections in a few clicks. You'll see exactly what goes in before anything changes.</p>
      <button class="primary big" id="plex-signin">Sign in with Plex</button>`}
      <div id="signin-state" class="muted small" style="margin-top:14px"></div>
      <details class="more"><summary>Other ways to connect</summary>
        <div class="card stack">
          <h3>Enter your server address</h3>
          <label class="field"><span>Plex address (for example http://192.168.1.10:32400)</span><input type="url" id="m-url" placeholder="http://192.168.1.10:32400"></label>
          <label class="field"><span>Plex token (<a href="https://support.plex.tv/articles/204059436-finding-an-authentication-token-x-plex-token/" target="_blank" rel="noopener">how to find it</a>)</span><input type="password" id="m-token"></label>
          <div class="row end"><button id="m-go">Connect</button></div>
        </div>
        <div class="card"><h3>Just look around</h3><p class="muted small">Try ${esc(APP())} on a pretend library. Nothing touches your real server.</p><button id="demo-go">Use demo data</button></div>
      </details></div>`;
    $("#plex-signin").onclick = plexSignIn;
    $("#m-go").onclick = async () => {
      try { await api("POST", "/api/setup/manual", { url: $("#m-url").value, token: $("#m-token").value });
        await afterConnect(); } catch (e) { toast(e.message, true); }
    };
    $("#demo-go").onclick = async () => { await api("POST", "/api/setup/demo"); await afterConnect(); };
    if (away) waitForPlex();
    return;
  }
  if (step === "extras") {
    app.innerHTML = `<div class="setup">${dots(2)}
      <h1>Optional extras</h1>
      <p class="lead">Free API keys unlock trending and popular lists. You can skip this and add them later in Settings.</p>
      <div class="card stack">
        ${keyField("x-tmdb", "tmdb", 'TMDB API key or read access token — <a href="https://www.themoviedb.org/settings/api" target="_blank" rel="noopener">get one free</a>', "", "Paste your TMDB key")}
        ${keyField("x-trakt", "trakt", 'Trakt Client ID — <a href="https://developer.trakt.tv/apps" target="_blank" rel="noopener">create an app</a> (any name, redirect urn:ietf:wg:oauth:2.0:oob)', "", "Paste your Trakt Client ID")}
        ${keyField("x-mdb", "mdblist", 'MDBList API key — <a href="https://mdblist.com/preferences/" target="_blank" rel="noopener">get one free</a> under API Access', "", "Paste your MDBList key")}
        <p class="small muted">Public MDBList links work without a key. With one, you can pick from your own lists and search others.</p>
        <div class="row end"><button class="ghost" id="x-skip">Skip for now</button><button class="primary" id="x-save">Save and continue</button></div>
      </div></div>`;
    wireKeyTests(app);
    $("#x-skip").onclick = () => (location.hash = "#/setup?step=done");
    $("#x-save").onclick = async () => {
      await api("POST", "/api/settings", { tmdb_key: $("#x-tmdb").value, trakt_client_id: $("#x-trakt").value, mdblist_key: $("#x-mdb").value });
      location.hash = "#/setup?step=done";
    };
    return;
  }
  // done
  app.innerHTML = `<div class="setup">${dots(3)}
    <h1>You're all set</h1>
    <p class="lead">Connected to <b>${esc(S.status.server_name)}</b>. Pick the libraries you want to manage:</p>
    <div class="card" id="setup-libs" style="margin-bottom:22px"></div>
    <div class="row" style="justify-content:center"><a class="btn primary big" href="#/packs">Pick some starter packs</a><a class="btn big" href="#/edit/new">Make my own</a></div>
    <p class="small muted" style="margin-top:20px">Coming from Kometa? <a href="#/import">Import your config</a>. You can change libraries later in Settings.</p></div>`;
  libraryPicker($("#setup-libs"));
}

function waitForPlex() {
  const here = $(".setup");
  setTimeout(async () => {
    if (!here.isConnected) return;
    try { await refreshStatus(); } catch { /* Shelfwise is restarting: look again */ }
    if (!here.isConnected || location.hash.includes("step=")) return;
    if (S.status.connected) location.hash = "#/"; else waitForPlex();
  }, 4000);
}

async function afterConnect() {
  S.options = {}; S.libs = [];
  await refreshStatus();
  await loadLibs();
  location.hash = "#/setup?step=extras";
}

async function plexSignIn() {
  const state = $("#signin-state");
  const popup = window.open("", "plexauth", "width=600,height=740");
  let pin;
  try { pin = await api("POST", "/api/auth/plex/start", {}); }
  catch (e) { if (popup) popup.close(); state.textContent = e.message; return; }
  if (popup) popup.location = pin.auth_url;
  state.innerHTML = popup
    ? `<span class="spinner"></span> Waiting for you to approve in the Plex window…`
    : `Your browser blocked the pop-up. <a href="${esc(pin.auth_url)}" target="_blank" rel="noopener">Open the Plex sign-in page</a>, then come back here.`;
  const started = Date.now();
  while (Date.now() - started < 5 * 60 * 1000) {
    await new Promise((r) => setTimeout(r, 2000));
    let r;
    try { r = await api("GET", `/api/auth/plex/poll?pin_id=${pin.pin_id}`); } catch (e) { state.textContent = e.message; return; }
    if (r.status === "waiting") continue;
    if (popup) popup.close();
    if (r.status === "connected") { await afterConnect(); return; }
    // choose a server
    state.innerHTML = `<div class="card"><h3>Which server?</h3><div class="server-pick">${r.servers.map((s) => `
      <button data-id="${esc(s.id)}" ${s.reachable ? "" : 'data-unreachable="1"'}><span>${esc(s.name)}${s.owned ? "" : ' <span class="badge">shared with you</span>'}</span>
      <span class="small ${s.reachable ? "muted" : "danger"}">${s.reachable ? esc(s.url) : "can't reach it"}</span></button>`).join("")}</div>
      <p class="small muted">If ${esc(APP())} can't reach your server, enter its address below.</p>
      <input type="url" id="sv-url" placeholder="http://192.168.1.10:32400"></div>`;
    $$(".server-pick button", state).forEach((b) => (b.onclick = async () => {
      try { await api("POST", "/api/auth/plex/select", { id: b.dataset.id, url: $("#sv-url").value || null }); await afterConnect(); }
      catch (e) { toast(e.message, true); }
    }));
    return;
  }
  state.textContent = "Sign-in timed out. Try again.";
}

// ---------------------------------------------------------------------------
// home
// ---------------------------------------------------------------------------
function libTabs(onPick) {
  if (S.libs.length < 2) return "";
  return `<div class="tabs">${S.libs.map((l) => `<button data-lib="${l.key}" class="${l.key === S.lib ? "on" : ""}">${esc(l.title)}</button>`).join("")}</div>`;
}
function wireLibTabs(rerender) {
  $$(".tabs [data-lib]").forEach((b) => (b.onclick = () => { setLib(b.dataset.lib); rerender(); }));
}

const svg = (d, size = 18, w = 2) => `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
const ICON = {
  dots: (n = 18) => `<svg width="${n}" height="${n}" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="19" cy="12" r="2"/></svg>`,
  search: () => svg('<circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/>'),
  back: () => svg('<path d="m15 5-7 7 7 7"/>', 20),
  next: () => svg('<path d="m9 6 6 6-6 6"/>', 14, 2.2),
  pen: () => svg('<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 1 1 3 3L7 19l-4 1 1-4z"/>', 16),
  x: (n = 16) => svg('<path d="M6 6l12 12M18 6 6 18"/>', n),
};
/* The libraries as the page title: the open one is the heading, the others switch to it. */
function libTitles(prefix = "") {
  const cur = S.libs.find((l) => l.key === S.lib);
  return `<div class="lib-titles">${prefix ? `<h1>${prefix} ${esc(cur?.title || "")}</h1>` : ""}${S.libs.map((l) => (l.key === S.lib
    ? (prefix ? "" : `<h1>${esc(l.title)}</h1>`) : `<button type="button" data-lib="${l.key}">${esc(l.title)}</button>`)).join("")}</div>`;
}

let homeFilter = "all";
const store = { get(k, d) { try { return localStorage.getItem(k) ?? d; } catch (e) { return d; } }, set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private mode */ } } };
let homeSort = store.get("sw-sort", "order");
let homeSearch = "";
const HOME_SORTS = { order: "Your order", name: "Name A–Z", size: "Most titles", built: "Last built", newest: "Newest first", oldest: "Oldest first" };
function sortCollections(list) {
  const by = {
    name: (a, b) => a.rule.name.localeCompare(b.rule.name, undefined, { numeric: true, sensitivity: "base" }),
    size: (a, b) => (itemCount(b) ?? -1) - (itemCount(a) ?? -1),
    built: (a, b) => (b.last_run || 0) - (a.last_run || 0),
    newest: (a, b) => (b.created || 0) - (a.created || 0) || b.id - a.id,
    oldest: (a, b) => (a.created || 0) - (b.created || 0) || a.id - b.id,
  }[homeSort];
  return by ? [...list].sort(by) : list;
}
function nameHue(name) { let h = 0; for (const ch of name) h = (h * 31 + ch.charCodeAt(0)) % 360; return h; }
function itemCount(c) { const m = /(\d+) items/.exec(c.last_message || ""); return m ? Number(m[1]) : null; }
// ---- seasons (mirrors app/seasons.py)
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const mmdd = (v) => { const m = /^(\d{1,2})-(\d{1,2})$/.exec(v || ""); return m ? [Number(m[1]), Number(m[2])] : null; };
const fmtMD = (v) => { const p = mmdd(v); return p ? `${MONTHS[p[0] - 1]} ${p[1]}` : "?"; };
function inSeason(s, d = new Date()) {
  if (!s || !s.enabled) return true;
  const a = mmdd(s.start), b = mmdd(s.end); if (!a || !b) return true;
  const t = (d.getMonth() + 1) * 100 + d.getDate(), A = a[0] * 100 + a[1], B = b[0] * 100 + b[1];
  return A <= B ? t >= A && t <= B : t >= A || t <= B;
}

function cardState(c) {
  if (c.rule.draft) return ["draft", "Draft"];
  if (c.rule.season && c.rule.season.enabled && !inSeason(c.rule.season)) return ["paused", "Off season"];
  if (c.last_status === "error") return ["warn", "Needs attention"];
  if (c.last_status === "empty") return ["warn", "Empty"];
  if (!c.rule.enabled) return ["paused", "Paused"];
  if (!c.last_run) return ["draft", "Not built"];
  return ["live", "Live"];
}

const onHome = () => ["", "/"].includes(location.hash.slice(1).split("?")[0]);
// ---------------------------------------------------------------------------
// selecting several collections: ⋯ › Select, or press and hold a poster on a phone
// ---------------------------------------------------------------------------
let picked = null;  // ids while selecting, otherwise null
function startPicking(id = null) {
  picked = new Set(id === null ? [] : [id]);
  drawPicks();
  if (id === null) $("#pick-all")?.focus();
}
function stopPicking() { picked = null; drawPicks(); }
function pick(id) { if (!picked.delete(id)) picked.add(id); drawPicks(); }
const pickShown = () => $$(".wall-card:not([hidden])", app).map((el) => Number(el.dataset.id));

function drawPicks() {
  document.body.classList.toggle("picking", !!picked);
  const bar = $("#pick-bar");
  if (!bar) return;
  if (picked) picked = new Set(S.collections.filter((c) => c.rule.library === S.lib && picked.has(c.id)).map((c) => c.id));  // some may be gone
  const n = picked ? picked.size : 0;
  $$(".wall-card", app).forEach((el) => {
    const on = !!picked && picked.has(Number(el.dataset.id)), art = $(".wall-art", el);
    const name = $(".wall-meta b", el).textContent;
    el.classList.toggle("picked", on);
    art.setAttribute("aria-label", `${picked ? "Select" : "Open"} ${name}`);
    if (picked) art.setAttribute("aria-pressed", on); else art.removeAttribute("aria-pressed");
  });
  bar.hidden = !n;
  if (!n) $(".menu", bar)?.remove();
  if (!picked) return;
  $(".pick-title").textContent = n ? `${n} selected` : "Pick collections";
  $('[data-p="build"]', bar).textContent = `Build ${n}`;
  const shown = pickShown();
  $("#pick-all").textContent = shown.length && shown.every((id) => picked.has(id)) ? "Select none" : "Select all";
}

function wirePicking() {
  const bar = $("#pick-bar");
  if (!bar) { stopPicking(); return; }
  $("#pick-done").onclick = stopPicking;
  $("#pick-all").onclick = () => {
    const shown = pickShown(), all = shown.every((id) => picked.has(id));
    shown.forEach((id) => (all ? picked.delete(id) : picked.add(id)));
    drawPicks();
  };
  const chosen = () => S.collections.filter((c) => picked.has(c.id));
  const count = (n) => `${n} collection${n === 1 ? "" : "s"}`;
  const send = async (body, done) => {
    try {
      const r = await (body.action === "build" ? buildApi : api)("POST", "/api/collections/selected", { ids: [...picked], ...body });
      done(r);
    } catch (e) { toast(e.message, true); }
  };
  const go = {
    build: async () => {
      let ask;
      try { ask = await askTakeOver({ ids: [...picked] }, picked.size); } catch (e) { return toast(e.message, true); }
      if (ask && picked) send({ action: "build", take_over: ask.take_over }, () => { jobSeen = true; stopPicking(); watchJob(); pollProgress(); });
    },
    poster: () => postersModal([...picked]),
    schedule: () => {
      const now = new Set(chosen().map((c) => c.rule.schedule)), same = now.size === 1 ? [...now][0] : "";
      modal(`<h2>When should ${picked.size === 1 ? "it" : "they"} rebuild?</h2>
        <p class="muted small">Changes only the schedule of ${count(picked.size)}.${same ? "" : " They have different schedules now."}</p>
        <div class="pick-sched">${Object.entries(S.meta.schedules).map(([k, v]) => `<label class="check"><input type="radio" name="ps" value="${k}" ${k === same ? "checked" : ""}> ${esc(v)}</label>`).join("")}</div>
        <div class="row end" style="margin-top:18px"><button data-x="no">Cancel</button><button class="primary" data-x="yes" ${same ? "" : "disabled"}>Save</button></div>`, (el) => {
        const save = $('[data-x="yes"]', el);
        $$("input", el).forEach((i) => (i.onchange = () => (save.disabled = false)));
        $('[data-x="no"]', el).onclick = closeModal;
        save.onclick = () => {
          const schedule = $("input:checked", el).value;
          save.disabled = true;
          send({ action: "schedule", schedule }, (r) => { toast(`Schedule saved for ${count(r.changed)}`); viewHome(); }).finally(closeModal);
        };
      });
    },
    pause: () => send({ action: "pause" }, (r) => { toast(`Paused ${count(r.changed)}`); viewHome(); }),
    resume: () => send({ action: "resume" }, (r) => { toast(`Resumed ${count(r.changed)}`); viewHome(); }),
    del: async () => {
      const list = chosen(), names = list.slice(0, 8).map((c) => esc(c.rule.name)).join(", ") + (list.length > 8 ? ` and ${list.length - 8} more` : "");
      const ok = await confirmBox(`Delete ${count(list.length)}?`, `${names}. ${esc(APP())} will stop managing ${list.length === 1 ? "it" : "them"}. Your movies and shows aren't touched.`, "Delete",
        list.every((c) => c.rule.draft) ? "" : `<label class="check"><input type="checkbox" name="plex" checked> Also remove ${list.length === 1 ? "the collection" : "them"} from Plex</label>`);
      if (!ok || !picked) return;
      $$("button", bar).forEach((b) => (b.disabled = true));
      $('[data-p="build"]', bar).innerHTML = '<span class="spinner small-spin"></span> Deleting…';
      await send({ action: "delete", remove_from_plex: !!ok.checks.plex }, (r) => {
        toast(`Deleted ${count(r.changed)}${r.failed.length ? `. Couldn't delete ${r.failed.slice(0, 3).join(", ")}${r.failed.length > 3 ? "…" : ""}` : ""}`, !!r.failed.length);
        if (!r.failed.length) stopPicking();
      });
      viewHome();
    },
    more: () => {
      if ($(".menu", bar)) return $(".menu", bar).remove();
      const list = chosen(), m = document.createElement("div");
      m.className = "menu";
      m.innerHTML = `${list.some((c) => c.rule.enabled) ? '<button data-m="pause">Pause</button>' : ""}
        ${list.some((c) => !c.rule.enabled) ? '<button data-m="resume">Resume</button>' : ""}
        <button class="danger" data-m="del">Delete</button>`;
      $$("[data-m]", m).forEach((x) => (x.onclick = () => { m.remove(); go[x.dataset.m](); }));
      bar.appendChild(m);
      $("[data-m]", m).focus();
    },
  };
  $$("[data-p]", bar).forEach((b) => (b.onclick = (e) => { e.stopPropagation(); go[b.dataset.p](); }));

  // press and hold on a touch screen
  $$(".wall-art", app).forEach((art) => {
    let timer = null, x = 0, y = 0, held = false;
    const stop = () => clearTimeout(timer);
    art.addEventListener("pointerdown", (e) => {
      held = false; stop();
      if (e.pointerType !== "touch" || picked) return;
      x = e.clientX; y = e.clientY;
      timer = setTimeout(() => { held = true; navigator.vibrate?.(12); startPicking(Number(art.closest(".wall-card").dataset.id)); }, 480);
    });
    art.addEventListener("pointermove", (e) => { if (Math.hypot(e.clientX - x, e.clientY - y) > 10) stop(); });
    ["pointerup", "pointercancel", "pointerleave"].forEach((ev) => art.addEventListener(ev, stop));
    art.addEventListener("contextmenu", (e) => { if (e.pointerType === "touch" || held || matchMedia("(hover: none)").matches) e.preventDefault(); });
    art.addEventListener("click", (e) => { if (held) { held = false; e.stopImmediatePropagation(); e.preventDefault(); } }, true);  // letting go isn't a tap
  });
  drawPicks();
}
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || !picked || !$("#modal").hidden || !$("#server-panel").hidden) return;
  const m = $("#pick-bar .menu");
  if (m) { m.remove(); $('#pick-bar [data-p="more"]').focus(); } else stopPicking();
}, true);

async function viewHome() {
  // Builds call this when they finish. If you've moved on (say, to the editor), leave that page alone.
  if (!onHome()) return;
  const cols = await api("GET", "/api/collections");
  if (!onHome()) return;
  S.collections = cols;
  const mine = S.collections.filter((c) => c.rule.library === S.lib).sort(byPlexOrder);
  const counts = { all: mine.length, live: 0, draft: 0, warn: 0 };
  mine.forEach((c) => { const k = cardState(c)[0]; if (k in counts) counts[k]++; });
  const keep = { all: () => true, live: (c) => cardState(c)[0] === "live", draft: (c) => cardState(c)[0] === "draft", warn: (c) => cardState(c)[0] === "warn" }[homeFilter] || (() => true);
  const shown = sortCollections(mine.filter(keep));
  const sched = S.meta.schedules;
  const lib = S.libs.find((l) => l.key === S.lib);
  const card = (c) => {
    const r = c.rule, [kind, label] = cardState(c), n = itemCount(c), hue = nameHue(r.name);
    const titles = n !== null ? `${n} title${n === 1 ? "" : "s"}` : "";
    const often = { "6h": "every 6 hours", weekly: "weekly", manual: "manual" }[r.schedule] || "";  // daily goes without saying
    const meta = r.draft ? (c.last_status === "held" ? "Draft · already in Plex" : "Draft")
      : kind === "warn" ? esc(label === "Empty" ? "Empty: nothing matches" : c.last_message || "Something went wrong")
      : label === "Off season" ? `Back ${fmtMD(r.season.start)}`
      : kind !== "live" ? label
      : [titles, r.season && r.season.enabled ? `until ${fmtMD(r.season.end)}` : often].filter(Boolean).join(" · ") || "Built";
    return `<article class="wall-card ${kind}" data-id="${c.id}">
      <button class="wall-art" data-a="edit" aria-label="Open ${esc(r.name)}"
        style="background: radial-gradient(120% 80% at 20% 10%, hsl(${hue} 80% 58%) 0%, transparent 60%), linear-gradient(170deg, hsl(${hue} 75% 52%) 0%, hsl(${(hue + 20) % 360} 70% 10%) 75%)">
        <span class="wall-fallback"><span>${esc(r.name)}</span></span>
        <img alt="" loading="lazy" draggable="false" src="/api/collections/${c.id}/poster?v=${Math.round(c.last_run || 0)}" onerror="this.remove()">
        <span class="pick-dot" aria-hidden="true">${svg('<path d="M5 12.5l4.5 4.5L19 7.5"/>', 15, 3.4)}</span>
      </button>
      <div class="wall-meta"><div><b title="${esc(r.name)}">${esc(r.name)}</b><span class="wall-line"><small title="${esc(c.last_message || "")}">${meta}</small>${kind === "live" && c.change && !c.change.new ? `<button type="button" class="delta" data-a="changes" aria-label="See what changed in ${esc(r.name)}: ${c.change.added} added, ${c.change.removed} removed">${deltaHtml(c.change)}</button>` : ""}</span></div>
        <button class="more-btn" data-a="menu" aria-label="More actions for ${esc(r.name)}">${ICON.dots(16)}</button></div>
    </article>`;
  };
  if (homeFilter !== "all" && !counts[homeFilter]) homeFilter = "all";  // the last one was fixed or built
  const link = (k, label) => (counts[k] ? `<button type="button" class="sub-link ${k} ${homeFilter === k ? "on" : ""}" data-filter="${homeFilter === k ? "all" : k}" aria-pressed="${homeFilter === k}">${label}${homeFilter === k ? ICON.x(12) : ""}</button>` : "");
  const built = counts.all - counts.draft;
  app.innerHTML = `
    <section class="wall-head">
      ${libTitles()}
      <h1 class="pick-title" aria-live="polite"></h1>
      <span class="spacer"></span>
      <div class="wall-tools">
        ${mine.length > 1 ? `<button type="button" class="icon-btn q-toggle" id="q-toggle" aria-label="Search" aria-expanded="${!!homeSearch}">${ICON.search()}</button>` : ""}
        ${mine.length ? `<button type="button" class="icon-btn" id="wall-more" data-a="menu" aria-label="More actions" aria-haspopup="true">${ICON.dots()}</button>` : ""}
      </div>
      ${mine.length > 1 ? `<label class="wall-search ${homeSearch ? "open" : ""}">${ICON.search()}<input type="search" id="wall-q" placeholder="Search" value="${esc(homeSearch)}" aria-label="Search collections"></label>` : ""}
      <a class="btn primary wall-new" href="#/new">New collection</a>
      <div class="pick-acts"><button type="button" class="quiet-btn" id="pick-all">Select all</button><button type="button" id="pick-done">Done</button></div>
    </section>
    ${mine.length ? `<div class="wall-sub">
      <button type="button" class="sub-link" data-filter="all">${mine.length} collection${mine.length === 1 ? "" : "s"}</button>
      ${link("warn", `<i></i>${counts.warn} need${counts.warn === 1 ? "s" : ""} attention`)}
      ${link("draft", `${counts.draft} draft${counts.draft === 1 ? "" : "s"}`)}
      ${homeFilter === "draft" ? `<button type="button" class="sub-link go" data-drafts>Build ${counts.draft === 1 ? "it" : "them all"}</button>` : ""}
      <span class="spacer"></span>
      ${mine.length > 1 ? `<label class="wall-sort"><span class="sr-only">Sort by</span><select id="wall-sort" class="quiet">${Object.entries(HOME_SORTS).map(([k, l]) => `<option value="${k}" ${homeSort === k ? "selected" : ""}>${l}</option>`).join("")}</select></label>` : ""}
    </div>` : ""}
    ${!mine.length ? `<div class="card empty-state"><h2>No collections here yet</h2>
        <p class="muted">The quickest start is a starter pack: decades, genres, studios and more, built from what you actually have.</p>
        <div class="row"><a class="btn primary" href="#/packs">Browse starter packs</a><a class="btn" href="#/edit/new">Make my own</a><a class="btn" href="#/import">Import from Kometa</a></div></div>`
      : `<div class="wall">${shown.map(card).join("")}</div>
        <p class="muted" id="wall-none" ${shown.length ? "hidden" : ""}>Nothing matches${homeSearch ? " your search" : " this filter"}.</p>
        <div class="pick-bar" id="pick-bar" role="toolbar" aria-label="For the selected collections" hidden>
          <button type="button" class="primary" data-p="build"></button>
          <button type="button" data-p="poster">Poster</button>
          <button type="button" data-p="schedule">Schedule</button>
          <button type="button" class="icon-btn" data-p="more" aria-label="More for the selected collections" aria-haspopup="true">${ICON.dots()}</button>
        </div>`}`;
  const applySearch = () => {
    const q = homeSearch.trim().toLowerCase();
    let any = false;
    $$(".wall-card", app).forEach((el) => {
      const c = S.collections.find((x) => String(x.id) === el.dataset.id);
      const hit = !q || (c && c.rule.name.toLowerCase().includes(q));
      el.hidden = !hit; any = any || hit;
    });
    const none = $("#wall-none", app);
    if (none) { none.hidden = any; none.textContent = q ? "Nothing matches your search." : "Nothing matches this filter."; }
    drawPicks();
  };
  if ($("#wall-q", app)) {
    $("#wall-q", app).oninput = (e) => { homeSearch = e.target.value; applySearch(); };
    $("#wall-sort", app).onchange = (e) => { homeSort = e.target.value; store.set("sw-sort", homeSort); viewHome(); };
    applySearch();
  }
  $$("[data-lib]", app).forEach((b) => (b.onclick = () => { setLib(b.dataset.lib); homeFilter = "all"; homeSearch = ""; viewHome(); }));
  $$("[data-filter]", app).forEach((b) => (b.onclick = () => { homeFilter = b.dataset.filter; viewHome(); }));
  if ($("#q-toggle")) $("#q-toggle").onclick = (e) => {
    const box = $(".wall-search", app), open = box.classList.toggle("open");
    e.currentTarget.setAttribute("aria-expanded", open);
    if (open) $("#wall-q").focus(); else if (homeSearch) { homeSearch = $("#wall-q").value = ""; applySearch(); }
  };
  if (S.openPosters) { S.openPosters = false; if (mine.length) postersModal(); else toast("No collections in this library yet"); }
  const buildDrafts = async () => {
    const withArr = mine.filter((c) => c.rule.draft && c.rule.arr && c.rule.arr.add_missing).length;
    const ok = await confirmBox(`Build ${counts.draft} drafts?`, `They'll be built one after another in the background${counts.draft > 20 ? ", which can take a while" : ""}. You can keep using the app.${withArr ? ` ${withArr} of them also send missing titles to Radarr/Sonarr.` : ""}`, "Build");
    if (!ok) return;
    try {
      const ask = await askTakeOver({ ids: mine.filter((c) => c.rule.draft).map((c) => c.id) }, counts.draft);
      if (!ask) return;
      await buildApi("POST", "/api/build-drafts", { library: S.lib, take_over: ask.take_over }); jobSeen = true; watchJob();
    }
    catch (e) { toast(e.message, true); }
  };
  $$("[data-drafts]", app).forEach((b) => (b.onclick = buildDrafts));
  watchJob();
  pollProgress();
  const closeMenus = () => $$(".menu", app).forEach((m) => m.remove());
  document.onclick = (e) => { if (!e.target.closest(".menu, [data-a=menu]")) closeMenus(); };
  if ($("#wall-more")) $("#wall-more").onclick = (e) => {
    const host = $(".wall-tools", app), open = $(".menu", host);
    closeMenus(); if (open) return;
    const m = document.createElement("div");
    m.className = "menu down";
    m.innerHTML = `${mine.length > 1 ? '<button data-m="select">Select</button><button data-m="arrange">Arrange</button>' : ""}
      <button data-m="home">Home screen</button>
      <button data-m="posters">Change posters</button>
      ${built ? '<button data-m="all">Build all</button>' : ""}
      ${counts.draft ? `<button data-m="drafts">Build ${counts.draft} draft${counts.draft === 1 ? "" : "s"}</button>` : ""}`;
    const go = { arrange: () => (location.hash = "#/arrange"), home: () => (location.hash = "#/home-screen"), posters: () => postersModal(), select: () => startPicking(), all: buildAllNow, drafts: buildDrafts };
    $$("[data-m]", m).forEach((x) => (x.onclick = () => { closeMenus(); go[x.dataset.m](); }));
    host.appendChild(m);
    $("[data-m]", m).focus();
  };
  wirePicking();
  $$(".wall-card").forEach((el) => {
    const id = el.dataset.id;
    const c = S.collections.find((x) => String(x.id) === id);
    const act = async (a, b) => {
      if (a === "edit" && picked) return pick(c.id);
      if (a === "changes") return picked ? pick(c.id) : showChanges(c.id);
      if (a === "edit") location.hash = `#/edit/${id}`;
      if (a === "run") {
        closeMenus();
        let ask;
        try { ask = await askTakeOver({ ids: [c.id] }); } catch (err) { return toast(err.message, true); }
        if (!ask) return;
        el.dataset.local = "1";
        buildOverlay(el, { pct: 0, step: "Starting" });
        pollProgress();
        try { const r = await buildApi("POST", `/api/collections/${id}/run?take_over=${ask.take_over}`); toast(r.message, r.status === "error", seeChange(r, c.id)); }
        catch (err) { toast(err.message, true); }
        viewHome();
      }
      if (a === "pause") {
        closeMenus();
        await api("PUT", `/api/collections/${id}`, { rule: { ...c.rule, enabled: !c.rule.enabled } });
        toast(c.rule.enabled ? "Paused: it won't rebuild on its own" : "Resumed"); viewHome();
      }
      if (a === "dup") {
        closeMenus();
        const names = new Set(S.collections.filter((x) => x.rule.library === c.rule.library).map((x) => x.rule.name.toLowerCase()));
        let name = `${c.rule.name} (copy)`, n = 2;
        while (names.has(name.toLowerCase())) name = `${c.rule.name} (copy ${n++})`;
        const rule = JSON.parse(JSON.stringify(c.rule));
        Object.assign(rule, { name, draft: true });
        delete rule.sort_title;
        try { const row = await api("POST", "/api/collections", { rule }); toast(`Made “${name}”. Change what you like, then build it.`); location.hash = `#/edit/${row.id}`; }
        catch (err) { toast(err.message, true); }
      }
      if (a === "back") {
        closeMenus();
        const ok = await confirmBox(`Restore the original “${esc(c.rule.name)}”?`, `In Plex it goes back to how it was before ${esc(APP())} took it over. Your version stays here as a draft.`, "Restore");
        if (!ok) return;
        el.dataset.local = "1";
        buildOverlay(el, { pct: 0, step: "Restoring" });
        try { toast((await api("POST", `/api/collections/${id}/put-back`)).message); } catch (err) { toast(err.message, true); }
        viewHome();
      }
      if (a === "del") {
        closeMenus();
        const ok = await confirmBox(`Delete “${c.rule.name}”?`, `${esc(S.status.app_name || "Shelfwise")} will stop managing it.`, "Delete",
          c.rule.draft ? "" : `<label class="check"><input type="checkbox" name="plex" checked> Also remove the collection from Plex</label>`);
        if (!ok) return;
        await api("DELETE", `/api/collections/${id}?remove_from_plex=${!!ok.checks.plex}`);
        toast("Deleted"); viewHome();
      }
      if (a === "menu") {
        const open = $(".menu", el); closeMenus(); if (open) return;
        const m = document.createElement("div");
        m.className = "menu";
        m.innerHTML = `<button data-m="edit">${c.rule.draft ? "Preview & build" : "Edit"}</button>
          ${c.rule.draft ? "" : '<button data-m="run">Build now</button>'}
          ${c.rule.draft ? "" : `<button data-m="pause">${c.rule.enabled ? "Pause" : "Resume"}</button>`}
          <button data-m="dup">Duplicate</button>
          ${c.original ? '<button data-m="back">Restore original</button>' : ""}
          <button class="danger" data-m="del">Delete</button>`;
        $$("[data-m]", m).forEach((x) => (x.onclick = () => act(x.dataset.m, x)));
        el.appendChild(m);
        $("[data-m]", m).focus();
      }
    };
    $$("[data-a]", el).forEach((b) => (b.onclick = (e) => { e.stopPropagation(); act(b.dataset.a, b); }));
  });
}

// ---------------------------------------------------------------------------
// filter form (used by library sources and the "only keep" filters)
// ---------------------------------------------------------------------------
let formSeq = 0;
const joinList = (v, word = "or") => { const a = [].concat(v || []); return a.length < 2 ? a.join("") : `${a.slice(0, -1).join(", ")} ${word} ${a[a.length - 1]}`; };
// Every filter: its name, the settings it covers, and how it reads once it's set.
const FILTERS = [
  { id: "genres", name: "Genre", keys: ["genres"], text: (f) => joinList(f.genres, f.genre_mode === "all" ? "and" : "or") },
  { id: "decade", name: "Decade", keys: ["decade"], text: (f) => `${f.decade}s` },
  { id: "year", name: "Year", keys: ["year_min", "year_max"], text: (f) => (f.year_min && f.year_max ? (f.year_min === f.year_max ? `${f.year_min}` : `${f.year_min} to ${f.year_max}`) : f.year_min ? `${f.year_min} or later` : `${f.year_max} or earlier`) },
  { id: "min_rating", name: "Rating", keys: ["min_rating"], text: (f) => `${f.min_rating} or higher` },
  { id: "studio", name: "Studio", keys: ["studio"], text: (f) => netList(f.studio) },
  { id: "network", name: "Network", keys: ["network"], text: (f) => netList(f.network) },
  { id: "watch", name: "Watched", keys: ["unwatched", "watched"], text: (f) => (f.unwatched ? "Unwatched only" : "Watched only") },
  { id: "added_within_days", name: "Added to Plex", keys: ["added_within_days"], text: (f) => `In the last ${f.added_within_days} days` },
  { id: "content_rating", name: "Content rating", keys: ["content_rating"], text: (f) => joinList(f.content_rating) },
  { id: "actor", name: "Actor", keys: ["actor"], extra: true, text: (f) => joinList(f.actor) },
  { id: "director", name: "Director", keys: ["director"], extra: true, text: (f) => joinList(f.director) },
  { id: "collection", name: "In collection", keys: ["collection"], extra: true, text: (f) => joinList(f.collection) },
  { id: "path_contains", name: "File path", keys: ["path_contains"], extra: true, text: (f) => joinList(f.path_contains) },
  { id: "audio_language", name: "Audio", keys: ["audio_language"], extra: true, text: (f) => joinList(f.audio_language) },
  { id: "title_contains", name: "Title has", keys: ["title_contains"], extra: true, text: (f) => `${f.title_contains}` },
];
const filterSet = (d, f) => d.keys.some((k) => (Array.isArray(f[k]) ? f[k].length : f[k]));
const filterOpen = new WeakMap();  // which filters are open for editing, kept while the form redraws

/* Only the filters in use, each as a chip you can change or remove, plus a way to add another. */
function filterForm(f, opts, onChange, { compact = false } = {}) {
  const wrap = document.createElement("div");
  if (!filterOpen.has(f)) filterOpen.set(f, { ids: new Set(), adding: false });
  const ui = filterOpen.get(f);
  const sel = (arr, v) => [].concat(arr || []).map(String).includes(String(v));
  const text = (k, label, ph = "", list = "") => `<input type="text" data-k="${k}" aria-label="${label}" ${list ? `list="${list}"` : ""} value="${esc([].concat(f[k] || []).join(", "))}" placeholder="${ph}">`;
  const control = {
    genres: () => {
      const all = opts.genres || [], gm = `gm${++formSeq}`;
      return `<div class="flt-wide">${all.length ? "" : `<span class="small muted">${opts.loading ? '<span class="spinner small-spin"></span> Loading from your library…' : "No genres found"}</span>`}
        <div class="chips" data-k="genres">${[].concat(f.genres || []).filter((g) => !all.some((x) => x.name === g)).map((g) => `<button type="button" class="chip on" data-v="${esc(g)}">${esc(g)}</button>`).join("")}${all.slice(0, 40).map((g) => `<button type="button" class="chip ${sel(f.genres, g.name) ? "on" : ""}" data-v="${esc(g.name)}">${esc(g.name)}<span class="n">${g.count}</span></button>`).join("")}</div>
        <div class="row small"><label class="check"><input type="radio" name="${gm}" value="any" ${f.genre_mode !== "all" ? "checked" : ""}> any of these</label>
          <label class="check"><input type="radio" name="${gm}" value="all" ${f.genre_mode === "all" ? "checked" : ""}> all of these</label></div></div>`;
    },
    decade: () => `<select data-k="decade" aria-label="Decade"><option value="">Pick one</option>${f.decade && !(opts.decades || []).some((d) => String(d.name) === String(f.decade)) ? `<option value="${f.decade}" selected>${f.decade}s</option>` : ""}${(opts.decades || []).map((d) => `<option value="${d.name}" ${String(f.decade) === String(d.name) ? "selected" : ""}>${d.name}s (${d.count})</option>`).join("")}</select>`,
    year: () => `<input type="number" data-k="year_min" aria-label="From year" value="${esc(f.year_min || "")}" placeholder="From"><input type="number" data-k="year_max" aria-label="To year" value="${esc(f.year_max || "")}" placeholder="To">`,
    min_rating: () => `<input type="number" step="0.5" min="0" max="10" data-k="min_rating" aria-label="Lowest rating, 0 to 10" value="${esc(f.min_rating || "")}" placeholder="Lowest, 0 to 10">`,
    studio: () => text("studio", "Studio", "e.g. A24", "dl-studios"),
    network: () => text("network", "Network", "e.g. HBO, or several with commas", "dl-nets"),
    watch: () => `<select data-k="watch" aria-label="Watched"><option value="">Pick one</option><option value="unwatched" ${f.unwatched ? "selected" : ""}>Unwatched only</option><option value="watched" ${f.watched ? "selected" : ""}>Watched only</option></select>`,
    added_within_days: () => `<select data-k="added_within_days" aria-label="Added to Plex"><option value="">Any time</option>${[...new Set([7, 14, 30, 90, 180, 365, Number(f.added_within_days) || 7])].sort((a, b) => a - b).map((d) => `<option value="${d}" ${String(f.added_within_days) === String(d) ? "selected" : ""}>In the last ${d} days</option>`).join("")}</select>`,
    content_rating: () => `<div class="flt-wide"><div class="chips" data-k="content_rating">${[...new Set([...[].concat(f.content_rating || []), ...(opts.content_ratings || []).map((r) => r.name)])].map((r) => `<button type="button" class="chip ${sel(f.content_rating, r) ? "on" : ""}" data-v="${esc(r)}">${esc(r)}</button>`).join("")}</div></div>`,
    actor: () => text("actor", "Actor", "Name, or several with commas"),
    director: () => text("director", "Director", "Name, or several with commas"),
    collection: () => text("collection", "Already in collection", "e.g. Popular Movies", "dl-cols"),
    path_contains: () => text("path_contains", "File path contains", "e.g. /mnt/movies-family"),
    audio_language: () => text("audio_language", "Audio language", "e.g. English"),
    title_contains: () => text("title_contains", "Title contains"),
  };
  const toList = (v) => v.split(",").map((x) => x.trim()).filter(Boolean);

  function draw(focus) {
    const rows = FILTERS.filter((d) => filterSet(d, f) || ui.ids.has(d.id));
    const more = FILTERS.filter((d) => !rows.includes(d) && !(compact && d.extra) && d.id !== "title_contains"
      && !(d.id === "network" && !(opts.networks || []).length)
      && !(d.id === "content_rating" && !opts.loading && !(opts.content_ratings || []).length));
    const adding = ui.adding || !rows.length;
    wrap.innerHTML = `<div class="flt">${rows.map((d) => (ui.ids.has(d.id)
      ? `<div class="flt-row open" data-id="${d.id}"><span class="flt-name">${d.name}</span><div class="flt-edit">${control[d.id]()}<button type="button" class="flt-done" data-done>Done</button></div></div>`
      : `<div class="flt-row" data-id="${d.id}"><span class="flt-name">${d.name}</span><span class="flt-chip"><button type="button" data-edit aria-label="Change ${d.name}: ${esc(d.text(f))}">${esc(d.text(f))}</button><button type="button" data-clear aria-label="Remove ${d.name}">${ICON.x(13)}</button></span></div>`)).join("")}</div>
      ${adding ? `<div class="flt-add">${rows.length ? "" : `<p class="small muted">${compact ? "Keep only titles with a certain:" : "Pick what to filter by:"}</p>`}<div class="chips">${more.map((d) => `<button type="button" class="chip" data-new="${d.id}">${d.name}</button>`).join("")}</div></div>`
        : more.length ? '<button type="button" class="add-link" data-more>+ Add a filter</button>' : ""}
      <datalist id="dl-cols">${(S.collections || []).map((c) => `<option value="${esc(c.rule.name)}">`).join("")}</datalist>
      <datalist id="dl-nets">${(opts.networks || []).map((x) => `<option value="${esc(x.name)}">`).join("")}</datalist>
      <datalist id="dl-studios">${(opts.studios || []).map((x) => `<option value="${esc(x.name)}">`).join("")}</datalist>`;
    if (focus) $(focus, wrap)?.focus();
    $$(".chips[data-k]", wrap).forEach((box) => (box.onclick = (e) => {
      const c = e.target.closest(".chip"); if (!c) return;
      c.classList.toggle("on");
      f[box.dataset.k] = $$(".chip.on", box).map((x) => x.dataset.v);
      if (!f[box.dataset.k].length) delete f[box.dataset.k];
      onChange();
    }));
    $$("input[type=radio]", wrap).forEach((r) => (r.onchange = () => { f.genre_mode = r.value; onChange(); }));
    $$("input[data-k], select[data-k]", wrap).forEach((el) => {
      el.oninput = () => {
        const k = el.dataset.k, v = el.value.trim();
        if (k === "watch") { delete f.unwatched; delete f.watched; if (v) f[v] = true; }
        else if (!v) delete f[k];
        else if (["studio", "network", "actor", "director", "audio_language", "collection", "path_contains"].includes(k)) f[k] = toList(v);
        else if (["decade", "year_min", "year_max", "added_within_days"].includes(k)) f[k] = parseInt(v, 10);
        else if (k === "min_rating") f[k] = parseFloat(v);
        else f[k] = v;
        onChange();
      };
      el.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); $("[data-done]", el.closest(".flt-row")).click(); } };
    });
    const idOf = (b) => b.closest(".flt-row").dataset.id;
    const edit = (id) => { ui.ids.clear(); ui.ids.add(id); ui.adding = false; draw(`[data-id="${id}"] :is(input, select, .chip)`); };
    $$("[data-edit]", wrap).forEach((b) => (b.onclick = () => edit(idOf(b))));
    $$("[data-new]", wrap).forEach((b) => (b.onclick = () => edit(b.dataset.new)));
    $$("[data-done]", wrap).forEach((b) => (b.onclick = () => { const id = idOf(b); ui.ids.delete(id); draw(`[data-id="${id}"] [data-edit], [data-more], [data-new]`); }));
    $$("[data-clear]", wrap).forEach((b) => (b.onclick = () => {
      const d = FILTERS.find((x) => x.id === idOf(b));
      d.keys.forEach((k) => delete f[k]);
      if (d.id === "genres") delete f.genre_mode;
      draw("[data-more], [data-new]"); onChange();
    }));
    const add = $("[data-more]", wrap);
    if (add) add.onclick = () => { ui.adding = true; draw("[data-new]"); };
  }
  draw();
  return wrap;
}

// ---------------------------------------------------------------------------
// preview rendering
// ---------------------------------------------------------------------------
function renderPreview(el, p, rule = null) {
  const added = new Set(p.exists ? p.added_keys : []);
  const changes = [p.to_add ? `${p.to_add} new` : "", p.to_remove ? `${p.to_remove} removed` : ""].filter(Boolean).join(", ");
  const diff = !p.exists ? "New collection" : p.theirs ? `Already in Plex${changes ? `: ${changes}` : ""}` : changes ? `${changes} since the last build` : "No changes since the last build";
  const few = el.id === "pv" ? 15 : 40, all = el.dataset.all || p.items.length <= few + 5;
  el.innerHTML = `
    <div class="pv-summary"><b class="pv-total">${p.total.toLocaleString()} title${p.total === 1 ? "" : "s"}</b><span class="muted">${diff}</span></div>
    <div class="small muted pv-sources" ${p.sources.length < 2 && !p.sources.some((s) => s.error || s.missing) ? "hidden" : ""}>${p.sources.map((s) => `${esc(s.label)}: ${s.error ? `<span class="danger">${esc(s.error)}</span>` : `${s.found} in your library${s.missing ? `, ${s.missing} not owned` : ""}`}`).join(" · ")}</div>
    ${p.theirs ? `<div class="warnings">Plex already has a “${esc(p.name)}” with ${p.existing_count} title${p.existing_count === 1 ? "" : "s"}, and ${esc(APP())} didn't make it. You'll be asked before it changes.</div>` : ""}
    ${p.warnings.length ? `<div class="warnings">${p.warnings.map(esc).join("<br>")}</div>` : ""}
    ${p.total ? `<div class="posters">${(all ? p.items : p.items.slice(0, few)).map((i) => `<div class="poster ${added.has(i.key) ? "new" : ""}" title="${esc(i.title)}${i.year ? ` (${i.year})` : ""}">
        <img class="img" loading="lazy" src="${img(i.thumb)}" alt="" onerror="this.style.visibility='hidden'"><div class="t">${esc(i.title)}</div><div class="y">${i.year || ""}</div></div>`).join("")}</div>${all ? "" : `<button type="button" class="quiet-btn" data-all>Show all ${p.items.length.toLocaleString()}</button>`}`
      : `<div class="pv-placeholder">Nothing matches yet. Try loosening the filters.</div>`}
    ${p.missing_count ? `<details style="margin-top:14px"><summary class="muted">${p.missing_count} titles on the list that you don't have</summary>
      ${rule && arrReady(libService(rule.library)) ? `<button class="send-missing" style="margin:10px 0 4px">Send ${p.missing_count} to ${ARR_NAME[libService(rule.library)]}</button>` : ""}
      <ul class="missing-list">${p.missing.map((m) => `<li>${esc(m.title)}${m.year ? ` (${m.year})` : ""}</li>`).join("")}</ul></details>` : ""}`;
  const showAll = el.querySelector("button[data-all]");
  if (showAll) showAll.onclick = () => { el.dataset.all = "1"; renderPreview(el, p, rule); };
  const send = el.querySelector(".send-missing");
  if (send) send.onclick = () => sendMissing(rule, p.missing_count);
}

async function peekRule(rule) {
  modal(`<h2>${esc(rule.name)}</h2><div id="peek"><span class="spinner"></span> Building preview…</div>`);
  try { const p = await api("POST", "/api/preview", rule); const el = $("#peek"); if (el) renderPreview(el, p); }
  catch (e) { const el = $("#peek"); if (el) el.innerHTML = `<p class="danger">${esc(e.message)}</p>`; }
}

// ---------------------------------------------------------------------------
// background batch builds
// ---------------------------------------------------------------------------
let jobTimer = null, jobSeen = false;
async function watchJob() {
  clearTimeout(jobTimer);
  let j;
  try { j = await api("GET", "/api/job"); }
  catch (_) { if (jobSeen) jobTimer = setTimeout(watchJob, 3000); return; }  // try again: it's still building
  let bar = $("#job-bar");
  if (!j.running) {
    bar?.remove();
    if (!jobSeen) return;
    jobSeen = false;
    toast(`Built ${j.ok} collection${j.ok === 1 ? "" : "s"}${j.held ? `, left ${j.held} alone (already in Plex)` : ""}${j.errors ? `, ${j.errors} had problems (see Settings › Activity & logs)` : ""}`, !!j.errors,
      j.changed ? { label: `${j.changed} changed`, run: () => showAllChanges() } : null);
    if (onHome()) viewHome();
    else if ($("#pack-job")) packsProgress(j);
    return;
  }
  jobSeen = true;
  activity = { ...activity, building: true, done: j.done, total: j.total, names: Object.values(j.active).map((a) => a.name) };
  drawServer();  // the same count as the bar below
  const html = `<div class="job-text"><span class="spinner small-spin"></span> Building ${Math.min(j.done + 1, j.total)} of ${j.total}${j.current ? `: <b>${esc(j.current)}</b>` : ""}</div>
    <div class="job-track" role="progressbar" aria-label="Building collections" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${j.pct}"><i style="width:${j.pct}%"></i></div>`;
  if ($("#pack-job")) {  // the starter packs page shows it in its own bar
    bar?.remove();
    packsProgress(j, html);
  } else {
    if (!bar) {
      bar = document.createElement("div");
      bar.id = "job-bar";
      document.body.appendChild(bar);
    }
    bar.innerHTML = html;
  }
  jobTimer = setTimeout(watchJob, 1000);
}

/* Starter packs page: a state next to each collection, and the total in the bottom bar. */
function packsProgress(j, html = "") {
  const box = $("#pack-job");
  box.innerHTML = html; box.hidden = !html;
  const waiting = new Set((j.waiting || []).map(String));
  $$(".pack-item[data-cid]").forEach((el) => {
    const id = el.dataset.cid, on = j.active[id], res = j.results[id];
    if (!on && !waiting.has(id) && !res) return;
    const st = $("[data-st]", el);
    el.classList.toggle("building", !!on);
    st.title = on ? on.step : res ? res.message : "";
    st.innerHTML = on ? `<span class="spinner small-spin"></span> ${on.pct}%`
      : waiting.has(id) ? '<span class="badge">waiting</span>'
      : res.status === "error" ? '<span class="badge bad">problem</span>'
      : res.status === "empty" ? '<span class="badge warn">empty</span>'
      : res.status === "held" ? '<span class="badge warn">left alone</span>'
      : '<span class="badge good">built</span>';
  });
  // All done, and nothing else ticked: on to the Collections page, as before
  if (!j.running && box.dataset.leave && !$$("[data-r]:checked").length) location.hash = "#/";
}

// build progress on the cards ------------------------------------------------
function buildOverlay(card, st) {
  let over = $(".spinner-over", card);
  if (!over) {
    over = document.createElement("div");
    over.className = "spinner-over";
    over.innerHTML = `<div class="build-ring" role="progressbar" aria-valuemin="0" aria-valuemax="100"><span class="spinner"></span><b></b></div><span class="build-step"></span>`;
    $(".wall-art", card).appendChild(over);
  }
  const ring = $(".build-ring", over);
  ring.setAttribute("aria-valuenow", st.pct);
  $("b", ring).textContent = `${st.pct}%`;
  $(".build-step", over).textContent = st.step || "";
  card.dataset.building = "1";
}

let progTimer = null;
async function pollProgress() {
  clearTimeout(progTimer);
  if (!document.querySelector(".wall-card")) return;  // left the Collections page
  let p = {};
  try { p = await api("GET", "/api/progress"); } catch { /* try again next tick */ }
  $$(".wall-card").forEach((el) => {
    const st = p[el.dataset.id];
    if (st) buildOverlay(el, st);
    else if (el.dataset.building && !el.dataset.local) { $(".spinner-over", el)?.remove(); delete el.dataset.building; }
  });
  const busy = Object.keys(p).length || document.querySelector(".wall-card[data-local]");
  progTimer = setTimeout(pollProgress, busy ? 800 : 5000);
}

// ---------------------------------------------------------------------------
// posters
// ---------------------------------------------------------------------------
let posterSeq = 0;
async function loadPosterPreview(imgEl, warnEl, rule) {
  const n = ++posterSeq;
  imgEl.classList.add("busy");
  try {
    const res = await fetch("/api/poster/preview", { method: "POST", headers: { "X-Shelfwise": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ ...rule, name: rule.name || "Untitled" }) });
    if (n !== posterSeq) return;
    if (!res.ok) { const j = await res.json().catch(() => ({})); throw new Error(j.detail || "Preview failed"); }
    const url = URL.createObjectURL(await res.blob());
    if (imgEl.dataset.url) URL.revokeObjectURL(imgEl.dataset.url);
    imgEl.dataset.url = url; imgEl.src = url;
    warnEl.textContent = res.headers.get("X-Poster-Warning") || "";
  } catch (e) { if (n === posterSeq) warnEl.textContent = e.message; }
  if (n === posterSeq) imgEl.classList.remove("busy");
}

/* Poster options + live preview. `p` is the poster dict to edit; getRule() gives the rule to preview. */
function posterEditor(box, ruleOrHolder, getRule, { allowUpload = true, allowText = true } = {}) {
  const p = ruleOrHolder.poster;
  const m = S.meta;
  const styles = Object.entries(m.poster_styles).filter(([k]) => allowUpload || !["upload", "tmdb", "mediux"].includes(k));
  box.innerHTML = `
    <div class="poster-ed">
      <div class="stack">
        <div class="style-pick">${styles.map(([k, v]) => `<button type="button" class="chip ${p.style === k ? "on" : ""}" data-style="${k}">${esc(v)}</button>`).join("")}</div>
        <div class="poster-opts stack">
          <div><span class="small muted">Color</span><div class="swatches">${Object.entries(m.poster_palette).map(([k, v]) =>
            `<button type="button" class="swatch ${(p.color || "auto") === k ? "on" : ""}" data-color="${k}" title="${k}" style="${v ? `background:${v}` : ""}">${v ? "" : "Auto"}</button>`).join("")}
            <label class="swatch custom ${p.color && p.color.startsWith("#") ? "on" : ""}" title="Pick any color"><input type="color" value="${p.color && p.color.startsWith("#") ? p.color : "#f2a93b"}">+</label></div></div>
          <div><span class="small muted">Lettering</span><div class="chips">${Object.entries(m.poster_fonts).map(([k, v]) =>
            `<button type="button" class="chip font-${k} ${(p.font || "bold") === k ? "on" : ""}" data-font="${k}">${esc(v)}</button>`).join("")}</div></div>
          <div class="grid2">
            ${allowText ? `<label class="field"><span>Text on poster</span><input type="text" data-p="text" value="${esc(p.text || "")}" placeholder="Same as the name"></label>` : ""}
            <label class="field"><span>Small line under it</span><input type="text" data-p="subtitle" value="${esc(p.subtitle || "")}" placeholder="Optional"></label>
          </div>
          <div class="upload-row stack ${p.style === "upload" ? "" : "hidden"}">
            <div class="row" style="gap:10px;align-items:center"><label class="btn">Choose image…<input type="file" accept="image/*" hidden data-upload></label>
              <span class="small muted" data-upname>${p.upload_id ? (p.source_url ? "From a link" : "Image uploaded") : "JPG or PNG, any size"}</span></div>
            <div class="row" style="gap:8px"><input type="url" data-link placeholder="…or paste a link: TPDb, MediUX or any image" value="${esc(p.source_url || "")}" style="flex:1;min-width:0"><button type="button" data-uselink>Use link</button></div>
          </div>
          <div class="mediux-row ${p.style === "mediux" ? "" : "hidden"}" data-mediux></div>
          <label class="check small ${["upload", "tmdb", "mediux"].includes(p.style) ? "" : "hidden"}" data-showtitle><input type="checkbox" ${p.show_title ? "checked" : ""}> Put the title on the image</label>
        </div>
        <p class="small muted none-note ${p.style === "none" ? "" : "hidden"}">Plex keeps whatever poster it has now.</p>
      </div>
      <div class="poster-frame ${p.style === "none" ? "hidden" : ""}"><img alt="Poster preview"><div class="small muted poster-warn"></div></div>
    </div>`;
  const img = $(".poster-frame img", box), warn = $(".poster-warn", box);
  const refresh = debounce(() => { if (p.style !== "none") loadPosterPreview(img, warn, getRule()); }, 450);
  const sync = () => {
    $$("[data-style]", box).forEach((b) => b.classList.toggle("on", b.dataset.style === p.style));
    $(".poster-opts", box).classList.toggle("hidden", p.style === "none");
    $(".poster-frame", box).classList.toggle("hidden", p.style === "none");
    $(".none-note", box).classList.toggle("hidden", p.style !== "none");
    $(".upload-row", box).classList.toggle("hidden", p.style !== "upload");
    $("[data-showtitle]", box).classList.toggle("hidden", !["upload", "tmdb", "mediux"].includes(p.style));
    $("[data-mediux]", box).classList.toggle("hidden", p.style !== "mediux");
    if (p.style === "mediux") mediuxPicker();
    refresh();
  };
  const tmdbCollection = () => {
    const r = getRule() || {};
    if (r.auto && r.auto.kind === "franchise") return String(r.auto.id);
    const src = (r.sources || []).find((x) => x.type === "tmdb" && x.list === "collection" && x.id);
    const mm = src && String(src.id).match(/(\d+)/);
    return mm ? mm[1] : null;
  };
  let mediuxFor = null;
  const mediuxPicker = async () => {
    const row = $("[data-mediux]", box), cid = tmdbCollection();
    if (!cid) { row.innerHTML = '<p class="small muted">MediUX sets are for franchise collections (a TMDB collection source, or one made by Automatic franchises).</p>'; mediuxFor = null; return; }
    if (mediuxFor === cid && row.dataset.loaded) return;
    mediuxFor = cid; row.dataset.loaded = "";
    row.innerHTML = '<p class="small muted"><span class="spinner small-spin"></span> Looking on MediUX…</p>';
    let res;
    try { res = await api("GET", `/api/mediux/sets?tmdb_collection=${cid}`); } catch (e) { row.innerHTML = `<p class="small danger">${esc(e.message)}</p>`; return; }
    row.dataset.loaded = "1";
    const sets = res.sets || [];
    if (!sets.length) { row.innerHTML = '<p class="small muted">MediUX has no sets for this franchise yet.</p>'; return; }
    row.innerHTML = `<p class="small muted" style="margin:0 0 6px">${sets.length} set${sets.length === 1 ? "" : "s"} on MediUX. Pick one:</p>
      <div class="mx-grid">${sets.map((x) => `<button type="button" class="mx-set ${p.mediux_set === x.id ? "on" : ""}" data-mx="${x.id}" title="${esc(x.title)} by ${esc(x.creator)}">
        <img alt="" loading="lazy" src="${esc(x.thumb)}" onerror="if(this.dataset.f!=='1'){this.dataset.f='1';this.src=${esc(JSON.stringify(x.image))}}">
        <span><b>${esc(x.creator)}</b><small>${(x.downloads || 0).toLocaleString()} downloads${x.language === "xx" ? " · textless" : ""}</small></span></button>`).join("")}</div>
      <p class="small muted" style="margin:6px 0 0">Artwork by MediUX's creators. ${p.credit ? `Using <a href="https://mediux.io/collection-set/${esc(p.mediux_set)}" target="_blank" rel="noopener">${esc(p.credit)}'s set</a>.` : ""}</p>`;
    $$("[data-mx]", row).forEach((b) => (b.onclick = async () => {
      $$("[data-mx]", row).forEach((x) => x.classList.toggle("on", x === b)); b.classList.add("busy");
      try {
        const r = await api("POST", "/api/mediux/apply", { set_id: Number(b.dataset.mx) });
        Object.assign(p, { upload_id: r.id, mediux_set: r.set_id, credit: r.creator, source_url: r.url });
        row.dataset.loaded = ""; mediuxPicker(); refresh();
      } catch (e) { toast(e.message, true); }
      b.classList.remove("busy");
    }));
  };
  box.addEventListener("click", (e) => {
    const s = e.target.closest("[data-style]"), c = e.target.closest("[data-color]"), f = e.target.closest("[data-font]");
    if (s) { p.style = s.dataset.style; sync(); }
    if (c) { p.color = c.dataset.color; $$(".swatch", box).forEach((x) => x.classList.toggle("on", x === c)); refresh(); }
    if (f) { p.font = f.dataset.font; $$("[data-font]", box).forEach((x) => x.classList.toggle("on", x === f)); refresh(); }
  });
  $("input[type=color]", box).addEventListener("input", (e) => {
    p.color = e.target.value; $$(".swatch", box).forEach((x) => x.classList.toggle("on", x.classList.contains("custom"))); refresh();
  });
  $$("[data-p]", box).forEach((i) => i.addEventListener("input", () => { p[i.dataset.p] = i.value; refresh(); }));
  $("[data-showtitle] input", box).onchange = (e) => { p.show_title = e.target.checked; refresh(); };
  const up = $("[data-upload]", box);
  if (up) up.onchange = async () => {
    const file = up.files[0]; if (!file) return;
    $("[data-upname]", box).textContent = "Uploading…";
    const data = await new Promise((r) => { const fr = new FileReader(); fr.onload = () => r(fr.result); fr.readAsDataURL(file); });
    try { const r = await api("POST", "/api/poster/upload", { data }); p.upload_id = r.id; delete p.source_url; $("[data-upname]", box).textContent = file.name; refresh(); }
    catch (e) { $("[data-upname]", box).textContent = e.message; }
  };
  const useLink = $("[data-uselink]", box);
  if (useLink) {
    const go = async () => {
      const url = $("[data-link]", box).value.trim();
      if (!url) return;
      useLink.disabled = true; $("[data-upname]", box).textContent = "Downloading…";
      try { const r = await api("POST", "/api/poster/from-url", { url }); p.upload_id = r.id; p.source_url = url; $("[data-upname]", box).textContent = "From a link"; refresh(); }
      catch (e) { $("[data-upname]", box).textContent = e.message; }
      useLink.disabled = false;
    };
    useLink.onclick = go;
    $("[data-link]", box).onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); go(); } };
  }
  if (p.style === "mediux") mediuxPicker();
  if (p.style !== "none") refresh();
  return refresh;
}

async function postersModal(ids = null) {
  const mine = S.collections.filter((c) => c.rule.library === S.lib && (!ids || ids.includes(c.id))).sort(byPlexOrder);
  const many = `${mine.length} collection${mine.length === 1 ? "" : "s"}`;
  const sample = clone((mine.find((c) => !c.rule.draft) || mine[0]).rule);
  const def = await defaultPoster();
  const holder = { poster: def.style !== "none" ? def : { style: "mosaic", color: "auto", font: "bold" } };
  const built = mine.filter((c) => !c.rule.draft).length;
  modal(`<h2>Posters for ${ids ? many : "every collection"}</h2>
    <p class="muted small">${ids ? `Gives ${mine.length === 1 ? "it" : "them all"} the same look.` : `Gives all ${mine.length} collections in ${esc(S.libs.find((l) => l.key === S.lib)?.title || "")} the same look.`} Each poster uses its own collection's name and contents. Preview shown for “${esc(sample.name)}”.</p>
    <div id="pm-ui"></div>
    <div class="row end" style="margin-top:16px"><button id="pm-cancel">Cancel</button><button class="primary" id="pm-go">Apply to ${many}</button></div>`, (el) => {
    posterEditor($("#pm-ui", el), holder, () => ({ ...sample, poster: holder.poster }), { allowUpload: false, allowText: false });
    $("#pm-cancel", el).onclick = closeModal;
    $("#pm-go", el).onclick = async (e) => {
      e.target.disabled = true; e.target.innerHTML = `<span class="spinner"></span> Making ${built} posters…`;
      try {
        const r = await api("POST", "/api/posters/apply", { library: S.lib, poster: holder.poster, ...(ids ? { ids } : {}) });
        closeModal();
        toast(`Updated ${r.updated} poster${r.updated === 1 ? "" : "s"}${r.failed.length ? `, ${r.failed.length} failed` : ""}. Drafts get theirs when built.`, !!r.failed.length);
        viewHome();
      } catch (err) { toast(err.message, true); e.target.disabled = false; e.target.textContent = "Apply"; }
    };
  });
}

// ---------------------------------------------------------------------------
// Library picker (which Plex libraries show in the app)
// ---------------------------------------------------------------------------
async function libraryPicker(box) {
  const libs = await api("GET", "/api/libraries?all=true");
  box.innerHTML = `<div class="lib-pick">${libs.map((l) => `
    <label class="lib-row ${l.hidden ? "" : "on"}">
      <input type="checkbox" value="${esc(l.key)}" ${l.hidden ? "" : "checked"}>
      <span class="lib-name"><b>${esc(l.title)}</b><small>${l.type === "show" ? "TV shows" : "Movies"}${l.collections ? ` · ${l.collections} collection${l.collections === 1 ? "" : "s"}` : ""}</small></span>
      <span class="switch" aria-hidden="true"></span>
    </label>`).join("")}</div>`;
  $$("input", box).forEach((cb) => (cb.onchange = async () => {
    const hidden = $$("input", box).filter((x) => !x.checked).map((x) => x.value);
    try {
      await api("POST", "/api/libraries/visibility", { hidden });
      cb.closest(".lib-row").classList.toggle("on", cb.checked);
      S.libs = []; await loadLibs();
    } catch (e) { cb.checked = true; toast(e.message, true); }
  }));
}

// ---------------------------------------------------------------------------
// TMDB search (Discover) form
// ---------------------------------------------------------------------------
function discoverForm(s, onChange, libType) {
  const wrap = document.createElement("div");
  wrap.className = "stack"; wrap.style.marginTop = "12px";
  const kinds = [["flatrate", "Subscription"], ["free", "Free"], ["ads", "Free with ads"], ["rent", "Rent"], ["buy", "Buy"]];
  const extra = Object.entries(s.params || {});
  const on = (arr, g) => (arr || []).map((x) => x.toLowerCase()).includes(g.toLowerCase());
  const chips = (key) => S.meta.tmdb_genres.map((g) => `<button type="button" class="chip ${on(s[key], g) ? "on" : ""}" data-chip="${key}" data-v="${esc(g)}">${esc(g)}</button>`).join("");
  const year = (v) => (v ? String(v).slice(0, 4) : "");
  wrap.innerHTML = `
    <div class="stream-box">
      <div class="row" style="gap:10px;align-items:center;flex-wrap:wrap"><b class="small">Streaming on</b><span class="small muted" data-stream-hint>${(s.providers || []).length ? "" : "any service (or none). Pick some to keep only what's streaming there."}</span><span class="spacer"></span>
        <label class="small muted" style="display:flex;gap:6px;align-items:center">in <select data-region style="width:auto"><option value="${esc(s.region || "")}">${esc(s.region || "…")}</option></select></label></div>
      <div class="chips" data-provs><span class="small muted"><span class="spinner small-spin"></span></span></div>
      <div class="row small" style="gap:12px;flex-wrap:wrap;${(s.providers || []).length ? "" : "display:none"}" data-kinds>${kinds.map(([k, l]) => `<label class="check"><input type="checkbox" data-kind="${k}" ${(s.monetization || ["flatrate"]).includes(k) ? "checked" : ""}> ${l}</label>`).join("")}</div>
      <p class="small muted" style="margin:0">Streaming data by <a href="https://www.justwatch.com" target="_blank" rel="noopener">JustWatch</a>, through TMDB.</p>
    </div>
    <div><span class="small muted">Genres</span><div class="chips">${chips("genres")}</div>
      <div class="row small" style="margin-top:6px"><label class="check"><input type="radio" name="dm${wrap.dataset.n = Math.round(Math.random() * 1e6)}" value="all" ${s.genres_mode !== "any" ? "checked" : ""}> all of these</label>
      <label class="check"><input type="radio" name="dm${wrap.dataset.n}" value="any" ${s.genres_mode === "any" ? "checked" : ""}> any of these</label></div></div>
    <details ${s.without_genres && s.without_genres.length ? "open" : ""}><summary class="small muted">Leave out genres</summary><div class="chips" style="margin-top:6px">${chips("without_genres")}</div></details>
    <div class="grid2">
      <label class="field"><span>Keywords (any of them)</span><input type="text" data-d="keywords" value="${esc((s.keywords || []).join(", "))}" placeholder="e.g. time travel, heist"></label>
      <label class="field"><span>Studio / company</span><input type="text" data-d="companies" value="${esc((s.companies || []).join(", "))}" placeholder="e.g. Pixar"></label>
      <label class="field"><span>Released from (year)</span><input type="number" data-d="date_from" value="${year(s.date_from)}" placeholder="1900"></label>
      <label class="field"><span>to (year)</span><input type="number" data-d="date_to" value="${year(s.date_to)}" placeholder="${new Date().getFullYear()}"></label>
      <label class="field"><span>Minimum TMDB rating</span><input type="number" step="0.5" min="0" max="10" data-d="min_rating" value="${s.min_rating || ""}" placeholder="e.g. 6.5"></label>
      <label class="field"><span>Minimum votes</span><input type="number" min="0" data-d="min_votes" value="${s.min_votes || ""}" placeholder="e.g. 200"></label>
      <label class="field"><span>Original language</span><input type="text" data-d="language" value="${esc(s.language || "")}" placeholder="e.g. en"></label>
      <label class="field"><span>Order</span><select data-d="sort">${[["popularity", "Most popular"], ["rating", "Highest rated"], ["votes", "Most votes"], ["newest", "Newest"], ["oldest", "Oldest"], ["revenue", "Highest box office"]].map(([k, v]) => `<option value="${k}" ${(s.sort || "popularity") === k ? "selected" : ""}>${v}</option>`).join("")}</select></label>
      <label class="field"><span>How many to check</span><input type="number" min="20" max="2000" data-d="limit" value="${s.limit || 250}"></label>
    </div>
    ${extra.length ? `<p class="small muted" style="margin:0">Also from your import: ${esc(extra.map(([k, v]) => `${k}=${Array.isArray(v) ? v.join(",") : v}`).join(" · "))}</p>` : ""}
    <p class="small muted" style="margin:0">Searches all of TMDB, then keeps what's in your library. Tip: a minimum vote count keeps obscure titles out of "highest rated".</p>`;
  const loadProviders = async () => {
    const box = $("[data-provs]", wrap);
    let res;
    try { res = await api("GET", `/api/tmdb/providers?media=${libType === "show" ? "show" : "movie"}&region=${encodeURIComponent(s.region || "")}`); }
    catch (e) { box.innerHTML = `<span class="small danger">${esc(e.message)}</span>`; return; }
    const chosen = new Set((s.providers || []).map(Number));
    const all = res.providers.slice(0, 40);
    for (const id of chosen) if (!all.some((p) => p.id === id)) { const p = res.providers.find((x) => x.id === id); if (p) all.push(p); }
    box.innerHTML = all.map((p) => `<button type="button" class="chip prov ${chosen.has(p.id) ? "on" : ""}" data-prov="${p.id}" data-name="${esc(p.name)}">${p.logo ? `<img alt="" src="${esc(p.logo)}" width="18" height="18">` : ""}${esc(p.name)}</button>`).join("")
      + (res.providers.length > 40 ? `<span class="small muted">+${res.providers.length - 40} more not shown</span>` : "");
    if (!s.region) { s.region = res.region; }
    const sel = $("[data-region]", wrap);
    if (sel.options.length <= 1) {
      api("GET", "/api/tmdb/regions").then((regs) => {
        sel.innerHTML = regs.map((r) => `<option value="${r.code}" ${r.code === (s.region || res.region) ? "selected" : ""}>${esc(r.name)}</option>`).join("");
      }).catch(() => {});
    }
  };
  wrap.addEventListener("click", (e) => {
    const b = e.target.closest("[data-prov]"); if (!b) return;
    b.classList.toggle("on");
    const on = $$("[data-prov].on", wrap);
    s.providers = on.map((x) => Number(x.dataset.prov)); s.provider_names = on.map((x) => x.dataset.name);
    if (!s.providers.length) { delete s.providers; delete s.provider_names; delete s.monetization; }
    else {
      if (!s.monetization) s.monetization = ["flatrate"];
      // a service has thousands of titles: look further than the usual 50 so the collection isn't tiny
      if (!s.limit || s.limit < 500) { s.limit = 500; const li = $('[data-d="limit"]', wrap); if (li) li.value = 500; }
    }
    $("[data-kinds]", wrap).style.display = s.providers ? "" : "none";
    $("[data-stream-hint]", wrap).textContent = s.providers ? "" : "any service (or none). Pick some to keep only what's streaming there.";
    onChange();
  });
  $("[data-region]", wrap).onchange = (e) => { s.region = e.target.value; delete s.providers; delete s.provider_names; loadProviders(); onChange(); };
  $$("[data-kind]", wrap).forEach((c) => (c.onchange = () => { s.monetization = $$("[data-kind]:checked", wrap).map((x) => x.dataset.kind); if (!s.monetization.length) { s.monetization = ["flatrate"]; c.checked = true; } onChange(); }));
  loadProviders();
  wrap.addEventListener("click", (e) => {
    const c = e.target.closest("[data-chip]"); if (!c) return;
    c.classList.toggle("on");
    s[c.dataset.chip] = $$(`[data-chip="${c.dataset.chip}"].on`, wrap).map((x) => x.dataset.v);
    onChange();
  });
  $$("input[type=radio]", wrap).forEach((r) => (r.onchange = () => { s.genres_mode = r.value; onChange(); }));
  $$("[data-d]", wrap).forEach((i) => i.addEventListener("change", () => {
    const k = i.dataset.d, v = i.value.trim();
    if (!v) delete s[k];
    else if (k === "keywords" || k === "companies") s[k] = v.split(",").map((x) => x.trim()).filter(Boolean);
    else if (k === "date_from") s[k] = `${v}-01-01`;
    else if (k === "date_to") s[k] = `${v}-12-31`;
    else if (["min_rating"].includes(k)) s[k] = parseFloat(v);
    else if (["min_votes", "limit"].includes(k)) s[k] = parseInt(v, 10);
    else s[k] = v;
    onChange();
  }));
  return wrap;
}

// ---------------------------------------------------------------------------
// Season editor
// ---------------------------------------------------------------------------
function seasonEditor(box, rule) {
  const s = (rule.season = rule.season || {});
  if (s.pin === undefined) s.pin = true;
  if (!s.outside) s.outside = "hide";
  const days = (n) => Array.from({ length: 31 }, (_, i) => i + 1);
  const dateSel = (which) => {
    const p = mmdd(s[which]) || (which === "start" ? [10, 1] : [10, 31]);
    return `<div class="row" style="gap:6px;flex-wrap:nowrap"><select data-m="${which}" aria-label="${which} month">${MONTHS.map((m, i) => `<option value="${i + 1}" ${p[0] === i + 1 ? "selected" : ""}>${m}</option>`).join("")}</select>
      <select data-d="${which}" aria-label="${which} day">${days().map((d) => `<option ${p[1] === d ? "selected" : ""}>${d}</option>`).join("")}</select></div>`;
  };
  const status = () => {
    if (!s.enabled || !s.start || !s.end) return "";
    return inSeason(s) ? `<span class="badge good">In season now</span> until ${fmtMD(s.end)}` : `<span class="badge">Off season</span> starts ${fmtMD(s.start)}`;
  };
  const draw = () => {
    box.innerHTML = `
      <label class="check"><input type="checkbox" data-on ${s.enabled ? "checked" : ""}> Only during part of the year (seasonal)</label>
      <div class="season-more stack ${s.enabled ? "" : "hidden"}" style="margin-top:12px">
        <div class="chips">${S.meta.season_presets.map((p) => `<button type="button" class="chip ${s.start === p.start && s.end === p.end ? "on" : ""}" data-preset="${p.id}">${esc(p.name)} <span class="n">${fmtMD(p.start)}–${fmtMD(p.end)}</span></button>`).join("")}</div>
        <div class="grid2"><label class="field"><span>From</span>${dateSel("start")}</label><label class="field"><span>To</span>${dateSel("end")}</label></div>
        <label class="check"><input type="checkbox" data-pin ${s.pin ? "checked" : ""}> Pin it to Home screens while it's in season</label>
        <label class="field"><span>Outside the season</span><select data-out>${Object.entries(S.meta.season_outside).map(([k, v]) => `<option value="${k}" ${s.outside === k ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></label>
        <div class="small muted" data-status>${status()}</div>
      </div>`;
    const setDates = () => {
      for (const w of ["start", "end"]) s[w] = `${String($(`[data-m="${w}"]`, box).value).padStart(2, "0")}-${String($(`[data-d="${w}"]`, box).value).padStart(2, "0")}`;
      $$("[data-preset]", box).forEach((c) => { const p = S.meta.season_presets.find((x) => x.id === c.dataset.preset); c.classList.toggle("on", p.start === s.start && p.end === s.end); });
      $("[data-status]", box).innerHTML = status();
    };
    $("[data-on]", box).onchange = (e) => { s.enabled = e.target.checked; if (s.enabled && !s.start) setDates(); $(".season-more", box).classList.toggle("hidden", !s.enabled); $("[data-status]", box).innerHTML = status(); };
    $$("[data-m], [data-d]", box).forEach((x) => (x.onchange = setDates));
    $$("[data-preset]", box).forEach((c) => (c.onclick = () => { const p = S.meta.season_presets.find((x) => x.id === c.dataset.preset); s.start = p.start; s.end = p.end; draw(); }));
    $("[data-pin]", box).onchange = (e) => (s.pin = e.target.checked);
    $("[data-out]", box).onchange = (e) => (s.outside = e.target.value);
  };
  draw();
}

// ---------------------------------------------------------------------------
// Radarr / Sonarr
// ---------------------------------------------------------------------------
const ARR_NAME = { radarr: "Radarr", sonarr: "Sonarr" };
const libService = (libKey) => (S.libs.find((l) => l.key === libKey)?.type === "show" ? "sonarr" : "radarr");
const arrReady = (svc) => !!S.status[svc === "sonarr" ? "has_sonarr" : "has_radarr"];

async function arrSettings() {
  const all = await api("GET", "/api/arr/settings");
  $$(".arr-block").forEach((box) => {
    const svc = box.dataset.svc, cur = all[svc], name = ARR_NAME[svc];
    const port = svc === "radarr" ? 7878 : 8989;
    box.innerHTML = `
      <div class="row" style="margin-bottom:8px"><h3 style="margin:0">${name}</h3>${cur.configured ? '<span class="badge good">ready</span>' : '<span class="badge">not set up</span>'}</div>
      <div class="grid2">
        <label class="field"><span>Address</span><input type="url" data-v="url" value="${esc(cur.url)}" placeholder="http://192.168.1.10:${port}"></label>
        <div class="field"><span class="small muted" style="display:block;margin-bottom:4px">API key (${name} › Settings › General)</span>
          <div class="key-row"><input type="password" data-v="api_key" value="${esc(cur.api_key)}" autocomplete="off"><button type="button" data-arrtest>Test</button></div></div>
      </div>
      <div class="test-result small" data-result></div>
      <div class="arr-opts stack hidden" data-opts></div>
      <div class="row end" style="margin-top:10px"><button class="primary" data-save>Save ${name}</button></div>
      ${cur.configured ? `<p class="small muted" style="margin:10px 0 0">Titles you delete from ${name} aren't sent again.${cur.remembered ? ` ${esc(APP())} remembers ${cur.remembered.toLocaleString()} title${cur.remembered === 1 ? "" : "s"}. <button type="button" class="linkish" data-forget>Forget them</button>` : ""}</p>` : ""}`;
    const forget = $("[data-forget]", box);
    if (forget) forget.onclick = async () => {
      if (!(await confirmBox(`Forget titles sent to ${name}?`, `Titles you've deleted from ${name} can then be sent again when a collection that sends missing titles builds. Useful if you've set up ${name} from scratch.`, "Forget them"))) return;
      try { await api("POST", "/api/arr/forget", { service: svc }); toast("Forgotten"); arrSettings(); } catch (e) { toast(e.message, true); }
    };
    const result = $("[data-result]", box), optsBox = $("[data-opts]", box);
    const drawOpts = (t) => {
      const sel = (v, list, key, label) => list.map((x) => `<option value="${esc(x[key])}" ${String(v) === String(x[key]) ? "selected" : ""}>${esc(x[label])}</option>`).join("");
      optsBox.innerHTML = `
        <div class="grid2">
          <label class="field"><span>Quality profile</span><select data-v="quality_profile_id"><option value="">Choose…</option>${sel(cur.quality_profile_id, t.quality_profiles, "id", "name")}</select></label>
          <label class="field"><span>Root folder</span><select data-v="root_folder"><option value="">Choose…</option>${sel(cur.root_folder, t.root_folders, "path", "path")}</select></label>
          ${svc === "radarr"
            ? `<label class="field"><span>Minimum availability</span><select data-v="minimum_availability">${Object.entries(all.radarr_availability).map(([k, v]) => `<option value="${k}" ${cur.minimum_availability === k ? "selected" : ""}>${v}</option>`).join("")}</select></label>`
            : `<label class="field"><span>Monitor</span><select data-v="monitor">${Object.entries(all.sonarr_monitor).map(([k, v]) => `<option value="${k}" ${cur.monitor === k ? "selected" : ""}>${v}</option>`).join("")}</select></label>
               ${t.language_profiles.length ? `<label class="field"><span>Language profile</span><select data-v="language_profile_id">${sel(cur.language_profile_id, t.language_profiles, "id", "name")}</select></label>` : ""}`}
          <label class="field"><span>Tag added titles with</span><input type="text" data-v="tag" value="${esc(cur.tag || "")}" placeholder="shelfwise"></label>
        </div>
        <div class="row">
          <label class="check"><input type="checkbox" data-v="search" ${cur.search ? "checked" : ""}> Start searching right away</label>
          ${svc === "sonarr" ? `<label class="check"><input type="checkbox" data-v="season_folder" ${cur.season_folder ? "checked" : ""}> Season folders</label>` : ""}
        </div>`;
      optsBox.classList.remove("hidden");
    };
    const runTest = async (quiet) => {
      result.className = "test-result small muted"; result.innerHTML = '<span class="spinner small-spin"></span> Connecting…';
      try {
        const t = await api("POST", "/api/arr/test", { service: svc, url: $('[data-v="url"]', box).value, api_key: $('[data-v="api_key"]', box).value });
        if (!t.ok) throw new Error(t.message);
        result.className = "test-result small ok"; result.textContent = "✓ " + t.message + (quiet ? "" : " Pick the defaults below, then save.");
        drawOpts(t);
      } catch (e) { result.className = "test-result small bad"; result.textContent = "✗ " + e.message; }
    };
    $("[data-arrtest]", box).onclick = () => runTest(false);
    $("[data-save]", box).onclick = async (e) => {
      const values = {};
      $$("[data-v]", box).forEach((i) => {
        const k = i.dataset.v;
        values[k] = i.type === "checkbox" ? i.checked : (k.endsWith("_id") ? (i.value ? Number(i.value) : null) : i.value);
      });
      e.target.disabled = true;
      try { await api("POST", "/api/arr/settings", { service: svc, values }); await refreshStatus(); toast(`${name} saved`); arrSettings(); }
      catch (err) { toast(err.message, true); e.target.disabled = false; }
    };
    if (cur.url && cur.api_key) runTest(true);
  });
}

function arrEditor(box, rule) {
  const svc = libService(rule.library), name = ARR_NAME[svc];
  rule.arr = rule.arr || { add_missing: false, max: 10 };
  if (!arrReady(svc)) {
    box.innerHTML = `<p class="small muted" style="margin:0">Connect ${name} in <a href="#/settings/arr">Settings</a> to send titles your library is missing.</p>`;
    return;
  }
  box.innerHTML = `
    <label class="check"><input type="checkbox" data-a="add_missing" ${rule.arr.add_missing ? "checked" : ""}> Send missing titles to ${name} each time this builds</label>
    <div class="arr-more ${rule.arr.add_missing ? "" : "hidden"}" style="margin-top:12px">
      <div class="grid3">
        <label class="field"><span>At most, per build</span><input type="number" min="1" max="200" data-a="max" value="${rule.arr.max || 10}"></label>
        <label class="field"><span>Quality profile</span><select data-a="quality_profile_id"><option value="">Default</option></select></label>
        <label class="field"><span>Root folder</span><select data-a="root_folder"><option value="">Default</option></select></label>
      </div>
    </div>
    <p class="small muted" style="margin:10px 0 0">Only titles from TMDB, Trakt or MDBList sources can be missing. Anything already in ${name}, or that you've deleted from it, is skipped. Rebuilds started by a Radarr or Sonarr import don't send any.</p>`;
  let loaded = false;
  const loadChoices = async () => {
    if (loaded) return; loaded = true;
    try {
      const t = await api("POST", "/api/arr/test", { service: svc });
      if (!t.ok) return;
      const fill = (sel, list, key, label, cur) => { sel.innerHTML += list.map((x) => `<option value="${esc(x[key])}" ${String(cur) === String(x[key]) ? "selected" : ""}>${esc(x[label])}</option>`).join(""); };
      fill($('[data-a="quality_profile_id"]', box), t.quality_profiles, "id", "name", rule.arr.quality_profile_id);
      fill($('[data-a="root_folder"]', box), t.root_folders, "path", "path", rule.arr.root_folder);
    } catch (_) { /* defaults still work */ }
  };
  if (rule.arr.add_missing) loadChoices();
  $$("[data-a]", box).forEach((i) => i.addEventListener("change", () => {
    const k = i.dataset.a;
    if (k === "add_missing") { rule.arr.add_missing = i.checked; $(".arr-more", box).classList.toggle("hidden", !i.checked); if (i.checked) loadChoices(); }
    else if (k === "max") rule.arr.max = parseInt(i.value, 10) || 10;
    else if (k === "quality_profile_id") { if (i.value) rule.arr.quality_profile_id = Number(i.value); else delete rule.arr.quality_profile_id; }
    else { if (i.value) rule.arr[k] = i.value; else delete rule.arr[k]; }
  }));
}

async function sendMissing(rule, count) {
  const svc = libService(rule.library), name = ARR_NAME[svc];
  const ok = await confirmBox(`Send ${count} title${count === 1 ? "" : "s"} to ${name}?`,
    `${name} adds anything it doesn't already have, using your default quality profile and folder${rule.arr && (rule.arr.quality_profile_id || rule.arr.root_folder) ? " (or this collection's choices)" : ""}. If searching is on in Settings, downloads may start right away.`, "Send",
    `<label class="check"><input type="checkbox" name="resend"> Also send ones I've deleted from ${name}</label>`);
  if (!ok) return;
  try { const r = await api("POST", "/api/arr/send", { rule, max: count, resend: !!ok.checks.resend }); toast(r.message[0].toUpperCase() + r.message.slice(1), !!r.failed.length); }
  catch (e) { toast(e.message, true); }
}

// ---------------------------------------------------------------------------
// MDBList source picker
// ---------------------------------------------------------------------------
/* Lists with checkboxes, for adding several at once. The first one ticked goes into this source, the others
   become sources of their own right after it. Ticks last while you search for more or switch tabs.
   key(list or source), row(list): what a row says, make(list): the source for it, done(): after adding */
const TICKED = new WeakMap();
function listPicker(s, rule, { key, row, make, done }) {
  if (!TICKED.has(s)) TICKED.set(s, new Map(key(s) ? [[key(s), null]] : []));  // null: the one it has now
  const ticked = TICKED.get(s), changing = !!key(s);
  const others = new Set(rule.sources.filter((x) => x !== s && x.type === s.type).map(key).filter(Boolean));
  const drawFoot = (foot) => {
    const n = ticked.size, names = [...ticked.values()].map((l) => (l ? l.name : s.name)).filter(Boolean);
    foot.innerHTML = `<button type="button" class="add-ticked" ${n ? "" : "disabled"}>${n ? `${changing ? "Use" : "Add"} ${plural(n, "list")}` : "Add"}</button>
      <small class="muted">${n ? esc(names.join(", ")) : "Tick one list, or several to add them together."}</small>`;
    $("button", foot).onclick = () => {
      const picks = [...ticked.values()];
      const made = picks.filter(Boolean).map(make);
      if (!picks.includes(null)) Object.assign(s, made.shift());
      TICKED.delete(s);
      rule.sources.splice(rule.sources.indexOf(s) + 1, 0, ...made);
      done();
    };
  };
  const draw = (box, foot, lists) => {
    box.innerHTML = lists.length ? `<div class="mdb-lists">${lists.map((l, i) => {
      const k = key(l), r = row(l), had = others.has(k);
      return `<label class="mdb-row ${r.off ? "off" : ""}"><input type="checkbox" data-i="${i}" ${had || ticked.has(k) ? "checked" : ""} ${had || !k ? "disabled" : ""}>
        <span><b>${esc(l.name)}</b><small>${esc([had && "Already added", ...r.about].filter(Boolean).join(" · "))}</small></span>${r.badge ? `<span class="badge">${r.badge}</span>` : ""}</label>`;
    }).join("")}</div>` : '<p class="small muted">No lists found.</p>';
    $$("input[data-i]", box).forEach((x) => (x.onchange = () => {
      const l = lists[x.dataset.i];
      if (!x.checked) ticked.delete(key(l));
      else ticked.set(key(l), changing && key(l) === key(s) ? null : l);
      drawFoot(foot);
    }));
    drawFoot(foot);
  };
  return { draw, drawFoot };
}
const chosenList = (name, about, open) => `<div class="mdb-chosen"><div><b>${esc(name)}</b><small>${esc(about)}</small></div>
      <button type="button" class="ghost small" data-change>${open ? "Cancel" : "Change"}</button></div>`;

function traktSource(body, s, rule, changed, rerender) {
  const m = S.meta;
  const signedIn = !!S.status.trakt_user || S.status.demo;
  const mode = s.personal || (s.list_slug !== undefined ? "mine" : s.url !== undefined ? "url" : "chart");
  const tab = (k, label) => `<button type="button" class="pill ${mode === k ? "on" : ""}" data-mode="${k}">${label}</button>`;
  const needKey = S.status.has_trakt || S.status.demo ? "" : '<p class="small danger">Add a Trakt Client ID in <a href="#/settings/lists">Settings</a> first.</p>';
  const needSignIn = '<p class="small muted">This one needs you to <a href="#/settings/lists">sign in to Trakt</a> in Settings.</p>';
  const f = s.filters || {};
  const howMany = `<label class="field" style="max-width:220px;margin-top:10px"><span>How many (optional)</span><input type="number" min="1" data-f="limit" value="${s.limit || ""}" placeholder="All"></label>`;
  let pane = "";
  if (mode === "chart") {
    pane = `<div class="grid2"><label class="field"><span>Chart</span><select data-f="chart">${Object.entries(m.trakt_charts).map(([k, v]) => `<option value="${k}" ${s.chart === k ? "selected" : ""}>${esc(v)}</option>`).join("")}${s.chart && !m.trakt_charts[s.chart] ? `<option value="${esc(s.chart)}" selected>${esc(s.chart.replace("/", " · "))}</option>` : ""}</select></label>
      <label class="field"><span>How many</span><input type="number" data-f="limit" value="${s.limit || 50}"></label></div>
      <details class="trakt-filters" ${Object.keys(f).length ? "open" : ""}><summary class="small muted">Narrow the chart (optional)</summary>
        <div class="grid2">${[["genres", "Genres", "horror, comedy"], ["languages", "Languages", "en"], ["countries", "Countries", "us, gb"], ["years", "Years", "2000-2024"]]
          .map(([k, l, ph]) => `<label class="field"><span>${l}</span><input type="text" data-tf="${k}" value="${esc([].concat(f[k] || []).join(", "))}" placeholder="${ph}"></label>`).join("")}</div></details>`;
  } else if (mode === "url") {
    pane = `<label class="field"><span>Trakt list or watchlist link</span><input type="url" data-f="url" value="${esc(s.url || "")}" placeholder="https://trakt.tv/users/name/lists/list-name"></label>${howMany}
      ${signedIn ? '<p class="small muted" style="margin:6px 0 0">Signed in, your own private lists work too.</p>' : ""}`;
  } else if (mode === "mine") {
    pane = !signedIn ? needSignIn : s.list_slug && !s._pick ? chosenList(s.name || s.list_slug, "From your Trakt lists") + howMany
      : `${s.list_slug ? chosenList(s.name || s.list_slug, "From your Trakt lists", true) : ""}<div data-lists><span class="spinner small-spin"></span></div><div class="tick-foot" data-foot></div>`;
  } else {
    pane = signedIn ? `${mode === "recommendations" ? `<label class="field" style="max-width:220px"><span>How many (100 at most)</span><input type="number" min="1" max="100" data-f="limit" value="${s.limit || 100}"></label>` : howMany}
      <p class="small muted" style="margin:6px 0 0">${mode === "recommendations" ? "Trakt's picks for you, based on what you've watched and rated." : mode === "watchlist" ? "Everything on your Trakt watchlist, in your order." : "Everything in your Trakt collection."}</p>` : needSignIn;
  }
  body.innerHTML = `<div class="row ${mode === "mine" && s.list_slug && !s._pick && signedIn ? "hidden" : ""}" style="gap:6px;margin-bottom:10px;flex-wrap:wrap">${tab("chart", "A chart")}${tab("url", "A list link")}${tab("recommendations", "For you")}${tab("watchlist", "My watchlist")}${tab("mine", "My lists")}</div>${pane}${needKey}`;
  $$("[data-mode]", body).forEach((b) => (b.onclick = () => {
    const k = b.dataset.mode;
    for (const x of ["url", "chart", "personal", "list_slug", "name", "filters", "limit", "_pick"]) delete s[x];
    TICKED.delete(s);
    if (k === "chart") { s.chart = "trending"; s.limit = 50; }
    else if (k === "url") s.url = "";
    else if (k === "mine") s.list_slug = "";
    else { s.personal = k; if (k === "recommendations") s.limit = 100; }
    rerender(); changed();
  }));
  $$("[data-tf]", body).forEach((inp) => (inp.oninput = debounce(() => {
    s.filters = s.filters || {};
    const v = inp.value.trim();
    if (v) s.filters[inp.dataset.tf] = inp.dataset.tf === "years" ? v.replace(/\s/g, "") : v.split(",").map((x) => x.trim()).filter(Boolean);
    else delete s.filters[inp.dataset.tf];
    if (!Object.keys(s.filters).length) delete s.filters;
    changed();
  }, 400)));
  const change = $("[data-change]", body);
  if (change) change.onclick = () => { s._pick = !s._pick; TICKED.delete(s); rerender(); };
  if ($("[data-lists]", body)) {
    api("GET", "/api/trakt/lists").then((lists) => {
      const box = $("[data-lists]", body);
      if (!box) return;
      if (!lists.length) { box.innerHTML = '<p class="small muted">You have no lists on Trakt yet.</p>'; return; }
      listPicker(s, rule, { key: (x) => x.slug || x.list_slug, make: (l) => ({ type: "trakt", list_slug: l.slug, name: l.name }),
        row: (l) => ({ about: [l.items != null && `${l.items} items`, l.privacy !== "public" && l.privacy] }),
        done: () => { delete s._pick; rerender(); changed(); } }).draw(box, $("[data-foot]", body), lists);
    }).catch((e) => { const box = $("[data-lists]", body); if (box) box.innerHTML = `<p class="small danger">${esc(e.message)}</p>`; });
  }
}

function imdbSource(body, s, rule, changed, rerender) {
  const m = S.meta;
  const lib = S.libs.find((l) => l.key === rule.library);
  const isShow = lib && lib.type === "show";
  s.mode = s.mode || (s.url ? "list" : s.chart ? "chart" : "award");
  const mode = s.mode === "search" ? "award" : s.mode;
  const q = (s.search = s.search || {});
  const ev = q["event.winning"] || q.event || "";
  const extra = Object.keys(q).filter((k) => !["event", "event.winning", "limit", "type"].includes(k));
  const tab = (k, label) => `<button type="button" class="pill ${mode === k ? "on" : ""}" data-mode="${k}">${label}</button>`;
  body.innerHTML = `<div class="row" style="gap:6px;margin-bottom:10px">${tab("award", "Awards")}${tab("chart", "A chart")}${tab("list", "A list link")}</div>
    ${mode === "award" ? `<div class="grid2"><label class="field"><span>Award</span><select data-ev>${Object.entries(m.imdb_awards).map(([k, v]) => `<option value="${esc(k)}" ${ev === k ? "selected" : ""}>${esc(v)}</option>`).join("")}${ev && !m.imdb_awards[ev] ? `<option value="${esc(ev)}" selected>${esc(ev)}</option>` : ""}</select></label>
        <label class="field"><span>How many</span><input type="number" data-limit value="${q.limit || 500}"></label></div>
        <label class="check"><input type="checkbox" data-win ${q["event.winning"] ? "checked" : ""}> Winners only (otherwise every nominee)</label>
        ${extra.length ? `<p class="small muted" style="margin:6px 0 0">Also filtered by: ${esc(extra.join(", "))} (from your import).</p>` : ""}`
    : mode === "chart" ? `<div class="grid2"><label class="field"><span>Chart</span><select data-f="chart">${Object.entries(m.imdb_charts).map(([k, v]) => `<option value="${k}" ${s.chart === k ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></label>
        <label class="field"><span>How many (optional)</span><input type="number" data-f="limit" value="${s.limit || ""}" placeholder="All"></label></div>`
    : `<div class="grid2"><label class="field"><span>IMDb list link</span><input type="url" data-f="url" value="${esc(s.url || "")}" placeholder="https://www.imdb.com/list/ls055592025/"></label>
        <label class="field"><span>How many (optional)</span><input type="number" data-f="limit" value="${s.limit || ""}" placeholder="All"></label></div>
        <p class="small muted" style="margin:6px 0 0">The list has to be public on IMDb.</p>`}`;
  $$("[data-mode]", body).forEach((b) => (b.onclick = () => {
    const k = b.dataset.mode;
    for (const x of ["url", "chart", "limit", "search"]) delete s[x];
    s.mode = k === "award" ? "search" : k;
    if (k === "award") s.search = { "event.winning": "oscar_picture,oscar_director", limit: 500 };
    if (k === "chart") s.chart = isShow ? "top_shows" : "top_movies";
    if (k === "list") s.url = "";
    rerender(); changed();
  }));
  if (mode === "award") {
    s.mode = "search";
    const setType = () => { q.type = q.type || (isShow ? "tv_series,tv_mini_series" : "movie,tv_movie"); };
    setType();
    $("[data-ev]", body).onchange = (e) => { const win = !!q["event.winning"]; delete q.event; delete q["event.winning"]; q[win ? "event.winning" : "event"] = e.target.value; changed(); };
    $("[data-win]", body).onchange = (e) => { const v = q["event.winning"] || q.event; delete q.event; delete q["event.winning"]; q[e.target.checked ? "event.winning" : "event"] = v; changed(); };
    $("[data-limit]", body).oninput = (e) => { q.limit = parseInt(e.target.value, 10) || 500; changed(); };
  }
}

function mdbSource(body, s, rule, onPick) {
  const hasKey = S.status.has_mdblist || S.status.demo;
  const lib = S.libs.find((l) => l.key === rule.library);
  s._mode = s._mode || (s.url ? "chosen" : hasKey ? "mine" : "link");
  const tab = (k, label) => `<button type="button" class="pill ${s._mode === k ? "on" : ""}" data-mode="${k}">${label}</button>`;
  body.innerHTML = `
    ${s.name && s.url ? chosenList(s.name, s.url.replace(/^https:\/\/mdblist\.com\/(lists\/)?/, ""), s._mode !== "chosen") : ""}
    <div class="${s.name && s.url && s._mode === "chosen" ? "hidden" : ""}">
      ${hasKey ? `<div class="row" style="gap:6px;margin-bottom:10px">${tab("mine", "My lists")}${tab("search", "Search")}${tab("link", "Paste a link")}</div>` : ""}
      <div data-pane></div>
    </div>`;
  $$("[data-mode]", body).forEach((b) => (b.onclick = () => { s._mode = b.dataset.mode; mdbSource(body, s, rule, onPick); }));
  const change = $("[data-change]", body);
  if (change) change.onclick = () => { s._mode = s._mode !== "chosen" ? "chosen" : hasKey ? "mine" : "link"; TICKED.delete(s); mdbSource(body, s, rule, onPick); };
  const pane = $("[data-pane]", body);
  const picker = () => listPicker(s, rule, {
    key: (x) => (x.url ? x.url.toLowerCase().replace(/^https?:\/\/(www\.)?|\/+$/g, "") : x.id || x.list_id ? `#${x.id || x.list_id}` : ""),
    make: (l) => ({ type: "mdblist", url: l.url || "", list_id: l.id, name: l.name, _mode: "chosen" }),
    row: (l) => ({ off: lib && l.mediatype !== "mixed" && l.mediatype !== lib.type, badge: l.mediatype === "show" ? "TV" : l.mediatype === "movie" ? "Movies" : "Mixed",
      about: [l.user && `by ${l.user}`, l.items != null && `${l.items} items`, l.dynamic && "updates itself"] }),
    done: () => { s._mode = "chosen"; onPick(); } });
  const load = async (q) => {
    pane.querySelector("[data-results]").innerHTML = '<span class="spinner"></span>';
    try {
      const lists = await api("GET", `/api/mdblist/lists${q ? `?q=${encodeURIComponent(q)}` : ""}`);
      const box = pane.querySelector("[data-results]"); if (!box) return;
      picker().draw(box, $("[data-foot]", pane), lists);
      if ($(".off", box)) box.insertAdjacentHTML("beforeend", `<p class="small muted" style="margin:6px 0 0">Dimmed lists are for ${lib.type === "movie" ? "TV" : "movies"}, so nothing from them would match this library.</p>`);
    } catch (e) { const box = pane.querySelector("[data-results]"); if (box) box.innerHTML = `<p class="small danger">${esc(e.message)}</p>`; }
  };
  if (s._mode === "mine" && hasKey) { pane.innerHTML = '<div data-results></div><div class="tick-foot" data-foot></div>'; load(""); }
  else if (s._mode === "search" && hasKey) {
    pane.innerHTML = `<input type="search" placeholder="Search MDBList, e.g. horror, Christmas, A24…" data-q><div data-results style="margin-top:10px"></div><div class="tick-foot" data-foot></div>`;
    picker().drawFoot($("[data-foot]", pane));
    const q = $("[data-q]", pane);
    q.oninput = debounce(() => { if (q.value.trim().length > 1) load(q.value.trim()); }, 400);
    q.focus();
  } else if (s._mode !== "chosen" || !s.url) {
    pane.innerHTML = `<label class="field"><span>MDBList list link</span><input type="url" data-link value="${esc(s.url || "")}" placeholder="https://mdblist.com/lists/user/list-name"></label>
      ${hasKey ? "" : '<p class="small muted" style="margin:6px 0 0">Add an MDBList key in <a href="#/settings/lists">Settings</a> to pick from your own lists or search.</p>'}`;
    $("[data-link]", pane).addEventListener("change", (e) => {
      s.url = e.target.value.trim(); delete s.list_id;
      const m = /mdblist\.com\/(?:franchises|lists\/official\/(?:movies|shows)|lists\/[^/]+)\/([^/?#]+)/.exec(s.url);
      s.name = m?.[1] === "external" ? "MDBList list" : m ? m[1].replace(/-/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()) : "";
      s._mode = "chosen"; TICKED.delete(s); onPick();
    });
  }
}

// ---------------------------------------------------------------------------
// editor
// ---------------------------------------------------------------------------
const tmdbLimit = (list) => ({ keyword: 500, discover: 250 }[list] || 50);  // same as TMDB_DEFAULT_LIMIT in external.py
const NEW_SOURCES = {
  plex: { label: "From my library", hint: "Filter by genre, year, studio…", make: () => ({ type: "plex", filters: {} }) },
  tmdb: { label: "TMDB list", hint: "Trending, popular, franchises", make: () => ({ type: "tmdb", list: "trending_week", limit: 50 }) },
  trakt: { label: "Trakt", hint: "Charts, lists, your recommendations", make: () => ({ type: "trakt", chart: "trending", limit: 50 }) },
  mdblist: { label: "MDBList", hint: "Your lists, search, or a link", make: () => ({ type: "mdblist", url: "" }) },
  imdb: { label: "IMDb", hint: "Awards, charts or any public list", make: () => ({ type: "imdb", mode: "award", search: { "event.winning": "oscar_picture,oscar_director", limit: 500 } }) },
  letterboxd: { label: "Letterboxd", hint: "Any public list", make: () => ({ type: "letterboxd", url: "" }) },
  items: { label: "Hand-pick titles", hint: "Choose exactly what goes in", make: () => ({ type: "items", keys: [], titles: {} }) },
};

async function defaultPoster() {
  if (!S.defPoster) {
    try { const st = await api("GET", "/api/settings"); S.defPoster = st.default_poster || { style: "none" }; S.defPosterSet = !!st.default_poster_set; }
    catch { S.defPoster = { style: "none" }; S.defPosterSet = false; }
  }
  return clone(S.defPoster);
}

async function viewEditor(id, params) {
  let row = null, rule;
  if (id === "new") {
    rule = { name: "", library: params.get("lib") || S.lib, sources: [NEW_SOURCES.plex.make()], filters: {}, sort: "title",
      limit: null, mode: "sync", schedule: "daily", enabled: true, summary: "", sort_title: "", visibility: {}, poster: await defaultPoster() };
  } else {
    row = await api("GET", `/api/collections/${id}`);
    rule = clone(row.rule);
    rule.filters = rule.filters || {}; rule.visibility = rule.visibility || {};
    rule.poster = rule.poster || { style: "none" };
  }
  const original = row ? clone(row.rule) : null;
  // Don't wait for the library's genre/studio lists: draw now, fill them in when they arrive.
  const blankOpts = { loading: true, genres: [], studios: [], networks: [], decades: [], content_ratings: [] };
  let opts = S.options[rule.library] || blankOpts;
  const m = S.meta;

  const opt = (id, name, body) => `<details class="opt" data-opt="${id}"><summary><span class="opt-name">${name}</span><span class="opt-val"></span>${ICON.next()}</summary><div class="opt-body stack">${body}</div></details>`;
  app.innerHTML = `
    <div class="ed-head">
      <a class="icon-link" href="#/" aria-label="Back to collections">${ICON.back()}</a>
      <h1 class="sr-only">${row ? "Edit collection" : "New collection"}</h1>
      <div class="ed-title"><label class="name-box"><span class="sr-only">Name</span><input type="text" id="f-name" value="${esc(rule.name)}" placeholder="Name it" size="1" autocomplete="off"></label><span class="pen">${ICON.pen()}</span>
        ${S.libs.length > 1 ? `<label class="in-lib">in <select id="f-lib" class="quiet" aria-label="Library">${S.libs.map((l) => `<option value="${l.key}" ${l.key === rule.library ? "selected" : ""}>${esc(l.title)}</option>`).join("")}</select></label>` : ""}</div>
      <div class="ed-acts">
        <button type="button" class="mobile-only" id="jump-pv">Preview <span id="pv-count"></span></button>
        <button id="save">Save</button>
        <button class="primary" id="save-build">Save and build</button>
      </div>
    </div>
    <div class="editor">
      <div id="form">
        <section><h2>What goes in it</h2><div id="sources"></div>
          <button type="button" class="add-link muted" id="add-open" aria-expanded="${!row}">+ Add a list from TMDB, Trakt, IMDb and more</button>
          <div class="add-source" id="add-source" ${row ? "hidden" : ""}>${Object.entries(NEW_SOURCES).map(([k, v]) => `<button type="button" data-add="${k}">${v.label}<small>${v.hint}</small></button>`).join("")}</div></section>
        <section><h2>Options</h2>
        ${opt("order", "Order and limit", `<div class="grid2">
            <label class="field"><span>Order</span><select id="f-sort">${rule.sort ? "" : '<option value="" selected>Plex\'s order</option>'}${Object.entries(m.sorts).map(([k, v]) => `<option value="${k}" ${rule.sort === k ? "selected" : ""}>${v}</option>`).join("")}</select></label>
            <label class="field"><span>Maximum titles</span><input type="number" min="0" id="f-limit" value="${rule.limit || ""}" placeholder="No limit"></label>
          </div>
          <p class="small muted ${rule.sort === "random" ? "" : "hidden"}" id="random-note" style="margin-bottom:0">Shuffled again every time it builds, including each scheduled build. With a maximum, a different set of titles is picked each time too. The preview shows one example shuffle.</p>`)}
        ${opt("match", "Also has to match", '<p class="small muted" style="margin:0">Applies to everything above. Handy for lists, like keeping only the comedies on a Trakt list.</p><div id="post-filters"></div>')}
        ${opt("poster", "Poster", '<div id="poster-ui"></div>')}
        ${opt("schedule", "Schedule", `<div class="grid2"><label class="field"><span>Rebuild</span><select id="f-sched">${Object.entries(m.schedules).map(([k, v]) => `<option value="${k}" ${rule.schedule === k ? "selected" : ""}>${v}</option>`).join("")}</select></label>
          <label class="field"><span>When the source changes</span><select id="f-mode">
            <option value="sync" ${rule.mode === "sync" ? "selected" : ""}>Keep it in sync (add and remove titles)</option>
            <option value="append" ${rule.mode === "append" ? "selected" : ""}>Only add new titles, never remove</option></select></label></div>
          <label class="check"><input type="checkbox" id="f-enabled" ${rule.enabled ? "checked" : ""}> Rebuild on its own (untick to pause)</label>
          <p class="small muted" style="margin-bottom:0">Daily and weekly builds run at the time set in <a href="#/settings/schedule">Settings › Schedule</a>.</p>`)}
        ${opt("plex", "Where it shows in Plex", `<div><span class="small muted">Show on</span><div class="row" style="margin-top:4px">
            ${[["library", "Library recommended"], ["home", "My Home"], ["shared", "Friends' Home"]].map(([k, l]) => `
              <label class="check"><input type="checkbox" data-vis="${k}" ${rule.visibility[k] ? "checked" : ""}> ${l}</label>`).join("")}</div>
            <p class="small muted" style="margin:4px 0 0">Leave all unticked to keep Plex's current setting. Put the rows in order on the <a href="#/home-screen">Home screen</a> page.</p></div>
          <label class="field"><span>In the library</span><select id="f-cmode">
            ${[["", "Leave Plex's setting"], ["default", "Library default"], ["hide", "Hide the collection (show its titles)"], ["hide_items", "Show the collection instead of its titles"], ["show_items", "Show the collection and its titles"]]
              .map(([k, v]) => `<option value="${k}" ${(rule.collection_mode || "") === k ? "selected" : ""}>${v}</option>`).join("")}</select></label>
          <label class="field"><span>Description</span><input type="text" id="f-summary" value="${esc(rule.summary)}" placeholder="Optional"></label>
          <label class="field"><span>Sort title (controls where it sits in the list)</span><input type="text" id="f-sorttitle" value="${esc(rule.sort_title)}" placeholder="Optional. Easier: use Arrange"></label>`)}
        ${opt("season", "Season", '<div id="season-ui"></div>')}
        ${opt("arr", "Send missing titles", '<div id="arr-ui"></div>')}
        </section>
      </div>
      <section class="preview-pane">
        <div class="pv-tools"><h2>Preview</h2><span class="spacer"></span><label class="check small muted"><input type="checkbox" id="auto" checked> Auto</label><button type="button" class="quiet-btn" id="pv-btn">Refresh</button></div>
        <div id="pv"><div class="pv-placeholder">Your preview shows up here, so you can check it before anything is built.</div></div>
      </section>
    </div>`;

  // What each option is set to, shown on its closed row.
  const optText = {
    order: () => `${m.sorts[rule.sort] || "Plex's order"}, ${rule.limit ? `up to ${rule.limit}` : "no limit"}`,
    match: () => FILTERS.filter((d) => filterSet(d, rule.filters)).map((d) => d.text(rule.filters)).join(", ") || "Nothing extra",
    poster: () => m.poster_styles[rule.poster.style] || rule.poster.style,
    schedule: () => (rule.enabled ? (m.schedules[rule.schedule] || rule.schedule) + (rule.mode === "append" ? ", only adds" : "") : "Paused"),
    plex: () => [["library", "Library"], ["home", "My Home"], ["shared", "Friends' Home"]].filter(([k]) => rule.visibility[k]).map(([, l]) => l).join(", ") || "Plex's setting",
    season: () => (rule.season?.enabled && rule.season.start ? `${fmtMD(rule.season.start)} to ${fmtMD(rule.season.end)}` : "All year"),
    arr: () => (!arrReady(libService(rule.library)) ? "Not connected" : rule.arr?.add_missing ? `Up to ${rule.arr.max || 10} per build` : "Off"),
  };
  const syncOpts = () => {
    $$(".opt", app).forEach((el) => ($(".opt-val", el).textContent = optText[el.dataset.opt]()));
    const send = $('[data-opt="arr"] .opt-name'); if (send) send.textContent = `Send missing titles to ${ARR_NAME[libService(rule.library)]}`;
  };
  ["input", "change", "click"].forEach((ev) => $("#form").addEventListener(ev, () => setTimeout(syncOpts)));
  const nameBox = $(".name-box");
  const sizeName = () => (nameBox.dataset.v = $("#f-name").value || $("#f-name").placeholder);
  sizeName();
  $("#add-open").onclick = (e) => { const box = $("#add-source"); box.hidden = !box.hidden; e.currentTarget.setAttribute("aria-expanded", !box.hidden); };

  let seq = 0;
  async function runPreview() {
    if (!rule.name) rule.name = "Untitled";
    const el = $("#pv"); if (!el) return;
    const n = ++seq;
    el.style.opacity = ".5";
    if (!el.querySelector(".posters")) el.innerHTML = '<div class="pv-placeholder"><span class="spinner"></span></div>';
    try {
      const p = await api("POST", "/api/preview", rule);
      if (n !== seq) return;
      renderPreview(el, p, rule);
      const pc = $("#pv-count"); if (pc) pc.textContent = `(${p.total})`;
    } catch (e) { if (n === seq) el.innerHTML = `<div class="warnings">${esc(e.message)}</div>`; }
    el.style.opacity = "1";
    if ($("#f-name").value.trim() === "") rule.name = "";
  }
  const autoPreview = debounce(() => { if ($("#auto")?.checked) runPreview(); }, 700);
  let posterChanged = () => {};
  const changed = () => { autoPreview(); if (["mosaic", "spotlight"].includes(rule.poster.style)) posterChanged(); };

  function renderSources() {
    const box = $("#sources");
    box.innerHTML = "";
    rule.sources.forEach((s, i) => {
      const el = document.createElement("div");
      el.className = "source";
      el.innerHTML = `<div class="source-head"><b>${esc(NEW_SOURCES[s.type]?.label || s.type)}</b>${rule.sources.length > 1 ? `<button type="button" class="icon-link" data-rm aria-label="Remove ${esc(NEW_SOURCES[s.type]?.label || s.type)}">${ICON.x()}</button>` : ""}</div><div class="body"></div>`;
      const body = $(".body", el);
      if (s.type === "plex") {
        s.filters = s.filters || {};
        const warn = document.createElement("div");
        warn.className = "warnings whole-lib";
        warn.innerHTML = "No filters yet, so this adds <b>your whole library</b> on top of the other sources. Pick a filter, or remove this source.";
        const syncWarn = () => warn.classList.toggle("hidden", !(rule.sources.length > 1 && !Object.keys(s.filters).length));
        syncWarn();
        body.appendChild(warn);
        body.appendChild(filterForm(s.filters, opts, () => { syncWarn(); changed(); }));
      } else if (s.type === "tmdb" && s.list === "discover") {
        body.innerHTML = `<label class="field"><span>Which list</span><select data-f="list">${Object.entries(m.tmdb_lists).map(([k, v]) => `<option value="${k}" ${s.list === k ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></label>`;
        body.appendChild(discoverForm(s, changed, (S.libs.find((l) => l.key === rule.library) || {}).type));
        if (!(S.status.has_tmdb || S.status.demo)) body.insertAdjacentHTML("beforeend", '<p class="small danger">Add a TMDB key in <a href="#/settings/lists">Settings</a> first.</p>');
      } else if (s.type === "tmdb") {
        const needsId = ["list", "collection", "keyword"].includes(s.list), hasLimit = !["list", "collection"].includes(s.list);
        body.innerHTML = `<div class="grid2"><label class="field"><span>Which list</span><select data-f="list">${Object.entries(m.tmdb_lists).map(([k, v]) => `<option value="${k}" ${s.list === k ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></label>
          ${needsId ? `<label class="field"><span>${s.list === "keyword" ? "Keyword or ID" : "Link or ID"}</span><input type="text" data-f="id" value="${esc(s.id || "")}" placeholder="${s.list === "keyword" ? "e.g. christmas" : `https://www.themoviedb.org/${s.list}/10`}"></label>` : ""}
          ${hasLimit ? `<label class="field"><span>How many to check</span><input type="number" min="1" max="2000" data-f="limit" value="${s.limit || tmdbLimit(s.list)}"></label>` : ""}</div>
          ${s.list === "keyword" ? '<p class="small muted" style="margin:6px 0 0">Checks the most popular titles with this keyword first. Up to 2,000.</p>' : ""}
          ${S.status.has_tmdb || S.status.demo ? "" : '<p class="small danger">Add a TMDB key in <a href="#/settings/lists">Settings</a> first.</p>'}`;
      } else if (s.type === "trakt") {
        traktSource(body, s, rule, changed, renderSources);
      } else if (s.type === "mdblist") {
        mdbSource(body, s, rule, () => { renderSources(); changed(); });
      } else if (s.type === "imdb") {
        imdbSource(body, s, rule, changed, renderSources);
      } else if (s.type === "letterboxd") {
        const lib = S.libs.find((l) => l.key === rule.library);
        body.innerHTML = `<div class="grid2"><label class="field"><span>Letterboxd list link</span><input type="url" data-f="url" value="${esc(s.url || "")}" placeholder="https://letterboxd.com/user/list/list-name/"></label>
          <label class="field"><span>How many (optional)</span><input type="number" data-f="limit" value="${s.limit || ""}" placeholder="All"></label></div>
          <p class="small muted" style="margin:6px 0 0">The first build looks up each film once, so a long list can take a minute. After that it's quick.</p>
          ${lib && lib.type === "show" ? '<p class="small danger">Letterboxd lists are films, so nothing will match a TV library.</p>' : ""}`;
      } else if (s.type === "items") {
        s.titles = s.titles || {};
        body.innerHTML = `<input type="text" placeholder="Search your library…" data-search>
          <div class="pick-results" data-results></div>
          <div class="small muted" style="margin-top:10px">Picked:</div><div class="chips" data-picked></div>`;
        const drawPicked = () => {
          $("[data-picked]", body).innerHTML = s.keys.map((k) => `<button type="button" class="chip on" data-k="${k}">${esc(s.titles[k] || k)} ✕</button>`).join("") || '<span class="small muted">Nothing yet</span>';
        };
        drawPicked();
        $("[data-picked]", body).onclick = (e) => { const b = e.target.closest("[data-k]"); if (!b) return;
          s.keys = s.keys.filter((k) => k !== b.dataset.k); drawPicked(); changed(); };
        $("[data-search]", body).oninput = debounce(async (e) => {
          const res = await api("GET", `/api/libraries/${rule.library}/search?q=${encodeURIComponent(e.target.value)}`);
          $("[data-results]", body).innerHTML = res.map((r) => `<button type="button" class="chip" data-k="${r.key}" data-t="${esc(r.title)}">+ ${esc(r.title)}${r.year ? ` (${r.year})` : ""}</button>`).join("");
        }, 250);
        $("[data-results]", body).onclick = (e) => { const b = e.target.closest("[data-k]"); if (!b) return;
          if (!s.keys.includes(b.dataset.k)) { s.keys.push(b.dataset.k); s.titles[b.dataset.k] = b.dataset.t; }
          b.remove(); drawPicked(); changed(); };
      }
      $$("[data-f]", body).forEach((inp) => inp.addEventListener("input", () => {
        const k = inp.dataset.f;
        // a new TMDB list starts with its own usual number, unless you picked one
        if (k === "list" && (!s.limit || s.limit === tmdbLimit(s.list))) s.limit = tmdbLimit(inp.value);
        s[k] = k === "limit" ? parseInt(inp.value, 10) || null : inp.value;
        if (k === "list") { renderSources(); }
        changed();
      }));
      const rm = $("[data-rm]", el);
      if (rm) rm.onclick = () => { rule.sources.splice(i, 1); renderSources(); changed(); };
      box.appendChild(el);
    });
  }
  function renderPostFilters() {
    const box = $("#post-filters"); box.innerHTML = "";
    box.appendChild(filterForm(rule.filters, opts, changed, { compact: true }));
  }
  renderSources();
  renderPostFilters();
  if (opts.loading) {
    const want = rule.library;
    libOptions(want).then((o) => {
      if (rule.library !== want || !$("#sources")) return;
      const active = document.activeElement;
      if (active && $("#sources").contains(active) && active.tagName === "INPUT") {
        // user is typing in a filter: refresh once they leave the field
        active.addEventListener("blur", () => { opts = o; renderSources(); renderPostFilters(); }, { once: true });
      } else { opts = o; renderSources(); renderPostFilters(); }
    }).catch(() => {});
  }

  $$("[data-add]").forEach((b) => (b.onclick = () => {
    const only = rule.sources.length === 1 ? rule.sources[0] : null;
    const untouched = only && only.type === "plex" && !Object.keys(only.filters || {}).length;
    // The starting "whole library" source would swallow any list added next, so replace it.
    if (untouched && b.dataset.add !== "plex") rule.sources = [];
    rule.sources.push(NEW_SOURCES[b.dataset.add].make());
    if (b.dataset.add !== "plex" && rule.sort === "title") { rule.sort = "source"; $("#f-sort").value = "source"; }
    if (row) { $("#add-source").hidden = true; $("#add-open").setAttribute("aria-expanded", "false"); }
    renderSources(); changed();
  }));
  $("#f-name").oninput = (e) => { rule.name = e.target.value; sizeName(); };
  $("#f-name").onchange = changed;
  if ($("#f-lib")) $("#f-lib").onchange = async (e) => {
    rule.library = e.target.value; opts = S.options[rule.library] || blankOpts;
    arrEditor($("#arr-ui"), rule);
    renderSources(); renderPostFilters();
    opts = await libOptions(rule.library);
    rule.sources.forEach((s) => { if (s.type === "items") { s.keys = []; s.titles = {}; } });
    renderSources(); renderPostFilters(); changed();
  };
  $("#f-sort").onchange = (e) => { rule.sort = e.target.value || null; $("#random-note").classList.toggle("hidden", rule.sort !== "random"); changed(); };
  $("#f-limit").oninput = (e) => { rule.limit = parseInt(e.target.value, 10) || null; changed(); };
  $("#f-mode").onchange = (e) => { rule.mode = e.target.value; changed(); };
  $("#f-summary").oninput = (e) => (rule.summary = e.target.value);
  $("#f-sorttitle").oninput = (e) => (rule.sort_title = e.target.value);
  $("#f-cmode").onchange = (e) => (rule.collection_mode = e.target.value || null);
  $("#f-sched").onchange = (e) => (rule.schedule = e.target.value);
  $("#f-enabled").onchange = (e) => (rule.enabled = e.target.checked);
  seasonEditor($("#season-ui"), rule);
  $$("[data-vis]").forEach((c) => (c.onchange = () => {
    rule.visibility = {};
    if ($$("[data-vis]").some((x) => x.checked)) $$("[data-vis]").forEach((x) => (rule.visibility[x.dataset.vis] = x.checked));
  }));
  $("#pv-btn").onclick = runPreview;
  posterChanged = posterEditor($("#poster-ui"), rule, () => rule);
  arrEditor($("#arr-ui"), rule);
  syncOpts();
  $("#jump-pv").onclick = () => $(".preview-pane").scrollIntoView({ behavior: "smooth" });

  async function save(build) {
    rule.name = $("#f-name").value.trim();
    if (!rule.name) { toast("Give the collection a name first.", true); $("#f-name").focus(); return; }
    let removeOld = false;
    if (original && original.name !== rule.name && !original.draft) {
      const ok = await confirmBox("Renamed", `The Plex collection is called “${esc(original.name)}”. ${esc(APP())} will build “${esc(rule.name)}”.`, "Continue",
        `<label class="check"><input type="checkbox" name="rm" checked> Remove the old “${esc(original.name)}” from Plex</label>`);
      if (!ok) return; removeOld = ok.checks.rm;
    }
    if (build) {
      let ask;
      try { ask = await askTakeOver({ rules: [rule] }); }
      catch { ask = {}; }  // Plex isn't answering: save it anyway. A build never takes one over without asking.
      if (!ask) return;
      if (ask.take_over) rule.take_over = true;
    }
    const btn = $(build ? "#save-build" : "#save");
    btn.disabled = true; const label = btn.textContent; btn.innerHTML = '<span class="spinner"></span>';
    try {
      if (build) rule.draft = false;
      const body = { rule, build, remove_old: removeOld };
      const send = body.build ? buildApi : api;
      const res = await (row ? send("PUT", `/api/collections/${row.id}`, body) : send("POST", "/api/collections", body));
      if (res.result) toast(res.result.message, ["error", "held"].includes(res.result.status), seeChange(res.result, res.id));
      else toast("Saved");
      if (res.note) toast(res.note, true);
      if (btn.isConnected) location.hash = "#/";  // still on this page
    } catch (e) { toast(e.message, true); btn.disabled = false; btn.textContent = label; }
  }
  $("#save").onclick = () => save(false);
  $("#save-build").onclick = () => save(true);
  if (row || rule.sources.some((s) => s.type === "plex")) runPreview();
}

// ---------------------------------------------------------------------------
// new collection: choose how to start
// ---------------------------------------------------------------------------
function viewNew() {
  const libName = S.libs.find((l) => l.key === S.lib)?.title || "";
  const icon = (d) => `<svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
  app.innerHTML = `
    <div class="page-head"><div><a href="#/" class="small">← Collections</a><h1>New collection</h1>
      <p class="muted" style="margin:0">How do you want to start${libName ? ` in ${esc(libName)}` : ""}?</p></div></div>
    <div class="start-grid">
      <a class="start-card featured" href="#/packs">
        <span class="start-icon">${icon('<rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="9" rx="1.5"/><rect x="3" y="15" width="7" height="6" rx="1.5"/><rect x="14" y="15" width="7" height="6" rx="1.5"/>')}</span>
        <b>Start from a pack</b>
        <span>Decades, genres, studios, seasonal and what's trending, built from what you actually have. Pick a few and you're done.</span>
        <em>Quickest</em>
      </a>
      <a class="start-card" href="#/edit/new">
        <span class="start-icon">${icon('<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 1 1 3 3L7 19l-4 1 1-4z"/>')}</span>
        <b>Build my own</b>
        <span>Pick exactly what goes in: filters on your library, TMDB, Trakt or MDBList lists, or hand-picked titles.</span>
      </a>
      ${S.libs.find((l) => l.key === S.lib)?.type === "movie" ? `<a class="start-card" href="#/franchises">
        <span class="start-icon">${icon('<rect x="2" y="7" width="6" height="13" rx="1.2"/><rect x="9" y="4" width="6" height="16" rx="1.2"/><rect x="16" y="9" width="6" height="11" rx="1.2"/>')}</span>
        <b>Automatic franchises</b>
        <span>One collection for every franchise you own a few movies from: Star Wars, Toy Story, John Wick… New ones appear by themselves.</span>
        <em>Hands-off</em>
      </a>` : ""}
      <a class="start-card" href="#/import">
        <span class="start-icon">${icon('<path d="M12 3v12"/><path d="M7 10l5 5 5-5"/><path d="M4 21h16"/>')}</span>
        <b>Import from Kometa</b>
        <span>Already use Kometa or Plex Meta Manager? Drop in your YAML files and bring your collections over.</span>
      </a>
    </div>`;
}

// ---------------------------------------------------------------------------
// automatic franchise collections
// ---------------------------------------------------------------------------
async function viewFranchises() {
  const movieLibs = S.libs.filter((l) => l.type === "movie");
  if (!movieLibs.length) { app.innerHTML = '<div class="card empty-state"><h2>No movie libraries</h2><p class="muted">Franchise collections are for movie libraries.</p></div>'; return; }
  const libKey = movieLibs.some((l) => l.key === S.lib) ? S.lib : movieLibs[0].key;
  let info;
  try { info = await api("GET", `/api/franchises/${libKey}`); } catch (e) { toast(e.message, true); return; }
  const st = info.settings;
  const sel = (id, opts, cur) => `<select id="${id}">${opts.map(([v, l]) => `<option value="${v}" ${String(cur) === String(v) ? "selected" : ""}>${l}</option>`).join("")}</select>`;
  app.innerHTML = `
    <div class="page-head"><div><a href="#/new" class="small">← New collection</a><h1>Automatic franchises</h1>
      <p class="muted" style="margin:0;max-width:720px">${esc(APP())} looks up which TMDB franchise each movie in ${esc(info.library.title)} belongs to, and makes a collection for every franchise you own enough of. ${st.enabled ? "It checks again every week, so new franchises show up by themselves." : ""}</p></div></div>
    ${movieLibs.length > 1 ? `<div class="wall-filters">${movieLibs.map((l) => `<button class="pill ${l.key === libKey ? "on" : ""}" data-lib="${l.key}">${esc(l.title)}</button>`).join("")}</div>` : ""}
    ${!info.has_tmdb ? '<div class="card"><p class="danger" style="margin:0">This needs a TMDB API key. Add one in <a href="#/settings/lists">Settings → List services</a> (it\'s free).</p></div>' : ""}
    <div class="card stack">
      <h3>Settings</h3>
      <div class="grid3">
        <label class="field"><span>Make a collection when you own at least</span>${sel("fr-min", [1, 2, 3, 4, 5].map((n) => [n, `${n} movie${n === 1 ? "" : "s"}`]), st.min_items)}</label>
        <label class="field"><span>Poster</span>${sel("fr-poster", [["tmdb", "Official TMDB artwork"], ["mediux", "MediUX: most downloaded set (else TMDB)"], ["mosaic", "Mosaic of its posters"], ["title", "Title card"], ["none", "Leave Plex's"]], st.poster)}</label>
        <label class="field"><span>Order inside each collection</span>${sel("fr-sort", [["release_asc", "Release date, oldest first"], ["release_desc", "Release date, newest first"], ["title", "Title"]], st.sort)}</label>
        <label class="field"><span>Drop from the start of names</span><input type="text" id="fr-pre" value="${esc(st.remove_prefix)}" placeholder="e.g. The"></label>
        <label class="field"><span>Drop from the end of names</span><input type="text" id="fr-suf" value="${esc(st.remove_suffix)}" placeholder="e.g. Collection"></label>
        <label class="field"><span>New collections</span>${sel("fr-build", [["1", "Build right away"], ["0", "Add as drafts to check first"]], st.build ? "1" : "0")}</label>
      </div>
      <label class="check"><input type="checkbox" id="fr-on" ${st.enabled ? "checked" : ""}> Keep checking every week and add new franchises automatically</label>
      <div class="row" style="gap:10px;flex-wrap:wrap;align-items:center">
        <button type="button" class="primary" id="fr-find" ${info.has_tmdb ? "" : "disabled"}>Find franchises</button>
        <span class="small muted">${info.made ? `${info.made} franchise collection${info.made === 1 ? "" : "s"} so far` : ""}${st.last_scan ? `${info.made ? " · " : ""}last checked ${ago(st.last_scan)}` : ""}</span>
      </div>
      <p class="small muted" style="margin:0">The first search looks up every movie once (about 5 minutes for 10,000 movies). After that only new movies are looked up, so it's quick.</p>
    </div>
    <div id="fr-out"></div>`;
  $$("[data-lib]", app).forEach((b) => (b.onclick = () => { setLib(b.dataset.lib); viewFranchises(); }));
  const values = () => ({ min_items: Number($("#fr-min").value), poster: $("#fr-poster").value, sort: $("#fr-sort").value,
    remove_prefix: $("#fr-pre").value, remove_suffix: $("#fr-suf").value, build: $("#fr-build").value === "1", enabled: $("#fr-on").checked });
  const save = () => api("POST", `/api/franchises/${libKey}/settings`, values());
  $$("#fr-min, #fr-poster, #fr-sort, #fr-build, #fr-on", app).forEach((el) => (el.onchange = save));
  $$("#fr-pre, #fr-suf", app).forEach((el) => (el.onchange = save));
  const out = $("#fr-out");
  const showList = (res) => {
    const rows = res.franchises || [];
    const fresh = rows.filter((r) => r.state === "new");
    out.innerHTML = `<div class="card stack"><div class="row" style="align-items:center;gap:12px;flex-wrap:wrap">
        <h3 style="margin:0">${rows.length} franchise${rows.length === 1 ? "" : "s"} found</h3><span class="spacer"></span>
        ${fresh.length ? `<button type="button" class="primary" id="fr-make">Make ${fresh.length} collection${fresh.length === 1 ? "" : "s"}</button>` : '<span class="muted small">Nothing new to make.</span>'}</div>
      <div class="fr-list">${rows.map((r) => `<div class="fr-row ${r.state}"><div><b>${esc(r.display)}</b><small>${r.owned} owned · ${esc(r.titles.join(", "))}${r.owned > r.titles.length ? "…" : ""}</small></div>
        ${r.state === "made" ? `<a class="badge" href="#/edit/${r.collection_id}">Made</a>` : r.state === "excluded" ? `<button type="button" class="ghost small" data-inc="${esc(r.id)}">Removed by you · bring back</button>` : '<span class="badge new">New</span>'}</div>`).join("")}</div></div>`;
    if ($("#fr-make")) $("#fr-make").onclick = async () => {
      await save();
      if (!values().build) return run(true);
      let ask;
      try { ask = await askTakeOver({ rules: fresh.map((r) => ({ library: libKey, name: r.display })) }, fresh.length); } catch (e) { return toast(e.message, true); }
      if (ask) run(true, ask.take_over);
    };
    $$("[data-inc]", out).forEach((b) => (b.onclick = async () => { await api("POST", `/api/franchises/${libKey}/include/${b.dataset.inc}`); run(false); }));
  };
  const run = async (doApply, takeOver = false) => {
    let j;
    try { j = await api("POST", `/api/franchises/${libKey}/scan`, { apply: doApply, take_over: takeOver }); } catch (e) { toast(e.message, true); return; }
    $("#fr-find").disabled = true;
    while (true) {
      out.innerHTML = `<div class="card"><p style="margin:0"><span class="spinner"></span> ${doApply ? "Making collections" : "Looking up your movies on TMDB"}${j.total ? `: ${j.done.toLocaleString()} of ${j.total.toLocaleString()}` : "…"}</p>
        ${j.total ? `<div class="progress"><i style="width:${Math.round((100 * j.done) / j.total)}%"></i></div>` : ""}</div>`;
      if (!j.running) break;
      await new Promise((r) => setTimeout(r, 1200));
      if (!location.hash.startsWith("#/franchises")) return;
      j = await api("GET", "/api/franchises/job");
    }
    $("#fr-find").disabled = false;
    if (j.error) { out.innerHTML = `<div class="card"><p class="danger" style="margin:0">${esc(j.error)}</p></div>`; return; }
    if (j.mode === "apply") {
      const r = j.result;
      toast(r.added ? `Made ${r.added} franchise collection${r.added === 1 ? "" : "s"}` : "Nothing new to make");
      if (r.held) toast(`${r.held} ${r.held === 1 ? "is" : "are"} already in Plex, so ${r.held === 1 ? "it was" : "they were"} left alone. You'll find ${r.held === 1 ? "it" : "them"} under Drafts.`);
      if (r.skipped && r.skipped.length) toast(`Skipped ${r.skipped.length} that share a name with a collection you already have`);
      run(false);
      return;
    }
    showList(j.result);
  };
  $("#fr-find").onclick = async () => { await save(); run(false); };
  const j = await api("GET", "/api/franchises/job");
  if (j.running && j.lib === libKey) run(j.mode === "apply");
}

/* Rows someone can put in order: drag the handle, use the arrows, or click a number and type a new one.
   o: list() and set(list) for the rows, id(row), name(row), draw() after a change, changed(id), moving(ids, id) while dragging */
const GRIP = '<svg width="14" height="20" viewBox="0 0 14 20" fill="currentColor"><circle cx="4" cy="4" r="1.6"/><circle cx="10" cy="4" r="1.6"/><circle cx="4" cy="10" r="1.6"/><circle cx="10" cy="10" r="1.6"/><circle cx="4" cy="16" r="1.6"/><circle cx="10" cy="16" r="1.6"/></svg>';
function reorderable(box, o) {
  const rowOf = (id) => $$(".ar-row", box).find((r) => r.dataset.id === id);
  box.addEventListener("click", (e) => {
    const b = e.target.closest("[data-mv]"); if (!b) return;
    const list = o.list(), { id } = b.closest(".ar-row").dataset, i = list.findIndex((c) => o.id(c) === id), j = i + Number(b.dataset.mv);
    if (j < 0 || j >= list.length) return;
    [list[i], list[j]] = [list[j], list[i]];
    o.draw(); o.changed(id);
    $(`[data-mv="${b.dataset.mv}"]`, rowOf(id))?.focus();
  });
  // Click a number to type a new one: Enter or clicking away moves the row, Esc leaves it.
  box.addEventListener("click", (e) => {
    const num = e.target.closest("button.ar-num"); if (!num) return;
    const list = o.list(), { id } = num.closest(".ar-row").dataset, from = list.findIndex((c) => o.id(c) === id);
    const input = document.createElement("input");
    Object.assign(input, { type: "text", inputMode: "numeric", enterKeyHint: "done", autocomplete: "off", maxLength: 4, className: "ar-num", value: from + 1 });
    input.setAttribute("aria-label", `New number for ${o.name(list[from])}, 1 to ${list.length}`);
    num.replaceWith(input);
    input.focus(); input.select();
    let over = false;
    const finish = (keep, refocus) => {
      if (over) return;
      over = true;
      const typed = input.value.trim();
      const to = keep && /^\d+$/.test(typed) ? Math.min(Math.max(Number(typed), 1), list.length) - 1 : from;
      if (to === from) input.replaceWith(num);
      else {
        list.splice(to, 0, list.splice(from, 1)[0]);
        o.draw(); o.changed(id);
        rowOf(id).classList.add("moved");
        rowOf(id).scrollIntoView({ block: "center" });
      }
      if (refocus) $(".ar-num", rowOf(id)).focus({ preventScroll: true });
    };
    input.onblur = () => finish(true, false);
    input.onkeydown = (ev) => {
      if (ev.key !== "Enter" && ev.key !== "Escape") return;
      ev.preventDefault();
      finish(ev.key === "Enter", true);
    };
  });
  // Pointer-based dragging works for mouse and touch alike.
  box.addEventListener("pointerdown", (e) => {
    const handle = e.target.closest(".ar-handle"); if (!handle) return;
    e.preventDefault();
    const { id } = handle.closest(".ar-row").dataset;
    $("input.ar-num", box)?.blur();  // finish typing first: that can redraw the list
    const row = rowOf(id), ids = () => $$(".ar-row", box).map((r) => r.dataset.id);
    row.classList.add("dragging");
    const before = ids().join("\n");
    let last = before;
    // Listen on window: moving the row in the page would drop pointer capture.
    const move = (ev) => {
      const rows = $$(".ar-row", box).filter((r) => r !== row);
      const after = rows.find((r) => { const rc = r.getBoundingClientRect(); return ev.clientY < rc.top + rc.height / 2; });
      if (after) box.insertBefore(row, after); else box.appendChild(row);
      if (ev.clientY < 150) window.scrollBy(0, -12);
      if (ev.clientY > window.innerHeight - 90) window.scrollBy(0, 12);
      if (ids().join("\n") === last) return;
      last = ids().join("\n");
      $$(".ar-num", box).forEach((n, i) => (n.textContent = i + 1));
      if (o.moving) o.moving(ids(), id);
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", up);
      row.classList.remove("dragging");
      const now = ids(), changed = now.join("\n") !== before;
      o.set(now.map((x) => o.list().find((c) => o.id(c) === x)));
      o.draw();
      if (changed) o.changed(id);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", up);
  });
}

// ---------------------------------------------------------------------------
// arrange (order of collections in Plex)
// ---------------------------------------------------------------------------
async function viewArrange() {
  S.collections = await api("GET", "/api/collections");
  let list = S.collections.filter((c) => c.rule.library === S.lib).sort(byPlexOrder);
  let dirty = false;
  app.innerHTML = `
    <div class="ed-head">
      <a class="icon-link" href="#/" aria-label="Back to collections">${ICON.back()}</a>
      ${libTitles("Arrange")}
      <span class="spacer"></span>
      <div class="ed-acts"><button type="button" class="quiet-btn" id="ar-az">Sort A–Z</button><button class="primary" id="ar-save" disabled>Save order</button></div>
    </div>
    <p class="muted" style="margin:0 0 14px"><span id="ar-state">Drag to reorder, or type a new number.</span> Other Plex collections stay below these, A–Z.</p>
    <ol class="arrange" id="arrange"></ol>`;
  $$(".lib-titles [data-lib]").forEach((b) => (b.onclick = () => { setLib(b.dataset.lib); viewArrange(); }));
  const box = $("#arrange");
  const markDirty = () => { dirty = true; $("#ar-save").disabled = false; $("#ar-state").textContent = "Not saved yet."; };
  function draw() {
    box.innerHTML = list.map((c, i) => `<li class="ar-row" data-id="${c.id}">
      <span class="ar-handle" title="Drag to move" aria-hidden="true">${GRIP}</span>
      <button type="button" class="ar-num" aria-label="${esc(c.rule.name)} is number ${i + 1}. Type a new number">${i + 1}</button>
      <span class="ar-art" style="background:linear-gradient(180deg,hsl(${nameHue(c.rule.name)} 70% 48%),hsl(${(nameHue(c.rule.name) + 20) % 360} 60% 14%))"><img alt="" loading="lazy" draggable="false" src="/api/collections/${c.id}/poster?v=${Math.round(c.last_run || 0)}" onerror="this.remove()"></span>
      <span class="ar-name">${esc(c.rule.name)}</span>
      <span class="ar-mv"><button type="button" class="icon-link" data-mv="-1" ${i === 0 ? "disabled" : ""} aria-label="Move ${esc(c.rule.name)} up">${svg('<path d="M12 19V5M6 11l6-6 6 6"/>', 16, 2.2)}</button>
      <button type="button" class="icon-link" data-mv="1" ${i === list.length - 1 ? "disabled" : ""} aria-label="Move ${esc(c.rule.name)} down">${svg('<path d="M12 5v14M6 13l6 6 6-6"/>', 16, 2.2)}</button></span>
      <span class="ar-count">${c.rule.draft ? "Draft" : itemCount(c) !== null ? `${itemCount(c)} titles` : ""}</span></li>`).join("");
  }
  draw();
  reorderable(box, { list: () => list, set: (l) => { list = l; }, id: (c) => String(c.id), name: (c) => c.rule.name, draw, changed: markDirty });
  $("#ar-az").onclick = () => { list.sort((a, b) => a.rule.name.localeCompare(b.rule.name, "en", { numeric: true })); draw(); markDirty(); };
  $("#ar-save").onclick = async (e) => {
    e.target.disabled = true; e.target.innerHTML = '<span class="spinner"></span> Saving…';
    try {
      const r = await api("POST", `/api/libraries/${S.lib}/order`, { ids: list.map((c) => c.id) });
      const parts = [`Order saved${r.applied ? `, updated ${r.applied} in Plex` : ""}`];
      if (r.waiting) parts.push(`${r.waiting} will follow when they're built`);
      toast(parts.join("; ") + (r.failed.length ? `. Couldn't update: ${r.failed.join(", ")}` : ""), !!r.failed.length);
      dirty = false;
      if (e.target.isConnected) location.hash = "#/";
    } catch (err) { toast(err.message, true); e.target.disabled = false; e.target.textContent = "Save order"; }
  };
}

// ---------------------------------------------------------------------------
// Home screen: which rows Plex shows there, for whom and in which order
// ---------------------------------------------------------------------------
const rowArt = {};  // posters for the preview, by library and row
async function viewHomeScreen() {
  app.innerHTML = `<div class="loading"><span class="spinner"></span></div>`;
  const data = await api("GET", "/api/home");
  if (location.hash.slice(1) !== "/home-screen") return;
  const WHO = { all: "Everyone", me: "Only you", friends: "Only friends" };
  const whoOf = (r) => (r.home && r.shared ? "all" : r.home ? "me" : "friends");
  const start = clone(data.libraries), libs = data.libraries;
  let side = "home", lit = null, tab = "rows";
  const sig = (l) => l.map((x) => x.rows.map((r) => [r.id, r.home, r.shared].join()).join("|")).join("||");
  const dirty = () => sig(libs) !== sig(start);
  const art = (r) => (r.cid ? `/api/collections/${r.cid}/poster` : img(r.thumb));
  const pic = (r) => (r.collection
    ? `<span class="ar-art" style="background:linear-gradient(180deg,hsl(${nameHue(r.title)} 70% 48%),hsl(${(nameHue(r.title) + 20) % 360} 60% 14%))">${art(r) ? `<img alt="" loading="lazy" draggable="false" src="${art(r)}" onerror="this.remove()">` : ""}</span>`
    : `<span class="ar-art hs-own">${svg('<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 15h18"/>', 17)}</span>`);

  app.innerHTML = `
    <div class="ed-head">
      <a class="icon-link" href="#/" aria-label="Back to collections">${ICON.back()}</a>
      <div class="lib-titles"><h1>Home screen</h1></div>
      <span class="spacer"></span>
      <div class="ed-acts"><button type="button" class="quiet-btn" id="hs-undo" hidden>Undo changes</button><button class="primary" id="hs-save" disabled>Save to Plex</button></div>
    </div>
    <p class="muted hs-lead">Choose what shows on your Plex Home screen, and drag the rows into the order you want.</p>
    ${data.plex_pass === false ? `<p class="hs-note">Plex only shows collections on the Home screen with a Plex Pass. Its own rows work without one.</p>` : ""}
    <div class="hs-tabs" role="tablist"><button type="button" role="tab" data-tab="rows">Rows</button><button type="button" role="tab" data-tab="tv">Preview</button></div>
    <div class="hs">
      <div class="hs-lists">${libs.map((l) => `<section data-l="${l.key}"><h2>${esc(l.title)}</h2><ol class="arrange"></ol>
        <p class="muted hs-none">Nothing from ${esc(l.title)} is on Home.</p>
        <button type="button" class="hs-add">${svg('<path d="M12 5v14M5 12h14"/>', 16, 2.6)} Add a row</button></section>`).join("")}</div>
      <div class="tv">
        <div class="tv-cap"><span>How it looks in Plex</span><select class="quiet" id="hs-side" aria-label="Whose Home screen to preview"><option value="home">Your Home</option><option value="shared">Friends' Home</option></select></div>
        <div class="tv-s" tabindex="0" role="group" aria-label="Preview"><div class="tv-in"></div></div>
        ${libs.length > 1 ? `<p class="small muted">Plex keeps each library's rows together, in the order the libraries are pinned in the Plex app. That order can only be changed there.</p>` : ""}
      </div>
    </div>`;

  const lib = (key) => libs.find((l) => l.key === key), sec = (l) => $(`[data-l="${l.key}"]`, app);
  function drawRows(l) {
    $("ol", sec(l)).innerHTML = l.rows.map((r, i) => `<li class="ar-row" data-id="${esc(r.id)}">
      <span class="ar-handle" title="Drag to move" aria-hidden="true">${GRIP}</span>
      <button type="button" class="ar-num" aria-label="${esc(r.title)} is number ${i + 1}. Type a new number">${i + 1}</button>
      ${pic(r)}
      <span class="hs-mid"><span class="hs-t"><b>${esc(r.title)}</b><small>${r.collection ? [r.count === null ? "Collection" : plural(Number(r.count), "title"), r.season && `in season ${esc(r.season)}`].filter(Boolean).join(" · ") : "Made by Plex"}</small></span>
      <span class="hs-who"><select class="quiet" aria-label="Who sees ${esc(r.title)}">${Object.entries(WHO).map(([k, v]) => `<option value="${k}" ${whoOf(r) === k ? "selected" : ""}>${v}</option>`).join("")}</select>${svg('<path d="m6 9 6 6 6-6"/>', 12, 2.4)}</span></span>
      <button type="button" class="icon-link hs-x" aria-label="Take ${esc(r.title)} off Home" title="Take off Home">${ICON.x(17)}</button></li>`).join("");
    $(".hs-none", sec(l)).hidden = !!l.rows.length;
  }

  // The preview: posters are asked for once per row, when it's first needed.
  function fill(key, id) {
    const at = `${key}|${id}`;
    if (!rowArt[at]) {
      rowArt[at] = { thumbs: null };
      api("GET", `/api/home/items?library=${encodeURIComponent(key)}&id=${encodeURIComponent(id)}`)
        .then((r) => (rowArt[at].thumbs = r.thumbs), () => (rowArt[at].thumbs = []))
        .then(() => $$(".tv-r", app).filter((el) => el.dataset.at === at).forEach((el) => ($("div", el).innerHTML = tiles(at))));
    }
    return tiles(at);
  }
  function tiles(at) {
    const { thumbs } = rowArt[at];
    if (thumbs?.length) return thumbs.map((t) => `<i><img alt="" loading="lazy" src="${img(t)}" onerror="this.remove()"></i>`).join("");
    return "<i></i>".repeat(10) + (thumbs ? "<em>Plex picks these</em>" : "");
  }
  function drawTv(follow = false) {
    const row = (key, id, title, cls = "") => `<section class="tv-r ${cls} ${lit === id ? "on" : ""}" data-at="${esc(`${key}|${id}`)}"><h4>${esc(title)}</h4><div>${fill(key, id)}</div></section>`;
    $(".tv-in", app).innerHTML = row("", "continue", "Continue Watching", "dim") + libs.map((l) => l.rows.filter((r) => r[side]).map((r) => row(l.key, r.id, r.title)).join("")).join("");
    const el = $(".tv-r.on", app), box = $(".tv-s", app);
    if (follow && el) box.scrollTo({ top: Math.max(0, el.offsetTop - box.clientHeight / 2 + el.offsetHeight / 2), behavior: "smooth" });
  }
  function changed(id = null) {
    lit = id;
    $("#hs-save").disabled = !dirty(); $("#hs-undo").hidden = !dirty();
    drawTv(true);
  }
  const drawAll = () => { libs.forEach(drawRows); changed(); };

  libs.forEach((l) => {
    const box = $("ol", sec(l));
    reorderable(box, { list: () => l.rows, set: (rows) => { l.rows = rows; }, id: (r) => r.id, name: (r) => r.title, draw: () => drawRows(l), changed,
      moving: (ids, id) => { l.rows = ids.map((x) => l.rows.find((r) => r.id === x)); changed(id); } });
    box.addEventListener("change", (e) => {
      if (!e.target.closest(".hs-who")) return;
      const r = l.rows.find((x) => x.id === e.target.closest(".ar-row").dataset.id), v = e.target.value;
      r.home = v !== "friends"; r.shared = v !== "me";
      changed(r.id);
    });
    box.addEventListener("click", (e) => {
      const b = e.target.closest(".hs-x"); if (!b) return;
      const i = l.rows.findIndex((x) => x.id === b.closest(".ar-row").dataset.id);
      l.rows.splice(i, 1);
      drawRows(l); changed();
      ($$(".hs-x", box)[Math.min(i, l.rows.length - 1)] || $(".hs-add", sec(l))).focus();
    });
    $(".hs-add", sec(l)).onclick = () => addRows(l);
  });

  async function addRows(l) {
    let got;
    const b = $(".hs-add", sec(l)); b.disabled = true;
    try { got = await api("GET", `/api/home/choices?library=${encodeURIComponent(l.key)}`); } catch (e) { return toast(e.message, true); } finally { b.disabled = false; }
    // What was taken off here, but not saved yet, can be put back; what was added here can't be added twice.
    const was = start.find((x) => x.key === l.key).rows, on = new Set(l.rows.map((r) => r.id));
    const all = (kind) => [...was.filter((r) => r.collection === (kind === "collections")), ...got[kind]].filter((r, i, a) => !on.has(r.id) && a.findIndex((x) => x.id === r.id) === i);
    const cols = all("collections").sort((x, y) => (y.cid ? 1 : 0) - (x.cid ? 1 : 0) || x.title.localeCompare(y.title, "en", { numeric: true })), own = all("plex");
    const picks = new Set();
    modal(`<h2>Add rows to ${esc(l.title)}</h2>
      ${cols.length > 10 ? `<input type="search" placeholder="Search your collections" aria-label="Search your collections">` : ""}
      <div class="hs-pick">${cols.map((r) => `<button type="button" data-add="${esc(r.id)}" aria-pressed="false"><span class="ar-art" style="background:linear-gradient(180deg,hsl(${nameHue(r.title)} 70% 48%),hsl(${(nameHue(r.title) + 20) % 360} 60% 14%))">${art(r) ? `<img alt="" loading="lazy" src="${art(r)}" onerror="this.remove()">` : ""}</span><b>${esc(r.title)}</b></button>`).join("")}</div>
      <p class="muted" data-none hidden>No collection with that name.</p>
      ${cols.length ? "" : `<p class="muted">${l.rows.some((r) => r.collection) ? "All your collections in this library are on Home." : "There are no collections in this library yet. Build one first, then add it here."}</p>`}
      ${own.length ? `<p class="muted small" style="margin:18px 0 8px">Rows Plex makes itself</p><div class="hs-chips">${own.map((r) => `<button type="button" data-add="${esc(r.id)}" aria-pressed="false">${esc(r.title)}</button>`).join("")}</div>` : ""}
      <div class="row end hs-go"><button data-x="no">Cancel</button><button class="primary" data-x="yes" disabled>Add</button></div>`, (el) => {
      $("#modal").classList.add("wide");
      const go = $('[data-x="yes"]', el);
      $$("[data-add]", el).forEach((x) => (x.onclick = () => {
        const { add } = x.dataset, now = !picks.has(add);
        if (now) picks.add(add); else picks.delete(add);
        x.setAttribute("aria-pressed", now);
        go.disabled = !picks.size; go.textContent = picks.size ? `Add ${plural(picks.size, "row")}` : "Add";
      }));
      const q = $("input[type=search]", el);
      if (q) q.oninput = () => {
        const t = q.value.trim().toLowerCase();
        let n = 0;
        $$(".hs-pick button", el).forEach((x) => { x.hidden = !$("b", x).textContent.toLowerCase().includes(t); n += !x.hidden; });
        $("[data-none]", el).hidden = !!n;
      };
      $('[data-x="no"]', el).onclick = closeModal;
      go.onclick = () => {
        const add = [...picks].map((id) => [...cols, ...own].find((r) => r.id === id));
        closeModal();
        add.forEach((r) => l.rows.push({ ...r, home: true, shared: true }));
        drawRows(l); changed(add[add.length - 1].id);
        const rows = $$(".ar-row", sec(l)).slice(-add.length);
        rows.forEach((r) => r.classList.add("moved"));
        rows[0].scrollIntoView({ block: "center" });
      };
    });
  }

  $("#hs-side").onchange = (e) => { side = e.target.value; lit = null; drawTv(); $(".tv-s", app).scrollTop = 0; };
  const showTab = () => { $(".hs", app).dataset.tab = tab; $$("[data-tab]", $(".hs-tabs")).forEach((b) => b.setAttribute("aria-selected", b.dataset.tab === tab)); };
  $$(".hs-tabs button", app).forEach((b) => (b.onclick = () => { tab = b.dataset.tab; showTab(); if (tab === "tv") drawTv(true); }));
  $("#hs-undo").onclick = () => { start.forEach((l, i) => (libs[i].rows = clone(l.rows))); drawAll(); };
  $("#hs-save").onclick = async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true; btn.innerHTML = '<span class="spinner"></span> Saving…'; $("#hs-undo").hidden = true;
    const body = libs.filter((l, i) => sig([l]) !== sig([start[i]])).map((l) => ({
      key: l.key, rows: l.rows.map(({ id, home, shared }) => ({ id, home, shared })),
      removed: start.find((x) => x.key === l.key).rows.map((r) => r.id).filter((id) => !l.rows.some((r) => r.id === id)) }));
    try {
      const r = await api("POST", "/api/home", { libraries: body });
      if (r.failed.length) toast(`Saved, except ${r.failed.map((f) => (f.startsWith("one ") || f.startsWith("the ") ? f : `“${f}”`)).join(", ")}. ${r.why || ""}`, true);
      else toast("Saved. Open Home in Plex again to see it.");
      if (btn.isConnected) viewHomeScreen();
    } catch (err) { toast(err.message, true); if (btn.isConnected) { btn.disabled = false; btn.textContent = "Save to Plex"; $("#hs-undo").hidden = false; } }
  };
  showTab(); drawAll();
}

// ---------------------------------------------------------------------------
// starter packs
// ---------------------------------------------------------------------------
async function viewPacks() {
  app.innerHTML = `<div class="loading"><span class="spinner"></span></div>`;
  const [packs, cols] = await Promise.all([api("GET", `/api/starter-packs/${S.lib}`), api("GET", "/api/collections")]);
  const have = new Map(cols.filter((c) => c.rule.library === S.lib).map((c) => [c.rule.name.toLowerCase(), c.id]));
  const def = await defaultPoster();
  const packDef = S.defPosterSet ? def : { style: "mosaic", color: "auto", font: "bold" };  // never set: packs keep Mosaic
  const libName = S.libs.find((l) => l.key === S.lib)?.title || "";
  app.innerHTML = `
    <div class="page-head"><div><a href="#/new" class="small">← New collection</a><h1>Starter packs</h1><p class="muted" style="margin:0">Built from what's actually in ${esc(libName)}. Untick anything you don't want, peek at any of them, then add.</p></div></div>
    ${libTabs()}
    ${packs.map((p, pi) => `<div class="card pack" data-pack="${pi}">
      <div class="pack-head"><h3>${esc(p.title)}</h3><span class="muted small">${esc(p.description)}</span><span class="spacer"></span>
        ${p.needs ? `<span class="badge warn">${esc(p.needs)}</span> <a class="small" href="#/settings/lists">Settings</a>` : `<label class="check small"><input type="checkbox" data-all> Select all</label>`}</div>
      <div class="pack-items">${p.rules.map((r, ri) => {
        const exists = have.has(r.name.toLowerCase());
        return `<div class="pack-item" data-name="${esc(r.name.toLowerCase())}" ${exists ? `data-cid="${have.get(r.name.toLowerCase())}"` : ""}><label class="check ${exists ? "exists" : ""}"><input type="checkbox" data-r="${ri}" ${exists || p.needs ? "disabled" : ""}> ${esc(r.name)}</label><span class="pack-state small" data-st>${exists ? '<span class="badge">added</span>' : ""}</span>
          ${p.needs ? "" : `<button class="ghost peek" data-peek="${ri}">peek</button>`}</div>`;
      }).join("")}</div></div>`).join("")}
    <div class="bottom-bar"><div id="pack-job" hidden></div><span id="sel-count" class="muted">Nothing selected</span><span class="spacer"></span>
      <label class="field" style="display:flex;align-items:center;gap:8px;margin:0"><span style="margin:0">Posters</span>
        <select id="pack-poster" style="width:auto">${[["none", "Leave as is"], ["mosaic", "Mosaic"], ["spotlight", "Spotlight"], ["title", "Title card"]].map(([v, l]) => `<option value="${v}" ${v === packDef.style ? "selected" : ""}>${l}</option>`).join("")}</select></label>
      <label class="check"><input type="checkbox" id="build-now" checked> Build them in Plex now</label>
      <button class="primary" id="add-packs" disabled>Add</button></div>`;
  wireLibTabs(viewPacks);
  const update = () => {
    const n = $$("[data-r]:checked").length;
    $("#sel-count").textContent = n ? `${n} collection${n === 1 ? "" : "s"} selected` : "Nothing selected";
    $("#add-packs").disabled = !n;
    $("#add-packs").textContent = n ? `Add ${n}` : "Add";
  };
  $$(".pack").forEach((el) => {
    const p = packs[el.dataset.pack];
    const all = $("[data-all]", el);
    if (all) all.onchange = () => { $$("[data-r]:not(:disabled)", el).forEach((c) => (c.checked = all.checked)); update(); };
    $$("[data-r]", el).forEach((c) => (c.onchange = update));
    $$("[data-peek]", el).forEach((b) => (b.onclick = () => peekRule(p.rules[b.dataset.peek])));
  });
  watchJob();  // a batch may already be building
  $("#add-packs").onclick = async (e) => {
    let chosen = [];
    $$(".pack").forEach((el) => $$("[data-r]:checked", el).forEach((c) => chosen.push(packs[el.dataset.pack].rules[c.dataset.r])));
    const build = $("#build-now").checked;
    const ps = $("#pack-poster").value;
    chosen.forEach((r) => (r.poster = ps === packDef.style ? clone(packDef) : { style: ps, color: "auto", font: "bold" }));
    if (build) {
      let ask;
      try { ask = await askTakeOver({ rules: chosen.map((r) => ({ library: r.library, name: r.name })) }, chosen.length); } catch (err) { return toast(err.message, true); }
      if (!ask) return;
      chosen = chosen.filter((r) => !ask.leave.has(r.name.toLowerCase())).map((r) => ({ ...r, take_over: ask.take_over }));
      if (!chosen.length) return;
    }
    e.target.disabled = true; e.target.innerHTML = '<span class="spinner"></span> Adding…';
    try {
      const r = await buildApi("POST", "/api/collections/bulk", { rules: chosen, build, background: true });
      if (!r.job) {
        toast(`Added ${r.created} collection${r.created === 1 ? "" : "s"}`);
        if (e.target.isConnected) location.hash = "#/";  // still on this page
        return;
      }
      jobSeen = true;
      if (e.target.isConnected) {
        const ids = new Map(r.collections.map((c) => [c.name.toLowerCase(), c.id]));
        $$(".pack-item").forEach((el) => {
          if (!ids.has(el.dataset.name)) return;
          el.dataset.cid = ids.get(el.dataset.name);
          const box = $("[data-r]", el);
          box.checked = false; box.disabled = true;
          $("label", el).classList.add("exists");
          $("[data-st]", el).innerHTML = '<span class="badge">waiting</span>';
        });
        $$("[data-all]").forEach((c) => (c.checked = false));
        $("#pack-job").dataset.leave = "1";
        update();
      }
      watchJob();
    } catch (err) { toast(err.message, true); if (e.target.isConnected) update(); }
  };
}

// ---------------------------------------------------------------------------
// Kometa import
// ---------------------------------------------------------------------------
async function viewImport() {
  app.innerHTML = `
    <div class="page-head"><div><a href="#/new" class="small">← New collection</a><h1>Import from Kometa</h1>
      <p class="muted" style="margin:0">Paste or drop your Kometa (or Plex Meta Manager) files: <code>config.yml</code> and any collection files. Nothing changes in Plex until you build.</p></div></div>
    <div class="card stack">
      <div class="drop" id="drop">Drop .yml files here, or <label style="color:var(--accent);cursor:pointer">choose files<input type="file" id="files" accept=".yml,.yaml,text/yaml" multiple hidden></label>
        <div id="file-list" class="small" style="margin-top:6px"></div></div>
      <textarea id="yaml" placeholder="…or paste YAML here, for example:

collections:
  80s Action:
    plex_search:
      all:
        genre: Action
        decade: 1980
  Marvel Cinematic Universe:
    tmdb_collection: 131292"></textarea>
      <div class="row end"><button class="primary" id="analyze">Check what can be imported</button></div>
    </div>
    <div id="imp-result"></div>`;
  let files = [];
  const showFiles = () => ($("#file-list").textContent = files.map((f) => f.name).join(", "));
  const addFiles = async (list) => { for (const f of list) files.push({ name: f.name, content: await f.text() }); showFiles(); };
  $("#files").onchange = (e) => addFiles(e.target.files);
  const drop = $("#drop");
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); addFiles(e.dataTransfer.files); };
  $("#analyze").onclick = async () => {
    try {
      const res = await api("POST", "/api/import/kometa", { files, text: $("#yaml").value });
      renderImport(res);
    } catch (e) { toast(e.message, true); }
  };
}

function renderImport(res) {
  const out = $("#imp-result");
  const libs = res.plex_libraries;
  const guessLib = () => {
    const named = res.libraries.map((n) => libs.find((l) => l.title.toLowerCase() === n.toLowerCase())).find(Boolean);
    return (named || libs.find((l) => l.key === S.lib) || libs[0])?.key;
  };
  const badge = { ready: '<span class="badge good">ready</span>', partial: '<span class="badge warn">partly</span>', unsupported: '<span class="badge bad">not yet</span>' };
  const sm = res.summary;
  out.innerHTML = `
    ${res.errors.length ? `<div class="warnings">${res.errors.map(esc).join("<br>")}</div>` : ""}
    <div class="card">
      <div class="row"><h2 style="margin:0">Collections</h2><span class="badge good">${sm.ready} ready</span><span class="badge warn">${sm.partial} partly supported</span><span class="badge bad">${sm.unsupported} not supported yet</span></div>
      ${res.collections.length ? `<label class="field" style="max-width:340px;margin-top:12px"><span>Put these collections in</span><select id="imp-lib">${libs.map((l) => `<option value="${l.key}" ${l.key === guessLib() ? "selected" : ""}>${esc(l.title)}</option>`).join("")}</select></label>` : `<p class="muted">No <code>collections:</code> found in what you gave me.</p>`}
      <div style="margin-top:8px">${res.collections.map((c, i) => `<div class="imp-item">
        <input type="checkbox" data-c="${i}" ${c.status === "unsupported" ? "disabled" : "checked"} style="margin-top:4px;width:17px;height:17px;accent-color:var(--accent)">
        <div><b>${esc(c.name)}</b> ${badge[c.status]} <span class="small muted">${esc(c.file)}</span>
          ${c.rule.sources.length ? `<div class="small muted">${c.rule.sources.map((s) => esc(sourceLabel(s))).join(" · ")}</div>` : ""}
          ${c.notes.length ? `<ul>${c.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>` : ""}</div>
        ${c.status === "unsupported" ? "" : `<button class="ghost peek" data-peek="${i}">peek</button>`}</div>`).join("")}</div>
    </div>
    ${res.packs.length ? `<div class="card"><h2>Kometa defaults in your config</h2><p class="small muted">These become ${esc(APP())} starter packs for the matching library.</p>
      ${res.packs.map((p) => `<div class="row small" style="padding:4px 0"><code>default: ${esc(p.default)}</code> in ${esc(p.library)} →
        ${p.pack && p.library_key ? `<span class="badge good">${p.count ?? 0} collections from the “${esc(p.pack)}” pack</span>` : p.pack ? '<span class="badge warn">no Plex library with that name</span>' : '<span class="badge bad">not supported yet</span>'}</div>`).join("")}
      ${res.pack_rules.length ? `<label class="check" style="margin-top:10px"><input type="checkbox" id="imp-packs" checked> Include these ${res.pack_rules.length} collections</label>` : ""}</div>` : ""}
    ${res.franchise ? `<div class="card row" style="gap:14px;flex-wrap:wrap;align-items:center"><div style="flex:1;min-width:240px"><h3 style="margin:0">Franchise collections</h3>
      <p class="small muted" style="margin:2px 0 0">Your “${esc(res.franchise.name)}” dynamic collections (at least ${res.franchise.min_items} movies${res.franchise.remove_suffix ? `, without “${esc(res.franchise.remove_suffix)}”` : ""}${res.franchise.remove_prefix ? ` or “${esc(res.franchise.remove_prefix)}”` : ""}) become ${esc(APP())}'s Automatic franchises.</p></div>
      <button type="button" id="imp-fr">Set up automatic franchises</button></div>` : ""}
    ${res.file_refs.length ? `<div class="card"><h3>Files your config points to</h3><p class="small muted">Add these files above to import their collections too:</p>
      <ul class="small">${res.file_refs.map((f) => `<li>${esc(f.file)} <span class="muted">(${esc(f.library)})</span></li>`).join("")}</ul></div>` : ""}
    <div class="bottom-bar"><span class="muted small">Imported collections arrive as drafts. Nothing is built until you preview and build each one.</span><span class="spacer"></span>
      <button class="primary" id="do-import">Import selected</button></div>`;
  const ruleFor = (c) => ({ ...c.rule, library: $("#imp-lib")?.value || guessLib(), draft: true });
  if ($("#imp-fr")) $("#imp-fr").onclick = async () => {
    const movie = libs.find((l) => l.key === ($("#imp-lib")?.value || guessLib()) && l.type === "movie") || S.libs.find((l) => l.type === "movie");
    if (!movie) { toast("No movie library to use", true); return; }
    const f = res.franchise;
    await api("POST", `/api/franchises/${movie.key}/settings`, { min_items: f.min_items, remove_prefix: f.remove_prefix, remove_suffix: f.remove_suffix, enabled: true });
    setLib(movie.key); location.hash = "#/franchises";
  };
  $$("[data-peek]", out).forEach((b) => (b.onclick = () => peekRule(ruleFor(res.collections[b.dataset.peek]))));
  $("#do-import").onclick = async (e) => {
    const chosen = $$("[data-c]:checked", out).map((c) => ruleFor(res.collections[c.dataset.c]));
    if ($("#imp-packs")?.checked) chosen.push(...res.pack_rules);
    if (!chosen.length) { toast("Nothing selected", true); return; }
    e.target.disabled = true;
    try {
      const r = await api("POST", "/api/collections/bulk", { rules: chosen, build: false });
      toast(`Imported ${r.created} drafts${r.skipped.length ? ` (${r.skipped.length} skipped: already exist)` : ""}`);
      if (e.target.isConnected) { if (chosen[0]) setLib(chosen[0].library); location.hash = "#/"; }
    } catch (err) { toast(err.message, true); e.target.disabled = false; }
  };
}

// ---------------------------------------------------------------------------
// settings
// ---------------------------------------------------------------------------
// ---------------------------------------------------------------------------
// "What's new" after an update
// ---------------------------------------------------------------------------
const NEWS_ICONS = {
  stack: '<path d="m12 3 9 5-9 5-9-5z"/><path d="m3 12.5 9 5 9-5"/>',
  bell: '<path d="M6 10a6 6 0 0 1 12 0c0 5 2 6 2 7H4c0-1 2-2 2-7z"/><path d="M10 20.5h4"/>',
  home: '<path d="M4 11 12 4l8 7"/><path d="M6 9.5V20h12V9.5"/>',
  refresh: '<path d="M21 12a9 9 0 1 1-3-6.7"/><path d="M21 4v5h-5"/>',
  franchise: '<rect x="2" y="7" width="6" height="13" rx="1.2"/><rect x="9" y="4" width="6" height="16" rx="1.2"/><rect x="16" y="9" width="6" height="11" rx="1.2"/>',
  poster: '<rect x="5" y="3" width="14" height="18" rx="2"/><path d="m8 15 3-3 2 2 3-4"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
  backup: '<path d="M12 3v12"/><path d="m7 10 5 5 5-5"/><path d="M4 21h16"/>',
  trakt: '<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
  list: '<path d="M8 6h13M8 12h13M8 18h13"/><path d="M3 6h.01M3 12h.01M3 18h.01"/>',
  spark: '<path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5 18 18M6 18l2.5-2.5M15.5 8.5 18 6"/>',
};

async function checkWhatsNew() {
  let r;
  try { r = await api("GET", "/api/whatsnew"); } catch (e) { return; }
  if (!r.show || !$("#modal").hidden) return;
  showWhatsNew(r, false);
  api("POST", "/api/whatsnew/seen").catch(() => {});
}

function showWhatsNew(r, fromSettings) {
  const vs = r.versions || [];
  if (!vs.length) { toast("No release notes in this build."); return; }
  const many = vs.length > 1;
  const icon = (k) => `<span class="news-ic"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${NEWS_ICONS[k] || NEWS_ICONS.spark}</svg></span>`;
  const versionBlock = (v) => {
    const main = v.items.filter((i) => !i.minor), minor = v.items.filter((i) => i.minor);
    return `${many ? `<div class="news-ver"><b>${esc(v.version)}</b><span class="muted small">${esc(v.date || "")}</span></div>` : ""}
      ${v.intro && (many || fromSettings) ? `<p class="small muted" style="margin:0 0 4px">${esc(v.intro)}</p>` : ""}
      <div class="news-items">${main.map((i) => `<div class="news-item">${icon(i.icon)}<div><b>${esc(i.title)}</b>${i.text ? `<span>${esc(i.text)}</span>` : ""}
        ${i.link ? `<a href="${esc(i.link)}" class="news-go" data-go>${esc(i.label || "Take a look")} →</a>` : ""}</div></div>`).join("")}</div>
      ${minor.length ? `<div class="news-also"><b class="small">Also</b><ul>${minor.map((i) => `<li>${esc(i.title)}</li>`).join("")}</ul></div>` : ""}`;
  };
  const head = fromSettings ? "Release notes" : many ? `${vs.length} updates since you last looked` : "What's new in Shelfwise";
  modal(`<div class="news-head">
      <svg width="52" height="52" viewBox="0 0 64 64" aria-hidden="true"><rect width="64" height="64" rx="15" fill="#111113"/><rect x="12" y="14" width="17" height="17" rx="3" fill="#ff6b4a"/><rect x="35" y="14" width="17" height="17" rx="3" fill="#f4f4f5" opacity=".85"/><rect x="12" y="35" width="17" height="17" rx="3" fill="#f4f4f5" opacity=".5"/><rect x="35" y="35" width="17" height="17" rx="3" fill="#ff6b4a" opacity=".6"/></svg>
      <div><span class="news-badge">${fromSettings ? `You're on ${esc(r.current)}` : `Updated to ${esc(r.current)}`}</span><h2 id="news-h">${esc(head)}</h2></div>
      <button type="button" class="news-x" aria-label="Close" onclick="closeModal()"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18"/></svg></button>
    </div>
    <div class="news-body">${vs.map(versionBlock).join('<hr class="news-sep">')}</div>
    <div class="news-foot"><a href="https://github.com/chdrummer/shelfwise/blob/main/CHANGELOG.md" target="_blank" rel="noopener">Full changelog</a><span class="spacer"></span>
      <button type="button" class="primary" onclick="closeModal()">Got it</button></div>`, (body) => {
    $("#modal").classList.add("news");
    $("#modal .modal-card").setAttribute("aria-labelledby", "news-h");
    $$("[data-go]", body).forEach((a) => a.addEventListener("click", () => setTimeout(closeModal, 0)));
    const btn = $(".news-foot .primary", body); if (btn) btn.focus();
  });
}

async function hookSettings(box) {
  let info;
  try { info = await api("GET", "/api/webhooks"); } catch (e) { box.innerHTML = `<p class="small danger">${esc(e.message)}</p>`; return; }
  const url = `${location.origin}${info.path}`;
  const hist = info.history || [];
  box.innerHTML = `<p class="small muted" style="margin:0 0 10px">When Radarr or Sonarr imports a movie or show, ${esc(APP())} waits for Plex to add it, then rebuilds only the collections it belongs in. No need to wait for the next scheduled build. New episodes of shows you already have only rebuild collections like Recently Added.</p>
    <label class="field"><span>Webhook URL</span><div class="row" style="gap:8px"><input type="text" id="hook-url" value="${esc(url)}" readonly style="flex:1;font-family:ui-monospace,Menlo,monospace;font-size:13px"><button type="button" id="hook-copy">Copy</button></div></label>
    <details class="hook-how"><summary class="small">How to set it up in Radarr and Sonarr</summary>
      <ol class="small muted">
        <li>In Radarr (and Sonarr), go to <b>Settings → Connect → +</b> and choose <b>Webhook</b>.</li>
        <li>Name it ${esc(APP())}. Tick <b>On Import</b> (some versions call it On File Import) and leave the rest off.</li>
        <li>Paste the URL above, keep <b>Method: POST</b>, and click <b>Test</b>. It shows up below as “Connected”.</li>
        <li>Click <b>Save</b>.</li>
      </ol>
      <p class="small muted">If Radarr or Sonarr reaches ${esc(APP())} by a different address (for example <code>http://192.168.1.10:8765</code> or the container name), keep the part from <code>/api/webhook/</code> on. Anyone with this URL can ask for rebuilds, so keep it private. <button type="button" class="linkish" id="hook-new">Make a new URL</button></p>
    </details>
    ${info.pending.length ? `<p class="small">Waiting for Plex: ${info.pending.map((p) => esc(p.title)).join(", ")}</p>` : ""}
    ${hist.length ? `<table class="runs" style="margin-top:8px">${hist.slice(0, 8).map((h) => `<tr><td class="muted" style="white-space:nowrap">${ago(h.at)}</td><td>${esc(h.app || "")}</td><td>${esc(h.title)}${h.year ? ` (${h.year})` : ""}</td><td class="muted">${esc(h.result)}</td></tr>`).join("")}</table>`
      : '<p class="small muted">Nothing received yet.</p>'}`;
  $("#hook-copy", box).onclick = async () => {
    try { await navigator.clipboard.writeText(url); toast("Copied"); } catch (e) { $("#hook-url", box).select(); document.execCommand("copy"); toast("Copied"); }
  };
  $("#hook-new", box).onclick = async () => {
    const ok = await confirmBox("Make a new webhook URL?", "The old URL stops working, so paste the new one into Radarr and Sonarr.", "Make new URL");
    if (!ok) return;
    await api("POST", "/api/webhooks/token"); hookSettings(box);
  };
}

async function restoreFlow(data, run) {
  S.collections = await api("GET", "/api/collections");  // empty until the Collections page has been open
  const n = (data.collections || []).length, mine = S.collections.length;
  const when = data.exported_at ? new Date(data.exported_at).toLocaleString() : "an unknown date";
  const ok = await confirmBox(`Restore ${n} collection${n === 1 ? "" : "s"}?`,
    `From a backup made ${esc(when)}. They arrive as drafts, so nothing changes in Plex until you preview and build them.`, "Restore",
    `${mine ? `<label class="check"><input type="checkbox" name="replace"> Replace my current ${mine} collection${mine === 1 ? "" : "s"} instead of adding to them <span class="muted">(Plex collections are left alone)</span></label>` : ""}
     <label class="check"><input type="checkbox" name="settings" checked> Also restore settings${data.includes_keys ? " (including API keys and sign-ins)" : ""}</label>`);
  if (!ok) return;
  try {
    const r = await run(ok.checks.replace ? "replace" : "merge", !!ok.checks.settings);
    await refreshStatus();
    S.defPoster = null;  // read again: the restore may have changed it
    S.collections = await api("GET", "/api/collections");
    if (location.hash.startsWith("#/settings")) await viewSettings("backup");  // show the restored settings
    const skipped = r.skipped.length ? `<p class="small muted">Skipped ${r.skipped.length}:</p><ul class="small muted">${r.skipped.slice(0, 12).map((x) => `<li>${esc(x.name)}: ${esc(x.reason)}</li>`).join("")}${r.skipped.length > 12 ? `<li>…and ${r.skipped.length - 12} more</li>` : ""}</ul>` : "";
    modal(`<h2>Restored ${r.added} collection${r.added === 1 ? "" : "s"}</h2>
      <p class="muted">They're drafts, in the order you'd arranged them: open Collections and use <b>Build drafts</b> when you're ready.${r.settings.length ? ` Also restored: ${esc(r.settings.join(", "))}.` : ""}</p>${skipped}
      <div class="row end" style="margin-top:16px"><button type="button" onclick="closeModal()">Stay here</button><a class="btn primary" href="#/" onclick="closeModal()">Go to collections</a></div>`);
  } catch (err) { toast(err.message, true); }
}

async function backupFolder(box) {
  let info;
  try { info = await api("GET", "/api/backups"); } catch (e) { box.innerHTML = `<p class="small danger">${esc(e.message)}</p>`; return; }
  const size = (b) => (b > 1e6 ? `${(b / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1e3))} KB`);
  const a = info.auto;
  box.innerHTML = `<h4>Backups in your appdata folder</h4>
    <p class="small muted" style="margin:0 0 10px">Saved to <code>${esc(info.folder.replace(/^\/config/, "appdata/" + APP().toLowerCase()))}</code>, with your keys included (the folder is as private as ${esc(APP())}'s own database).</p>
    <div class="row" style="gap:10px;flex-wrap:wrap;align-items:end">
      <button type="button" id="bk-save">Save backup now</button>
      <label class="field" style="margin:0"><span>Automatic backups</span><select id="bk-auto">
        ${[["off", "Off"], ["daily", "Every day"], ["weekly", "Every week"]].map(([k, l]) => `<option value="${k}" ${a.schedule === k ? "selected" : ""}>${l}</option>`).join("")}</select></label>
      <label class="field" style="margin:0;width:120px"><span>Keep the last</span><input type="number" id="bk-keep" min="1" max="100" value="${a.keep}"></label>
      ${a.last ? `<span class="small muted" style="padding-bottom:10px">Last automatic backup ${ago(a.last)}</span>` : ""}
    </div>
    ${info.files.length ? `<table class="runs bk-list">${info.files.map((f) => `<tr data-name="${esc(f.name)}">
      <td>${esc(new Date(f.modified * 1000).toLocaleString())}${f.auto ? ' <span class="badge">auto</span>' : ""}</td>
      <td class="muted">${size(f.size)}</td>
      <td class="bk-acts"><button type="button" class="ghost small" data-bk="restore">Restore</button><a class="btn ghost small" href="/api/backups/${encodeURIComponent(f.name)}">Download</a><button type="button" class="ghost small danger" data-bk="del">Delete</button></td></tr>`).join("")}</table>`
      : '<p class="small muted">No saved backups yet.</p>'}`;
  $("#bk-save", box).onclick = async (e) => {
    e.target.disabled = true;
    try { const r = await api("POST", "/api/backups"); toast(`Saved ${r.name} (${r.collections} collections)`); }
    catch (err) { toast(err.message, true); }
    backupFolder(box);
  };
  const saveAuto = async () => {
    try { await api("POST", "/api/backups/auto", { schedule: $("#bk-auto", box).value, keep: $("#bk-keep", box).value }); toast("Saved"); }
    catch (err) { toast(err.message, true); }
  };
  $("#bk-auto", box).onchange = saveAuto;
  $("#bk-keep", box).onchange = saveAuto;
  $$("[data-bk]", box).forEach((b) => (b.onclick = async () => {
    const name = b.closest("tr").dataset.name;
    if (b.dataset.bk === "del") {
      const ok = await confirmBox("Delete this backup?", esc(name), "Delete");
      if (!ok) return;
      await api("DELETE", `/api/backups/${encodeURIComponent(name)}`); backupFolder(box); return;
    }
    let data;
    try { data = await api("GET", `/api/backups/${encodeURIComponent(name)}`); } catch (err) { toast(err.message, true); return; }
    restoreFlow(data, (mode, settings) => api("POST", `/api/backups/${encodeURIComponent(name)}/restore`, { mode, settings }));
  }));
}

async function traktSignIn() {
  let info;
  try { info = await api("POST", "/api/trakt/auth/start"); } catch (e) { toast(e.message, true); return; }
  let stop = false;
  modal(`<h2>Sign in to Trakt</h2>
    <p class="muted">Open <a href="${esc(info.url)}" target="_blank" rel="noopener">${esc(info.url.replace("https://", ""))}</a> and enter this code:</p>
    <div class="device-code">${esc(info.code)}</div>
    <p class="small muted" data-state><span class="spinner small-spin"></span> Waiting for you to approve it on Trakt…</p>
    <div class="row end"><button type="button" onclick="closeModal()">Cancel</button></div>`, (el) => {
    const obs = new MutationObserver(() => { if ($("#modal").hidden) { stop = true; obs.disconnect(); } });
    obs.observe($("#modal"), { attributes: true });
  });
  window.open(info.url, "_blank", "noopener");
  const until = Date.now() + info.expires_in * 1000;
  while (!stop && Date.now() < until) {
    await new Promise((r) => setTimeout(r, info.interval * 1000));
    if (stop) return;
    let r;
    try { r = await api("POST", "/api/trakt/auth/poll"); } catch (e) { const st = $("[data-state]"); if (st) st.textContent = e.message; return; }
    if (r.state === "done") { closeModal(); await refreshStatus(); toast(`Signed in to Trakt${r.user ? " as " + r.user : ""}`); if (location.hash.startsWith("#/settings")) viewSettings(); return; }
    if (r.state !== "waiting") { const st = $("[data-state]"); if (st) st.textContent = r.state === "denied" ? "Trakt says the request was declined." : "The code ran out. Close this and try again."; return; }
  }
}

const SETTINGS_SECTIONS = [
  ["plex", "Plex & libraries"], ["posters", "Posters"], ["schedule", "Schedule"], ["lists", "List services"],
  ["arr", "Radarr & Sonarr"], ["notify", "Notifications"], ["backup", "Backup & import"], ["activity", "Activity & logs"],
];

function wireSchedule(sch) {
  const tz = sch.time_zone;
  const fmt = (iso, opts) => {
    try { return new Date(iso).toLocaleString(undefined, { timeZone: tz, ...opts }); }
    catch { return new Date(iso).toLocaleString(undefined, opts); }
  };
  const t12 = (hhmm) => { const [h, m] = hhmm.split(":").map(Number); return new Date(2000, 0, 1, h, m).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" }); };
  const six = (hhmm) => { const [h, m] = hhmm.split(":").map(Number); return [0, 6, 12, 18].map((k) => t12(`${(h + k) % 24}:${String(m).padStart(2, "0")}`)).join(", "); };
  const draw = (s) => {
    $("#sch-info").innerHTML = `The container's clock says <b>${esc(fmt(s.server_time, { weekday: "short", hour: "numeric", minute: "2-digit" }))}</b> (${esc(tz)}). If that's wrong, fix it in Unraid under Settings › Date and Time. If the Shelfwise template has a <code>TZ</code> setting, change it there instead.<br>
      Next daily build: <b>${esc(fmt(s.next_daily, { weekday: "short", hour: "numeric", minute: "2-digit" }))}</b> · weekly: <b>${esc(fmt(s.next_weekly, { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }))}</b> · every 6 hours: ${esc(six(s.build_time))}`;
  };
  draw(sch);
  $("#sch-save").onclick = async (e) => {
    e.target.disabled = true;
    try {
      const r = await api("POST", "/api/settings", { schedule: { build_time: $("#sch-time").value, build_day: Number($("#sch-day").value) } });
      $("#sch-time").value = r.schedule.build_time;
      draw(r.schedule);
      toast(`Builds now run at ${t12(r.schedule.build_time)}`);
    } catch (err) { toast(err.message, true); }
    e.target.disabled = false;
  };
}

function wireDefaultPoster(settings) {
  const holder = { poster: clone(settings.default_poster || { style: "none" }) };
  const cols = S.collections || [];
  const sample = cols.find((c) => c.rule.library === S.lib && !c.rule.draft) || cols.find((c) => !c.rule.draft);
  const sampleRule = sample ? clone(sample.rule)
    : { name: "Sample Collection", library: S.lib, sources: [NEW_SOURCES.plex.make()], filters: {}, sort: "title" };
  posterEditor($("#defpost-ui"), holder, () => ({ ...sampleRule, poster: holder.poster }), { allowUpload: false, allowText: false });
  const save = async () => {
    const r = await api("POST", "/api/settings", { default_poster: holder.poster });
    S.defPoster = r.default_poster; S.defPosterSet = true;
  };
  $("#defpost-save").onclick = async (e) => {
    e.target.disabled = true;
    try { await save(); toast("Default poster saved"); } catch (err) { toast(err.message, true); }
    e.target.disabled = false;
  };
  $("#defpost-all").onclick = async () => {
    if (holder.poster.style === "none") { toast("Pick a poster style first", true); return; }
    try { await save(); } catch (err) { toast(err.message, true); return; }
    S.openPosters = true;
    location.hash = "#/";
  };
}

const NOTIFY = [
  ["problems", "Something's wrong", "A collection keeps failing, or Plex can't be reached. Sent once, and once more when it works again."],
  ["summary", "Daily summary", "What changed in your collections, after the daily builds. Nothing is sent when nothing changed."],
  ["seasons", "Seasonal collections", "When one like Christmas comes back or goes away."],
  ["arr", "Sent to Radarr or Sonarr", "Missing titles that a build sent for download."],
  ["update", "New Shelfwise version", "When there's an update to install."],
];
async function notifySettings(box) {
  let n;
  try { n = await api("GET", "/api/notifications"); } catch (e) { box.innerHTML = `<h3>Discord</h3><p class="small danger">${esc(e.message)}</p>`; return; }
  if (!box.isConnected) return;
  const draw = () => {
    box.innerHTML = `<h3>Discord</h3>
      <p class="small muted" style="margin:0 0 14px">Get a message in your own Discord channel about what happened while you weren't looking.</p>
      <div class="field"><label class="small muted" for="nt-url" style="display:block;margin-bottom:4px">Webhook link</label>
        <div class="key-row"><input type="password" id="nt-url" value="${esc(n.url)}" placeholder="https://discord.com/api/webhooks/…" autocomplete="off"><button type="button" id="nt-test">Test</button></div>
        <div class="test-result small ${n.error ? "bad" : ""}" id="nt-result" aria-live="polite">${n.error ? `✗ ${esc(n.error)}` : ""}</div></div>
      <details class="nt-how" ${n.url ? "" : "open"}><summary class="small muted">Where do I find this link?</summary>
        <ol class="small muted"><li>In Discord, open the settings of the channel you want to use (the gear next to its name).</li><li>Go to <b>Integrations</b>, then <b>Webhooks</b>, and click <b>New Webhook</b>.</li><li>Click the new webhook, then <b>Copy Webhook URL</b>, and paste it above.</li></ol>
        <p class="small muted">Keep the link to yourself: anyone who has it can post in that channel.</p></details>
      <div class="nt-list">${NOTIFY.map(([k, name, about]) => `<label class="set-row"><input type="checkbox" data-on="${k}" ${n.on[k] ? "checked" : ""}><div><b>${name}</b><small>${about}</small></div></label>`).join("")}</div>
      <div class="row end" style="margin-top:14px">${n.url ? '<button type="button" class="quiet-btn danger" id="nt-off">Turn off</button>' : ""}<button type="button" class="primary" id="nt-save">Save</button></div>`;
    const url = $("#nt-url", box), out = $("#nt-result", box);
    const say = (ok, text) => { out.className = `test-result small ${ok ? "ok" : "bad"}`; out.textContent = `${ok ? "✓" : "✗"} ${text}`; };
    url.oninput = () => { out.textContent = ""; };
    $("#nt-test", box).onclick = async (e) => {
      const b = e.currentTarget;
      b.disabled = true; out.className = "test-result small muted"; out.innerHTML = '<span class="spinner small-spin"></span> Sending…';
      try { const r = await api("POST", "/api/notifications/test", { url: url.value }); say(r.ok, r.message); } catch (err) { say(false, err.message); }
      b.disabled = false;
    };
    const save = async (body, done) => {
      try { n = await api("POST", "/api/notifications", body); draw(); toast(done); } catch (err) { say(false, err.message); }
    };
    $("#nt-save", box).onclick = () => save({ url: url.value, on: Object.fromEntries($$("[data-on]", box).map((c) => [c.dataset.on, c.checked])) },
      url.value.trim() ? "Saved" : "Saved. Add a webhook link to get messages.");
    if ($("#nt-off", box)) $("#nt-off", box).onclick = () => save({ url: "" }, "Notifications are off");
  };
  draw();
}

/* Under the Settings menu: whether this is the newest version on GitHub. Click it to look again. */
async function showUpdate(again = false) {
  const box = $("#up-state"); if (!box) return;
  if (again) box.innerHTML = '<span class="spinner small-spin"></span> Checking…';
  let u;
  try { u = await api("GET", `/api/update${again ? "?again=true" : ""}`); } catch { u = { state: "unknown" }; }
  if (!box.isConnected) return;
  box.innerHTML = u.state === "behind"
    ? `<a class="up-new" href="${esc(u.url)}" target="_blank" rel="noopener">Update available${u.latest ? `: ${esc(u.latest)}` : ""}</a><small>In Unraid: Docker › Check for Updates</small>`
    : `<button type="button" title="Check again">${u.state === "current" ? '<span class="dot"></span>Up to date' : "Couldn't check for updates"}</button>`;
  const b = $("button", box); if (b) b.onclick = () => showUpdate(true);
}

async function viewSettings(want) {
  const sec = SETTINGS_SECTIONS.some(([id]) => id === want) ? want : (store.get("sw-settings", "plex"));
  const [settings, runs, cols] = await Promise.all([api("GET", "/api/settings"), api("GET", "/api/runs"),
    S.collections ? Promise.resolve(S.collections) : api("GET", "/api/collections")]);
  S.collections = cols;
  const st = S.status;
  app.innerHTML = `
    <div class="page-head"><h1>Settings</h1></div>
    <div class="settings-wrap">
    <div class="settings-side"><nav class="settings-nav" aria-label="Settings sections">${SETTINGS_SECTIONS.map(([id, label]) => `<a href="#/settings/${id}" data-secbtn="${id}" class="${id === sec ? "on" : ""}" ${id === sec ? 'aria-current="page"' : ""}>${label}</a>`).join("")}</nav>
      <div class="about">
        <div><button type="button" class="about-link" id="news-open">What's new</button><a class="about-link" href="https://github.com/chdrummer/shelfwise" target="_blank" rel="noopener">GitHub ${svg('<path d="M8 5h11v11M19 5 5 19"/>', 11, 2.4)}<span class="sr-only"> (opens in a new tab)</span></a></div>
        <p>${esc(APP())} ${esc(st.version || "")}</p>
        <p id="up-state" aria-live="polite">&nbsp;</p>
      </div></div>
    <div class="settings-body">
<section class="settings-sec" data-sec="plex">
    <div class="card"><h3>Plex server</h3>
      <div class="set-row"><div><b>${st.connected ? esc(st.server_name) : "Not connected"}</b><small>${st.connected ? (st.demo ? "Demo data" : `Connected at ${esc(st.server_url)}`) : `<span class="danger">${esc(st.error || "Sign in to Plex to start")}</span>`}</small></div>
        <button id="reconnect">${st.demo ? "Connect a real server" : "Change server"}</button><button class="quiet-btn danger" id="disconnect">Disconnect</button></div>
    </div>
    <div class="card"><h3>Libraries</h3><p class="small muted" style="margin:0">Turn off any you don't want to see here. Collections already in Plex keep updating.</p><div id="lib-picker"></div>
      ${st.connected ? `<div class="set-row last"><div><b>Refresh now</b><small>Only needed if a change you just made in Plex isn't showing yet.</small></div><button type="button" id="lib-refresh">Refresh libraries</button></div>` : ""}</div>
</section><section class="settings-sec" data-sec="posters">
    <div class="card stack"><h3>Default poster</h3>
      <p class="small muted" style="margin:0">New collections start with this look: ones you make, starter packs and Kometa imports. You can still change it on any collection. Automatic franchises keep their own setting.</p>
      <div id="defpost-ui"></div>
      <div class="row end"><button id="defpost-all">Use it on every collection…</button><button class="primary" id="defpost-save">Save default</button></div>
    </div>
</section><section class="settings-sec" data-sec="schedule">
    <div class="card stack"><h3>Build time</h3>
      <p class="small muted" style="margin:0">When collections set to rebuild every day, every week or every 6 hours are built. The Build button and Radarr/Sonarr updates still work any time. If the server is off at that time, it catches up once when it's back. If a build fails, or a list can't be read, it's tried again after 15 minutes, 1 hour and 3 hours.</p>
      <div class="grid2">
        <label class="field"><span>Daily builds run at</span><input type="time" id="sch-time" value="${esc(settings.schedule.build_time)}" step="300"></label>
        <label class="field"><span>Weekly builds run on</span><select id="sch-day">${settings.schedule.days.map((d, i) => `<option value="${i}" ${i === settings.schedule.build_day ? "selected" : ""}>${d}</option>`).join("")}</select></label>
      </div>
      <p class="small muted" id="sch-info" style="margin:0"></p>
      <div class="row end"><button class="primary" id="sch-save">Save</button></div>
    </div>
</section><section class="settings-sec" data-sec="lists">
    <div class="card stack"><h3>List services</h3>
      ${keyField("s-tmdb", "tmdb", 'TMDB API key or read access token — <a href="https://www.themoviedb.org/settings/api" target="_blank" rel="noopener">get one free</a>', settings.tmdb_key, "Not set")}
      <label class="field" style="max-width:360px"><span class="small muted">Your country, for streaming services</span><select id="s-region"><option value="${esc(settings.watch_region || "US")}">${esc(settings.watch_region || "US")}</option></select></label>
      ${keyField("s-trakt", "trakt", 'Trakt Client ID — <a href="https://developer.trakt.tv/apps" target="_blank" rel="noopener">create an app</a> (any name; redirect URI <code>urn:ietf:wg:oauth:2.0:oob</code>)', settings.trakt_client_id, "Not set")}
      <div class="trakt-auth" id="trakt-auth">
        <label class="field"><span class="small muted" style="display:block;margin-bottom:4px">Trakt Client Secret (only if your Trakt app has one; new ones don't)</span>
          <input type="password" id="s-trakt-secret" value="${esc(settings.trakt_client_secret || "")}" placeholder="Not set" autocomplete="off"></label>
        <div class="row trakt-signin">${st.trakt_user
          ? `<span class="ok small">✓ Signed in to Trakt as <b>${esc(st.trakt_user)}</b></span><button type="button" class="ghost small danger" id="trakt-out">Sign out</button>`
          : `<button type="button" id="trakt-in">Sign in to Trakt</button><span class="small muted">Adds “Recommended for you”, your watchlist and your own lists.</span>`}</div>
      </div>
      ${keyField("s-mdb", "mdblist", 'MDBList API key — <a href="https://mdblist.com/preferences/" target="_blank" rel="noopener">get one free</a> under API Access (optional: public links work without it)', settings.mdblist_key, "Not set")}
      <p class="small muted" style="margin:0">Test checks the key as typed, so you can try it before saving.</p>
      <div class="row end"><button class="primary" id="s-save">Save</button></div>
    </div>
</section><section class="settings-sec" data-sec="arr">
    <div class="card stack" id="arr-card"><h3>Radarr &amp; Sonarr</h3>
      <p class="small muted" style="margin:0">Send titles a collection's lists have but your library doesn't. Nothing is sent unless you turn it on for a collection, or press Send in a preview.</p>
      <div class="arr-block" data-svc="radarr"></div>
      <div class="arr-block" data-svc="sonarr"></div>
    </div>
    <div class="card stack" id="hook-card"><h3>Update when something new arrives</h3>
      <div id="hook-ui"><span class="spinner small-spin"></span></div>
    </div>
</section><section class="settings-sec" data-sec="notify">
    <div class="card" id="notify-ui"><span class="spinner small-spin"></span></div>
</section><section class="settings-sec" data-sec="activity">
    <div class="card"><h3>Recent builds</h3>
      ${runs.length ? `<table class="runs">${runs.map((r) => `<tr><td class="muted" style="white-space:nowrap">${ago(r.started)}</td><td>${esc(r.name)}</td>
        <td class="status-line ${r.status}">${esc(r.message)}</td></tr>`).join("")}</table>` : '<p class="muted">Nothing built yet.</p>'}
    </div>
    <div class="card row" style="gap:14px;flex-wrap:wrap;align-items:center"><div style="flex:1;min-width:240px"><h3 style="margin:0">Logs</h3>
      <p class="small muted" style="margin:2px 0 0">Kept in <code>appdata/${esc(APP().toLowerCase())}/logs</code> (about 5 MB at most, older lines roll off). Keys and tokens are blanked out, so you can attach it to a bug report as it is.</p></div>
      <a class="btn" href="/api/logs" download>Download logs</a></div>
    <p class="small muted">Collections ${esc(APP())} manages carry the “${esc(S.status.label || APP())}” label in Plex · <a href="/api/docs" target="_blank">API</a></p>
</section><section class="settings-sec" data-sec="backup">
    <div class="card stack"><h3>Backup &amp; restore</h3>
      <p class="small muted" style="margin:0">Save all your collections, their order and your settings to one file. Restore it here or on a new server: libraries are matched by name.</p>
      <div class="row" style="gap:10px;flex-wrap:wrap;align-items:center">
        <button type="button" id="bk-download" class="primary">Download backup</button>
        <label class="btn">Restore from file…<input type="file" id="bk-file" accept=".json,application/json" hidden></label>
        <label class="check" style="margin:0"><input type="checkbox" id="bk-keys"> Include API keys &amp; sign-ins</label>
      </div>
      <p class="small muted" style="margin:0">Without that box the file has no passwords or keys, so it's safe to share. The Plex sign-in is never included.</p>
      <div class="bk-folder" id="bk-folder"><span class="spinner small-spin"></span></div>
    </div>
    <div class="card row"><div style="flex:1;min-width:200px"><h3 style="margin:0">Import from Kometa</h3><p class="small muted" style="margin:2px 0 0">Bring over collections from your Kometa or Plex Meta Manager files.</p></div><a class="btn" href="#/import">Open import</a></div>

    </section></div></div>`;
  wireKeyTests(app);
  wireDefaultPoster(settings);
  wireSchedule(settings.schedule);
  const showSec = (id) => {
    $$(".settings-sec", app).forEach((el) => (el.hidden = el.dataset.sec !== id));
    $$("[data-secbtn]", app).forEach((el) => { el.classList.toggle("on", el.dataset.secbtn === id); if (el.dataset.secbtn === id) el.setAttribute("aria-current", "page"); else el.removeAttribute("aria-current"); });
    store.set("sw-settings", id);
  };
  $$("[data-secbtn]", app).forEach((el) => (el.onclick = (e) => { e.preventDefault(); history.replaceState(null, "", `#/settings/${el.dataset.secbtn}`); showSec(el.dataset.secbtn); window.scrollTo(0, 0); }));
  showSec(sec);
  arrSettings();
  hookSettings($("#hook-ui"));
  notifySettings($("#notify-ui"));
  if (st.connected) libraryPicker($("#lib-picker"));
  $("#s-save").onclick = async () => {
    await api("POST", "/api/settings", { tmdb_key: $("#s-tmdb").value, trakt_client_id: $("#s-trakt").value,
      trakt_client_secret: $("#s-trakt-secret").value, mdblist_key: $("#s-mdb").value });
    await refreshStatus(); toast("Saved"); viewSettings();
  };
  api("GET", "/api/tmdb/regions").then((regs) => {
    const sel = $("#s-region"); if (!sel) return;
    sel.innerHTML = regs.map((r) => `<option value="${r.code}" ${r.code === (settings.watch_region || "US") ? "selected" : ""}>${esc(r.name)}</option>`).join("");
  }).catch(() => {});
  $("#s-region").onchange = async (e) => { await api("POST", "/api/settings", { watch_region: e.target.value }); toast("Saved"); };
  showUpdate();
  if ($("#lib-refresh")) $("#lib-refresh").onclick = async (e) => {
    const b = e.target; b.disabled = true; b.innerHTML = '<span class="spinner"></span> Reading your libraries…';
    try { const r = await api("POST", "/api/libraries/refresh"); S.options = {};
      toast("Up to date: " + r.map((l) => `${l.title} ${l.items.toLocaleString()}`).join(" · ")); }
    catch (err) { toast(err.message, true); }
    b.disabled = false; b.textContent = "Refresh libraries";
  };
  $("#bk-download").onclick = () => {
    const a = document.createElement("a");
    a.href = `/api/backup?keys=${$("#bk-keys").checked}`;
    document.body.appendChild(a); a.click(); a.remove();
  };
  $("#bk-file").onchange = async (e) => {
    const file = e.target.files[0]; e.target.value = "";
    if (!file) return;
    let data;
    try { data = JSON.parse(await file.text()); } catch (err) { toast("That file isn't valid JSON.", true); return; }
    if (!data || data.kind !== "shelfwise-backup") { toast("That isn't a Shelfwise backup file.", true); return; }
    restoreFlow(data, (mode, settings) => api("POST", "/api/restore", { data, mode, settings }));
  };
  backupFolder($("#bk-folder"));
  $("#news-open").onclick = async () => { try { showWhatsNew(await api("GET", "/api/whatsnew?all=1"), true); } catch (e) { toast(e.message, true); } };
  if ($("#trakt-in")) $("#trakt-in").onclick = async () => {
    await api("POST", "/api/settings", { trakt_client_id: $("#s-trakt").value, trakt_client_secret: $("#s-trakt-secret").value });
    traktSignIn();
  };
  if ($("#trakt-out")) $("#trakt-out").onclick = async () => {
    const ok = await confirmBox("Sign out of Trakt?", "Collections that use your Trakt recommendations, watchlist or private lists will stop updating until you sign in again.", "Sign out");
    if (!ok) return;
    await api("POST", "/api/trakt/auth/signout"); await refreshStatus(); viewSettings();
  };
  $("#reconnect").onclick = async () => { await api("POST", "/api/disconnect"); S.libs = []; S.options = {}; await refreshStatus(); location.hash = "#/setup"; };
  $("#disconnect").onclick = async () => {
    const ok = await confirmBox("Disconnect from Plex?", "Your collection rules stay saved. Collections already in Plex are left alone.", "Disconnect");
    if (!ok) return;
    await api("POST", "/api/disconnect"); S.libs = []; S.options = {}; await refreshStatus(); location.hash = "#/setup";
  };
}

route();
