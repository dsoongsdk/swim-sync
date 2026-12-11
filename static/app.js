const $ = (id) => document.getElementById(id);
let state = null, view = "device", drawn = "", timer = null, notice = "", seenJob = 0, starting = false;
const collapsed = new Set(JSON.parse(localStorage.getItem("collapsed") || "[]"));

// Build elements with text nodes only: song names come from outside and are never parsed as HTML.
function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

async function api(path, method = "GET", body) {
  const response = await fetch(path, {
    method, headers: { "X-Swim": "1", "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Request failed");
  return data;
}

// `quick` is for changes that finish at once, which should not flash a spinner.
async function act(path, method = "POST", body, quick = false) {
  notice = "";
  starting = !quick;  // show the spinner on the click, before the server has answered
  if (starting) showBusy(true, "Working", "");
  try { await api(path, method, body); } catch (error) { notice = error.message; }
  starting = false;
  await poll();
  return !notice;
}

function showBusy(on, label, detail) {
  $("busy").hidden = !on;
  $("busy-label").textContent = label ? `${label}…` : "";
  $("busy-detail").textContent = detail || "";
}

const thumb = (url) => url && url.startsWith("https://")
  ? el("img", { className: "thumb", src: url, alt: "" })
  : el("span", { className: "thumb icon" }, "♪");
const mb = (bytes) => bytes >= 1e9 ? `${(bytes / 1e9).toFixed(2)} GB` : `${Math.round(bytes / 1e6)} MB`;
const clock = (s) => s ? `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}` : "";
const count = (n) => `${n} song${n === 1 ? "" : "s"}`;

const STATUS = {
  synced: "On OpenSwim", add: "Will be added at next sync", remove: "Will be removed at next sync",
  update: "Changed: sync to update", off: "Not on OpenSwim", unknown: "OpenSwim not connected",
};

function table(rows, withAlbum) {
  const head = el("tr", {}, el("th", { className: "num" }, "#"), el("th", {}, "Title"),
    withAlbum && el("th", { className: "album" }, "Album"), el("th", { className: "time" }, "Time"));
  const body = rows.map((row, i) => el("tr", { className: row.missing ? "missing" : "" },
    el("td", { className: "num" }, String(i + 1)),
    el("td", {}, el("div", { className: "title" }, thumb(row.cover),
      el("span", {}, el("b", {}, row.title), el("small", {}, row.artist)))),
    withAlbum && el("td", { className: "album" }, row.album || ""),
    el("td", { className: "time" }, row.missing ? "missing" : clock(row.duration))));
  return el("table", { className: "tracks" }, el("thead", {}, head), el("tbody", {}, ...body));
}

function hero(art, kind, title, meta) {
  return el("div", { className: "hero" }, art,
    el("div", {}, el("div", {}, kind), el("h1", {}, title), el("small", {}, meta)));
}

function setCollapsed(keys, value) {
  for (const key of keys) value ? collapsed.add(key) : collapsed.delete(key);
  localStorage.setItem("collapsed", JSON.stringify([...collapsed]));
  drawn = "";
  render();
}

function folderBlock(folder) {
  const closed = collapsed.has(folder.key);
  // The library's cover; if the playlist was deleted there, any song still known.
  const cover = state.playlists.find((p) => p.key === folder.key)?.cover
    || folder.tracks.find((t) => t.song)?.song.cover_url;
  const header = el("div", { className: "folder" },
    el("button", { className: "fold", ariaExpanded: String(!closed), onclick: () => setCollapsed([folder.key], !closed) },
      el("span", { className: "chevron" }, closed ? "▸" : "▾"),
      thumb(cover),
      el("h2", {}, folder.name),
      el("small", {}, count(folder.tracks.length))),
    el("button", { className: "pill ghost", textContent: "Remove", disabled: state.job.busy,
      ariaLabel: `Remove ${folder.name} from OpenSwim`, title: "Remove from OpenSwim. It stays in your library.",
      onclick: () => act(`/api/device/${folder.key}`, "DELETE") }));
  return el("section", { className: "block" }, header,
    !closed && table(folder.tracks.map((t) => ({
      title: t.song ? t.song.name : t.file, artist: t.song ? t.song.artist : "",
      cover: t.song?.cover_url, duration: t.song?.duration,
    })), false));
}

function deviceView() {
  const device = state.device;
  if (!device.connected) {
    return [hero(el("span", { className: "thumb icon" }, "≋"), "Player", "OpenSwim", "Not connected"),
      el("p", { className: "empty" }, "Plug in your OpenSwim to see what is on it.")];
  }
  const total = device.folders.reduce((n, f) => n + f.tracks.length, 0) + device.other.length;
  const parts = [hero(el("span", { className: "thumb icon" }, "≋"), "Player", "On OpenSwim",
    `${count(total)} · ${mb(device.free)} free of ${mb(device.total)}`)];
  parts.push(...device.folders.map(folderBlock));
  if (device.other.length) {
    parts.push(el("h2", { className: "section" }, "Other files"),
      el("p", { className: "note" }, "Not added by Swim Sync, so it never changes them. Their play order may differ."),
      table(device.other.map((f) => ({ title: f.file, artist: mb(f.size) })), false));
  }
  if (!total) parts.push(el("p", { className: "empty" }, "Nothing on the player yet."));
  return parts;
}

// Button controls for the 4GB OpenSwim, reworded from Shokz's guide and FAQ.
const HELP_SOURCE = "https://shokz.com/blogs/support/openswim-commands";
const MF = "Multifunction", UP = "Volume +", DOWN = "Volume −", MODE = "Mode";
const CONTROLS = [
  ["Basics", [
    ["Turn on or off", [MF], "Hold 3 sec"],
    ["Pause or play", [MF], "Click once", "One beep"],
    ["Louder or quieter", [UP, "or", DOWN], "Click while playing"],
    ["Check the battery", [UP, "or", DOWN], "Click while paused", "“Battery high / medium / low” or “Charge me”"],
  ]],
  ["Songs", [
    ["Next song", [UP], "Hold 2 sec while playing", "One beep"],
    ["Previous song", [DOWN], "Hold 2 sec while playing", "One beep"],
    ["Normal, repeat or shuffle", [MODE], "Click once", "“Normal”, “Repeat” or “Shuffle”"],
  ]],
  ["Playlists (folders)", [
    ["One playlist or everything", [DOWN, "+", MF], "Hold 2 sec", "“Play current folder” or “Play all folder”"],
    ["Next playlist", [UP, "+", MF], "Hold 2 sec", "“Next folder”"],
  ]],
  ["Settings", [
    ["Swimming or general sound", [MODE], "Hold 2 sec", "“Swimming mode” or “General mode”"],
    ["Change the voice language", [UP, "+", DOWN], "Hold 2 sec", "English, Chinese, Korean or Japanese"],
  ]],
];

function helpView() {
  const keys = (names) => el("span", { className: "keys" }, ...names.map((n) =>
    n === "+" || n === "or" ? el("small", {}, n) : el("kbd", {}, n)));
  return [
    hero(el("span", { className: "thumb icon" }, "?"), "Help", "Controls", "Shokz OpenSwim (4GB)"),
    el("div", { className: "help" },
      el("div", { className: "tip" },
        el("h2", {}, "Switching playlists in the water"),
        el("ol", {},
          el("li", {}, "Hold ", keys([DOWN, "+", MF]), " until you hear “Play current folder”."),
          el("li", {}, "Hold ", keys([UP, "+", MF]), " to move to the next playlist."),
          el("li", {}, "Repeat until you reach the one you want.")),
        el("small", {}, "“Next playlist” only works while “Play current folder” is on.")),
      ...CONTROLS.map(([title, rows]) => el("section", {},
        el("h2", {}, title),
        ...rows.map(([action, buttons, how, hear]) => el("div", { className: "control" },
          el("b", {}, action),
          el("div", {}, keys(buttons), el("small", {}, how)),
          el("small", {}, hear ? `You hear: ${hear}` : ""))))),
      el("p", {}, el("a", { href: HELP_SOURCE, target: "_blank", rel: "noreferrer" }, "Shokz’s full button guide ↗"))),
  ];
}

function playlistView(item, songs) {
  const busy = state.job.busy, base = `/api/playlists/${item.key}`;
  const tool = (label, onclick, extra = {}) => el("button", { className: "tool", onclick, ...extra }, label);
  return [
    hero(thumb(item.cover), item.kind[0].toUpperCase() + item.kind.slice(1), item.name,
      `${item.downloaded} of ${count(item.total)} downloaded · ${mb(item.bytes)}`),
    el("div", { className: "controls" },
      el("button", { className: item.enabled ? "pill ghost" : "pill",
        onclick: () => act(`${base}/enabled`, "POST", { value: !item.enabled }, true) },
        item.enabled ? "Remove from OpenSwim" : "Add to OpenSwim"),
      tool("↻ Update from Spotify", () => act(`${base}/refresh`), { disabled: busy }),
      tool("Delete", () => askDelete(item), { disabled: busy }),
      el("span", { className: "grow" }),
      el("span", { className: `badge ${item.status}` }, STATUS[item.status])),
    table(songs.map((s) => ({ title: s.name, artist: s.artist, album: s.album_name, cover: s.cover_url,
      duration: s.duration, missing: !s.downloaded })), true),
  ];
}

async function render() {
  if (view !== "device" && view !== "help" && !state.playlists.some((p) => p.key === view)) view = "device";
  const item = state.playlists.find((p) => p.key === view);
  const signature = JSON.stringify([view, state.playlists, state.device, state.job.busy, state.job.working]);
  if (signature !== drawn) {
    const wanted = view;
    const songs = item ? await api(`/api/playlists/${item.key}`) : null;
    if (wanted !== view) return;
    const top = $("main").dataset.view === view ? $("main").scrollTop : 0;
    $("main").replaceChildren(...(item ? playlistView(item, songs) : view === "help" ? helpView() : deviceView()).filter(Boolean));
    $("main").scrollTop = top;
    $("main").dataset.view = view;

    const working = state.job.working || [];
    const rows = state.playlists.map((p) =>
      el("button", { className: p.key === view ? "row selected" : "row", onclick: () => show(p.key) },
        thumb(p.cover),
        el("span", { className: "text" }, el("b", {}, p.name),
          el("small", {}, `${p.kind[0].toUpperCase() + p.kind.slice(1)} · ${count(p.total)}`)),
        working.includes(p.key)
          ? el("span", { className: "spin", title: "Working on this playlist" })
          : el("span", { className: `dot ${p.status}`, title: STATUS[p.status] })));
    // A playlist being added has no row until Spotify has answered, so show a stand-in.
    if (working.some((key) => !state.playlists.some((p) => p.key === key))) {
      rows.push(el("div", { className: "row" }, thumb(null),
        el("span", { className: "text" }, el("b", {}, "Adding…"), el("small", {}, "Reading from Spotify")),
        el("span", { className: "spin", title: "Working on this playlist" })));
    }
    $("library").replaceChildren(...(rows.length ? rows
      : [el("p", { className: "empty" }, "Paste a Spotify link above to add your first playlist.")]));
    drawn = signature;
  }

  const { device, job, log, pending } = state;
  $("nav-device").classList.toggle("selected", view === "device");
  $("nav-help").classList.toggle("selected", view === "help");
  $("nav-device-sub").textContent = device.connected
    ? count(device.folders.reduce((n, f) => n + f.tracks.length, 0) + device.other.length) : "Not connected";
  $("device-name").textContent = device.connected ? "OpenSwim connected" : "OpenSwim not connected";
  $("device-space").textContent = device.connected ? `${mb(device.free)} free of ${mb(device.total)}` : "";
  $("device-bar").style.width = device.connected ? `${100 * (1 - device.free / device.total)}%` : "0";
  $("sync").textContent = pending ? `Sync (${pending})` : "Sync";
  showBusy(job.busy || starting, job.busy ? job.label : "Working", job.busy ? (log.at(-1) || "") : "");
  $("add").querySelector("button").disabled = job.busy;
  $("auto").checked = state.auto_sync;
  $("sync").disabled = job.busy || !device.connected;
  $("eject").disabled = job.busy || !device.connected;

  const error = notice || job.error;
  $("status").classList.toggle("error", Boolean(error) && !job.busy);
  $("status").classList.toggle("busy", job.busy);
  // Once the player is plugged back in, an old "Safe to unplug" would be wrong.
  const last = device.connected && log.at(-1)?.startsWith("Ejected") ? "" : log.at(-1);
  $("status").textContent = job.busy ? `${job.label}… ${log.at(-1) || ""}`
    : error || (pending ? (state.auto_sync && device.connected ? "Syncing in a moment…" : "Changes waiting to be synced") : last || "Ready");
  const text = log.join("\n");
  if ($("log").textContent !== text) { $("log").textContent = text; $("log").scrollTop = $("log").scrollHeight; }
}

function show(next) { view = next; render(); }

function askDelete(item) {
  const dialog = $("confirm");
  dialog.querySelector("h3").textContent = `Delete ${item.name}?`;
  dialog.returnValue = "";
  dialog.onclose = () => dialog.returnValue === "yes" && act(`/api/playlists/${item.key}`, "DELETE", undefined, true);
  dialog.showModal();
}

async function poll() {
  clearTimeout(timer);
  try {
    state = await api("/api/state");
    // A finished add jumps to the new playlist.
    if (!state.job.busy && state.job.id > seenJob) {
      seenJob = state.job.id;
      if (state.job.label === "Adding from Spotify" && !state.job.error) view = state.playlists.at(-1)?.key || view;
    }
    await render();
  } catch (error) {
    $("status").textContent = "Cannot reach Swim Sync. Is it still running?";
    $("status").classList.add("error");
  }
  timer = setTimeout(poll, state?.job.busy ? 1000 : 3000);
}

$("add").onsubmit = async (event) => {
  event.preventDefault();
  if ($("link").value.trim() && await act("/api/playlists", "POST", { url: $("link").value })) $("link").value = "";
};
$("auto").onchange = () => act("/api/settings/auto-sync", "POST", { value: $("auto").checked }, true);
$("nav-device").onclick = () => show("device");
$("nav-help").onclick = () => show("help");
$("sync").onclick = () => act("/api/sync");
$("eject").onclick = () => act("/api/eject");
$("status").onclick = () => { $("log").hidden = !$("log").hidden; };
poll();
