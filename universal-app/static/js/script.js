// --- THEME ---
if (localStorage.getItem("theme") === "light")
  document.documentElement.classList.add("light");
function toggleTheme() {
  document.documentElement.classList.toggle("light");
  localStorage.setItem(
    "theme",
    document.documentElement.classList.contains("light") ? "light" : "dark",
  );
}

// --- NAVIGATION ---
function nav(id) {
  document
    .querySelectorAll(".view")
    .forEach((e) => e.classList.remove("active"));
  document
    .querySelectorAll(".nav-item")
    .forEach((e) => e.classList.remove("active"));
  document.getElementById("view-" + id).classList.add("active");
  event.currentTarget.classList.add("active");
}

// --- API & DATA ---
// Every request times out, so a server that went to sleep shows up as
// "unreachable" within a few seconds instead of hanging the page.
const REQUEST_TIMEOUT_MS = 5000;
async function request(ep, opts = {}) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), REQUEST_TIMEOUT_MS);
  try {
    // A network failure or timeout throws (server unreachable). Any answer from
    // the server, even an error page, counts as reached.
    const res = await fetch("/api/" + ep, { ...opts, signal: ctrl.signal, cache: "no-store" });
    try {
      return await res.json();
    } catch (e) {
      return { status: "error", http_status: res.status };
    }
  } finally {
    clearTimeout(timer);
  }
}
const API = {
  get: (ep) => request(ep),
  post: (ep, d) =>
    request(ep, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(d),
    }),
  del: (ep) => request(ep, { method: "DELETE" }),
};

// --- OFFLINE SUPPORT ---
// When the server can't be reached, keep showing the last devices, schedules
// and settings (also saved on the phone), and say how old they are. Switches
// and sliders are disabled: the browser can't reach the plugs without the
// server, and a light switching on hours after a tap would be a surprise.
// Schedule and setting changes are saved on the phone and sent, in order,
// when the server is back.
const CACHE_KEY = "wemoOps.cache";
const QUEUE_KEY = "wemoOps.queue";
let serverOnline = null; // null until the first answer
let lastUpdated = null;

function loadStored(key, fallback) {
  try {
    const v = JSON.parse(localStorage.getItem(key));
    return v == null ? fallback : v;
  } catch (e) {
    return fallback;
  }
}
function store(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) {}
}
function saveCache() {
  lastUpdated = Date.now();
  store(CACHE_KEY, { devices: cachedDevices, schedules: cachedSchedules, settings: currentSettings, at: lastUpdated });
}

let pendingQueue = loadStored(QUEUE_KEY, []);
function saveQueue() { store(QUEUE_KEY, pendingQueue); }

// Send a change now, or keep it for later if the server can't be reached.
async function sendOrQueue(op) {
  if (serverOnline !== false && pendingQueue.length === 0) {
    try {
      return await API[op.method](op.ep, op.body);
    } catch (e) {
      setOnline(false);
    }
  }
  op.queuedAt = Date.now();
  pendingQueue.push(op);
  saveQueue();
  updatePendingNote();
  return { status: "queued" };
}

let flushing = false;
async function flushQueue() {
  if (flushing || !pendingQueue.length) return;
  flushing = true;
  try {
    while (pendingQueue.length) {
      const op = pendingQueue[0];
      try {
        await API[op.method](op.ep, op.body);
      } catch (e) {
        setOnline(false);
        return; // try again on the next successful poll
      }
      pendingQueue.shift();
      saveQueue();
    }
    await loadSettings();
  } finally {
    flushing = false;
    updatePendingNote();
  }
}

function timeText(ms) {
  const d = new Date(ms);
  const sameDay = d.toDateString() === new Date().toDateString();
  return (sameDay ? "" : d.toLocaleDateString() + " ") + d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

function setOnline(on) {
  if (serverOnline === on) return;
  serverOnline = on;
  document.body.classList.toggle("offline", !on);
  const badge = document.getElementById("scan-status");
  if (!on) badge.textContent = "Offline";
  const state = document.getElementById("server-state");
  if (state) state.textContent = on ? "Server Online" : "Server Unreachable";
  updateOfflineBanner();
}

function updateOfflineBanner() {
  const banner = document.getElementById("offline-banner");
  if (!banner) return;
  banner.hidden = serverOnline !== false;
  const when = lastUpdated ? ` Showing devices as of ${timeText(lastUpdated)}.` : "";
  document.getElementById("offline-text").textContent =
    `Can't reach Wemo Ops Server.${when} Switches work again when it's back.`;
  updatePendingNote();
}

function updatePendingNote() {
  const note = document.getElementById("pending-note");
  if (!note) return;
  const n = pendingQueue.length;
  note.hidden = n === 0;
  note.textContent = n === 1
    ? "1 change is waiting to be sent to the server."
    : `${n} changes are waiting to be sent to the server.`;
}

// Device names and schedule fields come from the network: escape them before
// they go into HTML so a device renamed to HTML can't run script here.
function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

let cachedDevices = [];
let cachedSchedules = [];
let currentSettings = { subnets: [] };

// Insight plugs (GitHub issue 27)
function powerText(d) {
  return `${d.power_w.toFixed(1)} W now · ${d.today_kwh.toFixed(2)} kWh today`;
}

// --- DASHBOARD LOGIC ---
async function updateDashboard() {
  try {
    renderDevices(await API.get("devices"));
    saveCache();
  } catch (e) {
    console.log("Poll error", e);
    setOnline(false);
  }
}

function renderDevices(data) {
  {
    const list = document.getElementById("device-list");
    const sel = document.getElementById("s-dev");

    if (data.length === 0 && list.children.length > 1) {
      list.innerHTML =
        '<div style="text-align:center; padding:40px; opacity:0.6; grid-column:1/-1;">No devices found.</div>';
      return;
    }

    const names = (list) => list.map((d) => d.name).sort().join("\n");
    if (names(data) !== names(cachedDevices)) {
      list.innerHTML = "";
      sel.innerHTML = "";
      data
        .sort((a, b) => a.name.localeCompare(b.name))
        .forEach((d) => {
          sel.add(new Option(d.name, d.name));
          let div = document.createElement("div");
          div.className = "card";
          div.id = "card-" + d.name.replace(/\s+/g, "-");
          const key = escapeHtml(d.name.replace(/\s+/g, "-"));
          const name = escapeHtml(d.name);
          
          let dimmerControls = "";
          if (d.type === "dimmer") {
              dimmerControls = `
                <div style="margin-top:15px; display:flex; align-items:center; gap:10px;">
                    <span style="font-size:0.8rem;">💡</span>
                    <input type="range" min="0" max="100" value="${Number(d.state)}" 
                           class="slider" data-name="${name}"
                           onchange="setBrightness(this.dataset.name, this.value)"
                           oninput="this.nextElementSibling.innerText = this.value + '%'">
                    <span id="lbl-${key}" style="font-size:0.8rem; width:35px; text-align:right;">${Number(d.state)}%</span>
                </div>
              `;
          }

          div.innerHTML = `
                <div class="flex">
                    <div>
                        <div style="font-weight:bold; font-size:1.1rem;">${name}</div>
                        <div style="font-size:0.8rem; color:var(--subtext);">${escapeHtml(d.ip)}</div>
                        ${d.power_w != null ? `<div id="pw-${key}" style="font-size:0.85rem; margin-top:4px;">${escapeHtml(powerText(d))}</div>` : ""}
                    </div>
                    <button id="btn-${key}" class="btn btn-toggle ${d.state > 0 ? "on" : ""}" data-name="${name}" onclick="toggle(this.dataset.name)">
                        ${d.state > 0 ? "ON" : "OFF"}
                    </button>
                </div>
                ${dimmerControls}
          `;
          list.appendChild(div);
        });
    } else {
      // Diff Update
      data.forEach((d) => {
        const btn = document.getElementById("btn-" + d.name.replace(/\s+/g, "-"));
        if (btn) {
          const isOn = d.state > 0;
          if (btn.classList.contains("on") !== isOn) {
            btn.className = `btn btn-toggle ${isOn ? "on" : ""}`;
            btn.innerText = isOn ? "ON" : "OFF";
          }
        }
        if (d.power_w != null) {
          const pw = document.getElementById("pw-" + d.name.replace(/\s+/g, "-"));
          if (pw) pw.innerText = powerText(d);
        }
        // Update slider value if it exists and user isn't currently dragging it (hard to detect, so standard sync)
        if (d.type === "dimmer") {
             const lbl = document.getElementById("lbl-" + d.name.replace(/\s+/g, "-"));
             if (lbl && !document.activeElement.type === "range") {
                 lbl.innerText = d.state + "%";
             }
        }
      });
    }
    cachedDevices = data;
  }
}

async function toggle(n) {
  if (serverOnline === false) return;
  const btn = document.getElementById("btn-" + n.replace(/\s+/g, "-"));
  const wasOn = btn && btn.classList.contains("on");
  const show = (on) => {
    if (!btn) return;
    btn.className = `btn btn-toggle ${on ? "on" : ""}`;
    btn.innerText = on ? "ON" : "OFF";
  };
  show(!wasOn);
  try {
    await API.post("toggle/" + encodeURIComponent(n));
  } catch (e) {
    show(wasOn); // the tap didn't reach the server: don't pretend it did
    setOnline(false);
    return;
  }
  setTimeout(updateDashboard, 500);
}

// [NEW] Brightness Function
async function setBrightness(name, val) {
  if (serverOnline === false) return;
  try {
    await API.post("brightness/" + encodeURIComponent(name), { level: val });
  } catch (e) {
    setOnline(false);
  }
}

// --- SCHEDULE LOGIC ---
async function updateSchedules() {
  try {
    renderSchedules(await API.get("schedules"));
    saveCache();
  } catch (e) {
    setOnline(false);
  }
}

// The server's list, with changes still waiting to be sent applied on top.
function withPending(list) {
  let out = list.slice();
  pendingQueue.forEach((op) => {
    if (op.kind === "add-schedule") out.push({ ...op.body, id: op.localId, pending: true });
    if (op.kind === "del-schedule") out = out.filter((s) => String(s.id) !== String(op.id));
  });
  return out;
}

let renderedSchedules = "";
function renderSchedules(data) {
  cachedSchedules = data;
  const shown = withPending(data);
  const key = JSON.stringify(shown);
  if (key === renderedSchedules) return;
  renderedSchedules = key;

  const list = document.getElementById("sched-list");
  list.innerHTML = "";
  if (shown.length === 0)
    list.innerHTML =
      '<div style="opacity:0.6; text-align:center; padding:20px;">No active rules.</div>';

  shown.forEach((s) => {
    let div = document.createElement("div");
    div.className = "card flex" + (s.pending ? " pending" : "");
    div.innerHTML = `
                      <div>
                          <div style="font-weight:bold; color:var(--accent);">${escapeHtml(s.action)} ${escapeHtml(s.device)}</div>
                          <div style="font-size:0.9rem; color:var(--subtext);">${escapeHtml(s.type)} ${escapeHtml(s.value)}</div>
                          ${s.pending ? '<div class="pending-label">Waiting to sync</div>' : ""}
                      </div>
                      <button class="btn btn-danger" style="padding:8px 12px;" data-id="${escapeHtml(s.id)}" onclick="delSched(this.dataset.id)">🗑️</button>`;
    list.appendChild(div);
  });
}

async function addSchedule() {
  const body = {
    device: document.getElementById("s-dev").value,
    action: document.getElementById("s-action").value,
    type: document.getElementById("s-type").value,
    value: document.getElementById("s-val").value,
    days: [0, 1, 2, 3, 4, 5, 6],
  };
  const r = await sendOrQueue({ kind: "add-schedule", method: "post", ep: "schedules", body, localId: "local-" + Date.now() });
  if (r.status === "queued") {
    renderSchedules(cachedSchedules || []);
    alert("Server unreachable. The schedule is saved on this phone and will be added when the server is back.");
  } else {
    updateSchedules();
    alert("Schedule Added");
  }
}

async function delSched(id) {
  if (!confirm("Delete this rule?")) return;
  // A schedule that never reached the server: just drop it from the queue.
  const local = pendingQueue.findIndex((op) => op.kind === "add-schedule" && op.localId === id);
  if (local >= 0) {
    pendingQueue.splice(local, 1);
    saveQueue();
    updatePendingNote();
    renderSchedules(cachedSchedules || []);
    return;
  }
  const r = await sendOrQueue({ kind: "del-schedule", method: "del", ep: "schedules?id=" + encodeURIComponent(id), id });
  if (r.status === "queued") renderSchedules(cachedSchedules || []);
  else updateSchedules();
}

// --- SUBNET MANAGER LOGIC ---
async function loadSettings() {
  let s;
  try {
    s = await API.get("settings");
  } catch (e) {
    setOnline(false);
    return;
  }
  currentSettings = s;
  applyPendingSettings();
  renderSettings();
  saveCache();
}

// Setting changes still waiting to be sent win over what the server last said.
function applyPendingSettings() {
  pendingQueue.forEach((op) => {
    if (op.kind === "settings") Object.assign(currentSettings, op.body);
  });
}

function saveSettings(update) {
  return sendOrQueue({ kind: "settings", method: "post", ep: "settings", body: update });
}

function renderSettings() {
  if (!currentSettings.subnets) currentSettings.subnets = [];
  renderSubnetList();
  const pfs = document.getElementById("periodic-full-scan");
  if (pfs) pfs.checked = !!currentSettings.periodic_full_scan;
  const sdc = document.getElementById("sync-device-clocks");
  if (sdc) sdc.checked = !!currentSettings.sync_device_clocks;
}

async function toggleClockSync() {
  const on = document.getElementById("sync-device-clocks").checked;
  currentSettings.sync_device_clocks = on;
  await saveSettings({ sync_device_clocks: on });
}

async function syncClocksNow() {
  const lbl = document.getElementById("clock-sync-status");
  if (serverOnline === false) {
    lbl.textContent = "Server unreachable. Try again when it's back.";
    return;
  }
  lbl.textContent = "Syncing...";
  try {
    const r = await API.post("sync_clocks", {});
    if (!r || r.status !== "ok") lbl.textContent = "Sync failed";
    else if (!r.synced.length && !r.failed.length)
      lbl.textContent = "No Wemo devices found. Make sure they are on this network, then press Scan.";
    else
      lbl.textContent = `Synced ${r.synced.length} device(s)` + (r.failed.length ? `, failed: ${r.failed.join(", ")}` : "");
  } catch (e) { lbl.textContent = "Sync failed"; }
}

async function togglePeriodicFullScan() {
  const on = document.getElementById("periodic-full-scan").checked;
  currentSettings.periodic_full_scan = on;
  await saveSettings({ periodic_full_scan: on });
}

function renderSubnetList() {
  const sel = document.getElementById("subnet-select");
  sel.innerHTML = '<option value="">-- Select Subnet --</option>';
  // Same list as the desktop app: auto-detected connected networks + saved subnets
  const connected = (currentSettings.connected_subnets || []).filter(
    (s) => !currentSettings.subnets.includes(s)
  );
  if (connected.length) {
    const g = document.createElement("optgroup");
    g.label = "Connected (auto-detected)";
    connected.forEach((sub) => g.appendChild(new Option(sub, sub)));
    sel.appendChild(g);
  }
  const saved = document.createElement("optgroup");
  saved.label = "Saved";
  currentSettings.subnets.forEach((sub) => saved.appendChild(new Option(sub, sub)));
  sel.appendChild(saved);
}

function selectSubnet() {
  const sel = document.getElementById("subnet-select");
  if (sel.value) {
    document.getElementById("subnet-input").value = sel.value;
  }
}

async function saveSubnet() {
  const val = document.getElementById("subnet-input").value.trim();
  if (!val) return;

  if (!currentSettings.subnets.includes(val)) {
    currentSettings.subnets.push(val);
    await saveSettings({ subnets: currentSettings.subnets });
    renderSubnetList();
    document.getElementById("subnet-select").value = val;
    alert("Subnet Saved");
  } else {
    alert("Subnet already in list");
  }
}

async function deleteSubnet() {
  const sel = document.getElementById("subnet-select");
  const val = sel.value;

  if (!val) {
    alert("Please select a subnet from the dropdown to delete.");
    return;
  }
  if (!currentSettings.subnets.includes(val)) {
    alert("This network is auto-detected from the server's connections and is always scanned at startup and on Scan. Only saved subnets can be deleted.");
    return;
  }

  if (confirm("Delete saved subnet: " + val + "?")) {
    currentSettings.subnets = currentSettings.subnets.filter((s) => s !== val);
    await saveSettings({ subnets: currentSettings.subnets });
    renderSubnetList();
    document.getElementById("subnet-input").value = "";
  }
}

function triggerScan() {
  if (serverOnline === false) {
    alert("Can't reach Wemo Ops Server, so it can't scan. Try again when it's back.");
    return;
  }
  API.post("scan").catch(() => setOnline(false));
  alert("Scanning Network...");
}

// --- POLLING LOOP ---
async function poller() {
  let s;
  try {
    s = await API.get("status");
  } catch (e) {
    setOnline(false);
    return;
  }
  const wasOffline = serverOnline === false;
  setOnline(true);
  document.getElementById("scan-status").innerText = s.scan_status;
  if (pendingQueue.length) await flushQueue();
  else if (wasOffline) await loadSettings();
  await updateDashboard();
  await updateSchedules();
}

// Show what the phone saw last time straight away, then refresh from the server.
(function showCached() {
  const c = loadStored(CACHE_KEY, null);
  if (!c) return;
  lastUpdated = c.at || null;
  if (c.settings) {
    currentSettings = c.settings;
    if (!currentSettings.subnets) currentSettings.subnets = [];
    applyPendingSettings();
    renderSettings();
  }
  if (Array.isArray(c.devices) && c.devices.length) renderDevices(c.devices);
  if (Array.isArray(c.schedules)) renderSchedules(c.schedules);
})();
updatePendingNote();

loadSettings();
poller();
setInterval(poller, 2000);
