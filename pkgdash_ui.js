/* PkgDash v1.3.0 – Erweiterungen (wird von pkgdash.py ausgeliefert) */
(function () {
"use strict";
const $ = id => document.getElementById(id);
const post = (path, body) => api(path, {method: "POST",
  headers: {"Content-Type": "application/json"}, body: JSON.stringify(body || {})});
const silentPost = (path, body) => fetch(path, {method: "POST",
  headers: {"Content-Type": "application/json"}, body: JSON.stringify(body || {})}).catch(() => {});

const style = document.createElement("style");
style.textContent = `
.bell-btn{position:relative;background:none;border:0;font-size:1.2rem;cursor:pointer;color:var(--text)}
.bell-badge{position:absolute;top:-4px;right:-6px;background:var(--danger);color:#fff;
 border-radius:99px;font-size:.65rem;padding:1px 5px}
.progress{height:10px;background:var(--input);border:1px solid var(--border);
 border-radius:99px;overflow:hidden;margin:8px 0}
.progress>div{height:100%;background:var(--accent);width:0;transition:width .3s}
.chip{display:inline-block;padding:4px 10px;margin:2px;border:1px solid var(--border);
 border-radius:99px;cursor:pointer;font-size:.85rem;background:var(--input)}
.star{cursor:pointer;font-size:1.3rem;color:var(--muted)}
.star.on{color:#f59e0b}
.ampel{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:6px}
.ampel.gruen{background:var(--ok)} .ampel.rot{background:var(--danger)}
#palette{position:fixed;inset:0;background:rgba(0,0,0,.55);z-index:99;display:none}
#palette .box{background:var(--card);color:var(--text);max-width:480px;margin:10vh auto;
 border-radius:12px;padding:14px}
#palette input{width:100%;padding:10px;border-radius:8px;border:1px solid var(--border);
 background:var(--input);color:var(--text);box-sizing:border-box}
#palette .item{padding:9px 10px;border-radius:8px;cursor:pointer}
#palette .item:hover,#palette .item.sel{background:var(--input)}
.ed-wrap{display:flex;border:1px solid var(--border);border-radius:8px;overflow:hidden;background:var(--input)}
.ed-lines{padding:10px 6px;text-align:right;color:var(--muted);font:12px/1.5 monospace;
 user-select:none;overflow:hidden;min-width:38px}
.ed-main{position:relative;flex:1;min-height:260px}
.ed-main pre,.ed-main textarea{position:absolute;inset:0;margin:0;padding:10px;
 font:12px/1.5 monospace;white-space:pre;overflow:auto;box-sizing:border-box}
.ed-main textarea{background:transparent;color:transparent;caret-color:var(--text);
 border:0;resize:none;z-index:2}
.ed-main pre{z-index:1;color:var(--text)}
.tok-k{color:#c084fc}.tok-s{color:#4ade80}.tok-c{color:#94a3b8;font-style:italic}
.tok-n{color:#fbbf24}.tok-t{color:#60a5fa}
table.db{border-collapse:collapse;font-size:.82rem;display:block;overflow:auto;max-height:320px}
table.db td,table.db th{border:1px solid var(--border);padding:4px 8px;white-space:nowrap}
.qr-img{width:180px;height:180px;background:#fff;border-radius:8px}
`;
document.head.appendChild(style);

function card(pageId, title, html, before) {
  const page = $(pageId);
  if (!page) return null;
  const div = document.createElement("div");
  div.className = "card";
  div.innerHTML = "<h2>" + esc(title) + "</h2>" + html;
  if (before && page.firstChild) page.insertBefore(div, page.firstChild);
  else page.appendChild(div);
  return div;
}
function gotoPage(name) {
  const btn = document.querySelector('nav button[data-page="' + name + '"]');
  if (btn) btn.click();
}
let ROLE = "admin", USER = "key";

/* ---------- Kopfzeile: Glocke, Benutzer, Abmelden ---------- */
async function initHeader() {
  const header = document.querySelector("header");
  const bell = document.createElement("button");
  bell.className = "bell-btn"; bell.title = "Ereignisse";
  bell.innerHTML = "🔔<span class='bell-badge hidden' id='bell-badge'>0</span>";
  bell.onclick = () => { gotoPage("home"); loadEvents(); };
  header.appendChild(bell);
  const who = document.createElement("span");
  who.id = "whoami"; who.style.cssText = "font-size:.8rem;color:var(--muted)";
  header.appendChild(who);
  const out = document.createElement("button");
  out.className = "btn btn-sm btn-outline"; out.textContent = "Abmelden";
  out.onclick = async () => { await silentPost("/api/logout", {}); location.reload(); };
  header.appendChild(out);
  try {
    const s = await api("/api/f/settings");
    ROLE = s.role || "admin"; USER = s.user || "key";
    who.textContent = USER === "key" ? "Schlüssel-Login (Admin)"
      : USER + " (" + (ROLE === "admin" ? "Admin" : "Nur Lesen") + ")";
    if (ROLE === "readonly") {
      const note = document.createElement("div");
      note.className = "warn-box";
      note.textContent = "Nur-Lesen-Modus: Änderungen sind deaktiviert.";
      $("main").prepend(note);
    }
  } catch (e) { /* ignore */ }
  refreshBell();
  setInterval(refreshBell, 60000);
}
async function refreshBell() {
  try {
    const d = await api("/api/f/events");
    const badge = $("bell-badge");
    if (badge) {
      badge.textContent = d.unread;
      badge.classList.toggle("hidden", !d.unread);
    }
  } catch (e) { /* ignore */ }
}

/* ---------- Übersicht: Ereignisse, Akku, Widgets ---------- */
async function loadEvents() {
  const box = $("events-list");
  if (!box) return;
  try {
    const d = await api("/api/f/events");
    box.innerHTML = "";
    (d.events || []).slice(0, 30).forEach(ev => {
      const li = document.createElement("li");
      li.className = "pkg-item";
      li.innerHTML = "<span class='pkg-name'>" + (ev.read ? "" : "● ") +
        esc(ev.title) + "</span><span class='pkg-ver'>" + esc(ev.time) + "</span>";
      if (ev.body) li.title = ev.body;
      box.appendChild(li);
    });
    if (!(d.events || []).length)
      box.innerHTML = "<li class='pkg-item'>Keine Ereignisse</li>";
  } catch (e) { /* ignore */ }
  refreshBell();
}

function batteryChart(history) {
  if (!history || history.length < 2)
    return "<p style='color:var(--muted);font-size:.85rem'>Noch zu wenig Daten " +
      "(wird alle 60 s aufgezeichnet, Termux:API nötig).</p>";
  const w = 320, h = 90, pts = history.slice(-120);
  const coords = pts.map((p, i) => {
    const x = (i / (pts.length - 1)) * w;
    const y = h - (Math.max(0, Math.min(100, p.percentage || 0)) / 100) * h;
    return x.toFixed(1) + "," + y.toFixed(1);
  }).join(" ");
  return "<svg viewBox='0 0 " + w + " " + h + "' style='width:100%;height:90px'>" +
    "<polyline fill='none' stroke='var(--accent)' stroke-width='2' points='" +
    coords + "'/></svg>";
}

async function loadBattery() {
  const box = $("battery-box");
  if (!box) return;
  try {
    const d = await api("/api/f/battery");
    if (!d.available) {
      box.innerHTML = "<p style='font-size:.85rem;color:var(--muted)'>" +
        esc(d.hint || "") + "</p>";
      return;
    }
    const cur = d.current || {};
    box.innerHTML = "<p><strong>" + esc(cur.percentage ?? "–") + " %</strong> " +
      esc(cur.status || "") +
      (cur.temperature != null ? " · " + esc(cur.temperature) + " °C" : "") +
      " · Warnschwelle " + esc(d.warn_percent) + " %</p>" +
      batteryChart(d.history);
  } catch (e) { /* ignore */ }
}

async function loadDashboardWidgets() {
  const box = $("dash-cards");
  if (!box) return;
  try {
    const [d, s] = await Promise.all([api("/api/dashboard"), api("/api/f/settings")]);
    const values = {
      version: "v" + d.version,
      manager: (d.managers || []).join(", ") || "–",
      installed: d.installed_count ?? "–",
      updates: d.updates_count ?? "–",
      ram: d.system?.ram?.available_mb != null ? d.system.ram.available_mb + " MB" : "–",
      disk: d.system?.disk_home?.free_mb != null ? Math.round(d.system.disk_home.free_mb) + " MB" : "–",
      battery: d.system?.battery?.percentage != null ? d.system.battery.percentage + " %"
        : (d.system?.battery?.status || "–"),
      uptime: d.system?.uptime || "–",
      services: d.services_running + " / " + d.services_total,
      backups: d.backups_count,
      events: d.events_unread ?? 0,
    };
    box.innerHTML = "";
    (s.widgets || []).filter(w => w.visible).forEach(w => {
      const div = document.createElement("div");
      div.className = "kat-tile";
      const a = document.createElement("div"); a.className = "ks"; a.textContent = w.label;
      const b = document.createElement("div"); b.className = "kn";
      b.textContent = String(values[w.id] ?? "–");
      div.append(a, b); box.appendChild(div);
    });
    renderWidgetConfig(s.widgets || []);
  } catch (e) { /* ignore */ }
}

function renderWidgetConfig(widgets) {
  const box = $("widget-config");
  if (!box) return;
  box.innerHTML = "";
  widgets.forEach((w, i) => {
    const row = document.createElement("div");
    row.className = "row";
    row.innerHTML = "<label style='flex:1;font-size:.9rem'><input type='checkbox' " +
      (w.visible ? "checked" : "") + "> " + esc(w.label) + "</label>" +
      "<button class='btn btn-sm btn-outline' data-dir='-1'>↑</button>" +
      "<button class='btn btn-sm btn-outline' data-dir='1'>↓</button>";
    row.querySelector("input").onchange = async ev => {
      widgets[i].visible = ev.target.checked;
      await saveWidgets(widgets);
    };
    row.querySelectorAll("button").forEach(btn => btn.onclick = async () => {
      const j = i + Number(btn.dataset.dir);
      if (j < 0 || j >= widgets.length) return;
      [widgets[i], widgets[j]] = [widgets[j], widgets[i]];
      await saveWidgets(widgets);
    });
    box.appendChild(row);
  });
}
async function saveWidgets(widgets) {
  await post("/api/f/settings", {widgets: widgets.map(w => ({id: w.id, visible: w.visible}))});
  loadDashboardWidgets();
}

function initHome() {
  card("page-home", "Ereignisse",
    "<ul class='pkg-list' id='events-list'></ul>" +
    "<div class='row'><button class='btn btn-sm btn-outline' id='events-read'>Alle gelesen</button></div>");
  card("page-home", "Akku-Verlauf", "<div id='battery-box'>Lade…</div>" +
    "<button class='btn btn-sm btn-outline' id='battery-refresh'>Aktualisieren</button>");
  card("page-home", "Widgets anpassen",
    "<p style='font-size:.85rem;color:var(--muted)'>Karten der Übersicht ein-/ausblenden und sortieren.</p>" +
    "<div id='widget-config'></div>");
  $("events-read").onclick = async () => { await post("/api/f/events/read", {}); loadEvents(); };
  $("battery-refresh").onclick = loadBattery;
  const refresh = $("dash-refresh");
  if (refresh) refresh.onclick = () => { loadDashboardWidgets(); loadEvents(); loadBattery(); };
  loadEvents(); loadBattery(); loadDashboardWidgets();
}

/* ---------- Pakete: Updates, Sets, Verlauf ---------- */
async function runWithProgress(items, action, mgr, barEl, msgEl) {
  let ok = 0; const failed = [];
  for (let i = 0; i < items.length; i++) {
    const name = items[i];
    showMsg(msgEl, (action === "update" ? "Aktualisiere " : "Installiere ") +
      name + " (" + (i + 1) + "/" + items.length + ")…");
    try {
      const r = await post("/api/pkg/action", {mgr: mgr, name: name, action: action});
      if (r.ok) ok++; else failed.push(name);
    } catch (e) { failed.push(name); }
    if (barEl) barEl.style.width = Math.round(((i + 1) / items.length) * 100) + "%";
  }
  showMsg(msgEl, ok + "/" + items.length + " erfolgreich" +
    (failed.length ? "\nÜbersprungen/fehlgeschlagen: " + failed.join(", ") : ""),
    failed.length ? "error" : "ok");
  return {ok, failed};
}

async function loadUpdates() {
  const mgr = $("upd-mgr").value;
  const list = $("upd-list"), msg = $("upd-msg");
  showMsg(msg, "Prüfe veraltete Pakete…");
  try {
    const d = await api("/api/pkg/outdated?mgr=" + encodeURIComponent(mgr));
    const pkgs = (d.packages || []).map(p => p.name).filter(Boolean);
    list.innerHTML = "";
    pkgs.forEach(name => {
      const li = document.createElement("li");
      li.className = "pkg-item";
      li.innerHTML = "<span class='pkg-name'>" + esc(name) + "</span>" +
        "<button class='btn btn-sm'>Aktualisieren</button>";
      li.querySelector("button").onclick = () =>
        runWithProgress([name], "update", mgr, $("upd-bar"), msg).then(loadHistory);
      list.appendChild(li);
    });
    showMsg(msg, d.error || (pkgs.length + " Updates verfügbar"),
      d.error ? "error" : "ok");
    $("upd-all").onclick = async () => {
      if (!pkgs.length) return;
      if (!confirm(pkgs.length + " Pakete aktualisieren?")) return;
      await runWithProgress(pkgs, "update", mgr, $("upd-bar"), msg);
      loadHistory(); loadUpdates();
    };
  } catch (e) { showMsg(msg, e.message, "error"); }
}

async function loadSets() {
  const box = $("sets-list");
  if (!box) return;
  try {
    const d = await api("/api/f/sets");
    box.innerHTML = "";
    (d.sets || []).forEach(s => {
      const li = document.createElement("li");
      li.className = "pkg-item";
      li.innerHTML = "<span class='pkg-name'>" + esc(s.name) +
        " <span class='pkg-ver'>" + esc((s.packages || []).join(", ")) + "</span></span>" +
        "<span><button class='btn btn-sm'>Installieren</button>" +
        (s.custom ? " <button class='btn btn-sm btn-danger'>Löschen</button>" : "") + "</span>";
      const btns = li.querySelectorAll("button");
      btns[0].onclick = async () => {
        if (!confirm("Set „" + s.name + "“ installieren?\n" + (s.packages || []).join(", "))) return;
        await runWithProgress(s.packages || [], "install", s.mgr || "pkg",
          $("sets-bar"), $("sets-msg"));
        loadHistory();
      };
      if (s.custom) btns[1].onclick = async () => {
        if (!confirm("Set „" + s.name + "“ löschen?")) return;
        await post("/api/f/sets/delete", {name: s.name}); loadSets();
      };
      box.appendChild(li);
    });
  } catch (e) { /* ignore */ }
}

async function loadHistory() {
  const box = $("history-list");
  if (!box) return;
  try {
    const d = await api("/api/f/history");
    const labels = {install: "Installiert", remove: "Entfernt", update: "Aktualisiert"};
    box.innerHTML = "";
    (d.history || []).slice(0, 50).forEach(h => {
      const li = document.createElement("li");
      li.className = "pkg-item";
      li.innerHTML = "<span class='pkg-name'>" + (h.ok ? "✓" : "✗") + " " +
        esc(labels[h.action] || h.action) + ": " + esc(h.name) +
        " <span class='pkg-ver'>(" + esc(h.mgr) + ")</span></span>" +
        "<span class='pkg-ver'>" + esc(h.time) + "</span>";
      box.appendChild(li);
    });
    if (!(d.history || []).length)
      box.innerHTML = "<li class='pkg-item'>Noch keine Aktionen</li>";
  } catch (e) { /* ignore */ }
}

async function initPackages() {
  card("page-packages", "Update-Übersicht",
    "<div class='row'><select id='upd-mgr' style='flex:1'></select>" +
    "<button class='btn btn-sm' id='upd-check'>Prüfen</button>" +
    "<button class='btn btn-sm btn-outline' id='upd-all'>Alle aktualisieren</button></div>" +
    "<div class='progress'><div id='upd-bar'></div></div>" +
    "<div id='upd-msg'></div><ul class='pkg-list' id='upd-list'></ul>");
  card("page-packages", "Paket-Sets",
    "<ul class='pkg-list' id='sets-list'></ul>" +
    "<div class='progress'><div id='sets-bar'></div></div><div id='sets-msg'></div>" +
    "<h3 style='margin-top:12px'>Eigenes Set</h3>" +
    "<input type='text' id='set-name' placeholder='Name des Sets'>" +
    "<input type='text' id='set-pkgs' placeholder='Pakete, kommagetrennt (z. B. git, curl, vim)'>" +
    "<div class='row'><button class='btn btn-sm' id='set-create'>Set speichern</button></div>");
  card("page-packages", "Installations-Verlauf",
    "<ul class='pkg-list' id='history-list'></ul>" +
    "<button class='btn btn-sm btn-outline' id='history-refresh'>Aktualisieren</button>");
  try {
    const d = await api("/api/managers");
    const sel = $("upd-mgr");
    (d.managers || []).forEach(m => {
      const o = document.createElement("option"); o.value = m; o.textContent = m;
      sel.appendChild(o);
    });
  } catch (e) { /* ignore */ }
  $("upd-check").onclick = loadUpdates;
  $("set-create").onclick = async () => {
    const pkgs = $("set-pkgs").value.split(",").map(x => x.trim()).filter(Boolean);
    const r = await post("/api/f/sets/save",
      {name: $("set-name").value, mgr: $("upd-mgr").value || "pkg", packages: pkgs});
    showMsg($("sets-msg"), r.message || "", r.ok ? "ok" : "error");
    if (r.ok) loadSets();
  };
  $("history-refresh").onclick = loadHistory;
  loadSets(); loadHistory();
}

/* ---------- Katalog: Empfehlungen, zuletzt angesehen, Bewertung, Bild ---------- */
async function loadKatalogExtras() {
  const box = $("kat-extras");
  if (!box) return;
  try {
    const d = await api("/api/f/katalog-extras");
    let html = "";
    if ((d.empfohlen || []).length) {
      html += "<p style='font-size:.85rem;color:var(--muted)'>Empfehlungen</p>" +
        d.empfohlen.map(n => "<span class='chip' data-pkg='" + esc(n) + "'>" +
          esc(n) + (d.ratings[n] ? " " + "★".repeat(d.ratings[n]) : "") + "</span>").join("");
    }
    if ((d.recent || []).length) {
      html += "<p style='font-size:.85rem;color:var(--muted);margin-top:8px'>Zuletzt angesehen</p>" +
        d.recent.map(n => "<span class='chip' data-pkg='" + esc(n) + "'>" + esc(n) + "</span>").join("");
    }
    box.innerHTML = html || "<p style='font-size:.85rem;color:var(--muted)'>Keine Empfehlungen hinterlegt.</p>";
    box.querySelectorAll("[data-pkg]").forEach(chip =>
      chip.onclick = () => { if (window.katOpen) katOpen(chip.dataset.pkg); });
  } catch (e) { /* ignore */ }
}

window.katExtras = async function (p) {
  silentPost("/api/f/recent", {name: p.name});
  let box = $("kat-d-extras");
  if (!box) {
    box = document.createElement("div");
    box.id = "kat-d-extras";
    const detail = $("kat-detail");
    if (detail) detail.appendChild(box);
  }
  let rating = 0;
  try {
    const d = await api("/api/f/katalog-extras");
    rating = d.ratings[p.name] || 0;
  } catch (e) { /* ignore */ }
  box.innerHTML =
    (p.image ? "<img class='qr-img' style='width:100%;height:auto;max-height:240px;object-fit:contain' " +
      "src='/api/f/katalog-image?name=" + encodeURIComponent(p.name) + "' alt='Screenshot'>" : "") +
    "<p style='margin-top:8px;font-size:.9rem'>Meine Bewertung: " +
    [1, 2, 3, 4, 5].map(i =>
      "<span class='star" + (i <= rating ? " on" : "") + "' data-stars='" + i + "'>★</span>").join("") +
    " <span class='chip' data-stars='0'>zurücksetzen</span></p>";
  box.querySelectorAll("[data-stars]").forEach(el => el.onclick = async () => {
    await post("/api/f/rating", {name: p.name, stars: Number(el.dataset.stars)});
    window.katExtras(p); loadKatalogExtras();
  });
  loadKatalogExtras();
};

function initKatalog() {
  card("page-katalog", "Empfehlungen & zuletzt angesehen",
    "<div id='kat-extras'>Lade…</div>", true);
  loadKatalogExtras();
}

/* ---------- System: Speicher, Prozesse live, Netzwerk, Handy ---------- */
async function loadStorage() {
  const box = $("storage-box"), msg = $("storage-msg");
  showMsg(msg, "Analysiere Speicher…");
  try {
    const d = await api("/api/f/storage");
    let html = "<h3>Größte Pakete</h3><ul class='pkg-list'>" +
      (d.largest_packages || []).slice(0, 10).map(p =>
        "<li class='pkg-item'><span class='pkg-name'>" + esc(p.name) +
        "</span><span class='pkg-ver'>" + (p.size_mb ?? "?") + " MB</span></li>").join("") +
      "</ul><h3>Größte Ordner (Home)</h3><ul class='pkg-list'>" +
      (d.largest_dirs || []).slice(0, 10).map(x =>
        "<li class='pkg-item'><span class='pkg-name'>" + esc(x.name) +
        "</span><span class='pkg-ver'>" + x.size_mb + " MB</span></li>").join("") +
      "</ul><h3>Cache</h3><ul class='pkg-list'>" +
      (d.caches || []).map(c =>
        "<li class='pkg-item'><span class='pkg-name'>" + esc(c.path) +
        "</span><span class='pkg-ver'>" + c.size_mb + " MB</span></li>").join("") +
      "</ul>";
    box.innerHTML = html;
    showMsg(msg, "", "ok");
  } catch (e) { showMsg(msg, e.message, "error"); }
}

let procTimer = null;
async function loadProcessesLive() {
  const box = $("proc-live-list"), sum = $("proc-live-sum");
  if (!box) return;
  try {
    const d = await api("/api/f/processes?q=" + encodeURIComponent($("proc-live-q").value || ""));
    sum.textContent = d.count + " Prozesse · CPU gesamt " + d.total_cpu +
      " % · RAM gesamt " + d.total_mem + " %";
    box.innerHTML = "";
    (d.processes || []).slice(0, 60).forEach(p => {
      const li = document.createElement("li");
      li.className = "pkg-item";
      li.innerHTML = "<span class='pkg-name'>" + p.pid + " " + esc(p.cmd) + "</span>" +
        "<span class='pkg-ver'>CPU " + esc(p.cpu) + " · RAM " + esc(p.mem) + "</span>" +
        (p.own && p.pid >= 100
          ? "<button class='btn btn-sm btn-danger'>Beenden</button>" : "");
      const btn = li.querySelector("button");
      if (btn) btn.onclick = async () => {
        if (!confirm("PID " + p.pid + " beenden?")) return;
        const r = await post("/api/system/kill", {pid: p.pid});
        alert(r.message); loadProcessesLive();
      };
      box.appendChild(li);
    });
  } catch (e) { /* ignore */ }
}

async function loadNetwork() {
  const box = $("network-box");
  showMsg($("network-msg"), "Lade Netzwerk-Info…");
  try {
    const d = await api("/api/f/network");
    let html = "<p><strong>Hostname:</strong> " + esc(d.hostname) + "<br>" +
      "<strong>IP:</strong> " + esc((d.ips || []).join(", ")) + "</p>";
    if (d.wifi) {
      html += "<p><strong>WLAN:</strong> " + esc(d.wifi.ssid || d.wifi.raw || "") +
        (d.wifi.ip ? " · " + esc(d.wifi.ip) : "") +
        (d.wifi.link_speed_mbps ? " · " + esc(d.wifi.link_speed_mbps) + " Mbit/s" : "") + "</p>";
    } else if (d.wifi_hint) {
      html += "<p style='color:var(--muted);font-size:.85rem'>" + esc(d.wifi_hint) + "</p>";
    }
    html += "<h3>Offene Ports (LISTEN)</h3><p>" +
      ((d.ports || []).map(p => "<span class='chip'>" + p.port + "/" + esc(p.proto) + "</span>").join("") ||
       "keine") + "</p>";
    box.innerHTML = html;
    showMsg($("network-msg"), "", "ok");
  } catch (e) { showMsg($("network-msg"), e.message, "error"); }
}

async function loadHandy() {
  const box = $("handy-box");
  try {
    const d = await api("/api/f/termux-api");
    if (!d.available) {
      box.innerHTML = "<p style='font-size:.9rem;white-space:pre-wrap'>" + esc(d.hint) + "</p>";
      return;
    }
    box.innerHTML =
      "<div class='row'><button class='btn btn-sm' id='torch-on'>🔦 Taschenlampe an</button>" +
      "<button class='btn btn-sm btn-outline' id='torch-off'>aus</button>" +
      "<button class='btn btn-sm' id='vibrate'>📳 Vibrieren</button></div>" +
      "<input type='text' id='notify-text' placeholder='Text für Benachrichtigung ans Handy'>" +
      "<div class='row'><button class='btn btn-sm' id='notify-send'>Benachrichtigung senden</button></div>" +
      "<textarea id='clip-text' placeholder='Zwischenablage' style='min-height:70px'></textarea>" +
      "<div class='row'><button class='btn btn-sm btn-outline' id='clip-get'>Zwischenablage lesen</button>" +
      "<button class='btn btn-sm' id='clip-set'>Zwischenablage setzen</button></div>" +
      (d.tools["termux-speech-to-text"]
        ? "<div class='row'><button class='btn btn-sm' id='speech-btn'>🎤 Sprachbefehl</button></div>" +
          "<p style='font-size:.82rem;color:var(--muted)'>Beispiele: „Öffne Pakete“, " +
          "„Starte nginx“, „Stoppe sshd“, „Öffne Übersicht“.</p>"
        : "<p style='font-size:.82rem;color:var(--muted)'>Sprachsteuerung: termux-speech-to-text nicht gefunden.</p>") +
      "<div id='handy-msg'></div>";
    const msg = t => showMsg($("handy-msg"), t.message || t.output || "", t.ok ? "ok" : "error");
    $("torch-on").onclick = async () => msg(await post("/api/f/torch", {on: true}));
    $("torch-off").onclick = async () => msg(await post("/api/f/torch", {on: false}));
    $("vibrate").onclick = async () => msg(await post("/api/f/vibrate", {ms: 400}));
    $("notify-send").onclick = async () =>
      msg(await post("/api/f/notify", {title: "PkgDash", body: $("notify-text").value}));
    $("clip-get").onclick = async () => {
      const r = await api("/api/f/clipboard");
      if (r.ok) $("clip-text").value = r.text || ""; else msg(r);
    };
    $("clip-set").onclick = async () =>
      msg(await post("/api/f/clipboard", {text: $("clip-text").value}));
    const speech = $("speech-btn");
    if (speech) speech.onclick = async () => {
      showMsg($("handy-msg"), "Höre zu… bitte sprechen.");
      const r = await post("/api/f/speech", {});
      if (r.ok && r.text) interpretSpeech(r.text);
      else msg(r);
    };
  } catch (e) { /* ignore */ }
}

async function interpretSpeech(text) {
  const t = text.toLowerCase();
  showMsg($("handy-msg"), "Erkannt: „" + text + "“", "ok");
  const pages = {übersicht: "home", pakete: "packages", katalog: "katalog",
    terminal: "terminal", server: "server", system: "system",
    dateien: "files", backup: "backup", git: "git", auto: "auto",
    einstellungen: "settings"};
  const services = {nginx: "nginx", "php": "php-fpm", mariadb: "mariadb",
    datenbank: "mariadb", ssh: "sshd", sshd: "sshd"};
  for (const [word, sid] of Object.entries(services)) {
    if (t.includes(word) && (t.includes("start") || t.includes("stopp") || t.includes("stop"))) {
      const action = t.includes("start") ? "start" : "stop";
      const r = await post("/api/server/" + action, {id: sid});
      showMsg($("handy-msg"), "Erkannt: „" + text + "“\n" + (r.message || ""), r.ok ? "ok" : "error");
      return;
    }
  }
  for (const [word, page] of Object.entries(pages)) {
    if (t.includes(word)) { gotoPage(page); return; }
  }
  showMsg($("handy-msg"), "Erkannt: „" + text + "“ – kein Befehl verstanden.", "error");
}

function initSystem() {
  card("page-system", "Speicherfresser",
    "<div id='storage-box'></div><div id='storage-msg'></div>" +
    "<div class='row'><button class='btn btn-sm' id='storage-load'>Analysieren</button>" +
    "<button class='btn btn-sm btn-outline' id='cache-clear'>apt-Cache leeren</button></div>");
  card("page-system", "Prozesse (live)",
    "<div class='row'><input type='search' id='proc-live-q' placeholder='Filtern…' style='flex:1'>" +
    "<label style='font-size:.85rem'><input type='checkbox' id='proc-live-auto'> Live (3 s)</label>" +
    "<button class='btn btn-sm' id='proc-live-load'>Aktualisieren</button></div>" +
    "<p id='proc-live-sum' style='font-size:.85rem;color:var(--muted)'></p>" +
    "<ul class='pkg-list' id='proc-live-list'></ul>");
  card("page-system", "Netzwerk",
    "<div id='network-box'></div><div id='network-msg'></div>" +
    "<div class='row'><button class='btn btn-sm' id='network-load'>Aktualisieren</button>" +
    "<button class='btn btn-sm btn-outline' id='speedtest-btn'>Speedtest (Download)</button></div>");
  card("page-system", "Handy-Steuerung (Termux:API)", "<div id='handy-box'>Lade…</div>");
  $("storage-load").onclick = loadStorage;
  $("cache-clear").onclick = async () => {
    if (!confirm("Paket-Cache leeren?")) return;
    const mgrs = await api("/api/managers");
    const mgr = (mgrs.managers || []).includes("pkg") ? "pkg" : "apt";
    const r = await post("/api/pkg/cache", {mgr: mgr});
    showMsg($("storage-msg"), r.message || "", r.ok ? "ok" : "error");
    loadStorage();
  };
  $("proc-live-load").onclick = loadProcessesLive;
  $("proc-live-auto").onchange = ev => {
    if (procTimer) { clearInterval(procTimer); procTimer = null; }
    if (ev.target.checked) procTimer = setInterval(loadProcessesLive, 3000);
  };
  $("network-load").onclick = loadNetwork;
  $("speedtest-btn").onclick = async () => {
    showMsg($("network-msg"), "Speedtest läuft…");
    const r = await post("/api/f/speedtest", {});
    showMsg($("network-msg"), r.message || "", r.ok ? "ok" : "error");
  };
  loadProcessesLive(); loadNetwork(); loadHandy();
}

/* ---------- Server: Autostart, Webseiten, Datenbank ---------- */
async function loadAutostart() {
  const box = $("autostart-box");
  if (!box) return;
  try {
    const d = await api("/api/f/autostart");
    box.innerHTML = (d.services || []).map(s =>
      "<label style='display:block;font-size:.92rem;margin:4px 0'>" +
      "<input type='checkbox' class='autostart-svc' value='" + esc(s.id) + "'" +
      (s.autostart ? " checked" : "") + "> " +
      "<span class='ampel " + (s.running ? "gruen" : "rot") + "'></span>" +
      esc(s.label || s.id) + (s.running ? " (läuft)" : " (gestoppt)") + "</label>").join("") +
      "<label style='display:block;font-size:.92rem;margin:4px 0'>" +
      "<input type='checkbox' id='autostart-pkgdash'> PkgDash selbst</label>" +
      "<p style='font-size:.82rem;color:var(--muted)'>" + esc(d.hint) +
      (d.script_exists ? "<br>Skript vorhanden: " + esc(d.script_path) : "") + "</p>";
  } catch (e) { /* ignore */ }
}

async function loadWebsites() {
  const box = $("websites-list");
  if (!box) return;
  try {
    const d = await api("/api/f/websites");
    box.innerHTML = "";
    (d.websites || []).forEach(site => {
      const li = document.createElement("li");
      li.className = "pkg-item";
      li.innerHTML = "<span class='pkg-name'><span class='ampel " +
        (site.running ? "gruen" : "rot") + "'></span>" + esc(site.name) +
        " <span class='pkg-ver'>" + esc(site.url) + " · " + esc(site.folder) + "</span></span>" +
        "<span>" +
        (site.running
          ? "<button class='btn btn-sm btn-danger' data-a='stop'>Stopp</button>"
          : "<button class='btn btn-sm' data-a='start'>Start</button>") +
        " <button class='btn btn-sm btn-outline' data-a='qr'>QR</button>" +
        " <button class='btn btn-sm btn-outline' data-a='log'>Log</button>" +
        (site.https && !site.cert_exists
          ? " <button class='btn btn-sm btn-outline' data-a='cert'>Zertifikat</button>" : "") +
        " <button class='btn btn-sm btn-danger' data-a='delete'>Löschen</button></span>";
      li.querySelectorAll("button").forEach(btn => btn.onclick = async () => {
        const a = btn.dataset.a, msg = $("websites-msg");
        if (a === "qr") {
          $("websites-qr").innerHTML =
            "<img class='qr-img' src='/api/f/qr?text=" +
            encodeURIComponent(site.url) + "' alt='QR-Code'>" +
            "<p style='font-size:.85rem'>" + esc(site.url) + "</p>";
          return;
        }
        if (a === "log") {
          const r = await api("/api/f/website-log?id=" + encodeURIComponent(site.id));
          $("websites-log").textContent = r.log || r.message || "";
          $("websites-log").classList.remove("hidden");
          return;
        }
        if (a === "delete" && !confirm("Seite „" + site.name + "“ löschen?")) return;
        const r = await post("/api/f/websites/" + a, {id: site.id});
        showMsg(msg, r.message || "", r.ok ? "ok" : "error");
        loadWebsites();
      });
      box.appendChild(li);
    });
    if (!(d.websites || []).length)
      box.innerHTML = "<li class='pkg-item'>Noch keine Seiten</li>";
    if (d.openssl_hint) showMsg($("websites-msg"), d.openssl_hint, "error");
  } catch (e) { /* ignore */ }
}

function dbTableHtml(d) {
  if (!d.ok) return "<p class='msg msg-error'>" + esc(d.message || "Fehler") + "</p>";
  if (!(d.columns || []).length) return "<p>Keine Zeilen.</p>";
  return "<table class='db'><tr>" + d.columns.map(c => "<th>" + esc(c) + "</th>").join("") +
    "</tr>" + (d.rows || []).map(row =>
      "<tr>" + row.map(cell => "<td>" + esc(cell) + "</td>").join("") + "</tr>").join("") +
    "</table>" + (d.truncated ? "<p style='font-size:.82rem'>Anzeige begrenzt.</p>" : "");
}

async function loadDb() {
  const box = $("db-box");
  try {
    const s = await api("/api/f/db/status");
    if (!s.client) {
      box.innerHTML = "<p style='font-size:.9rem'>" + esc(s.hint) + "</p>";
      return;
    }
    box.innerHTML =
      "<p style='font-size:.85rem;color:var(--muted)'>Verbindung: " +
      esc(s.user || "(kein Benutzer)") + "@" + esc(s.host) + ":" + esc(s.port) +
      " – Zugangsdaten in den Einstellungen. Nur lesend (SELECT/SHOW/DESCRIBE).</p>" +
      "<div class='row'><button class='btn btn-sm' id='db-databases'>Datenbanken</button>" +
      "<select id='db-select' style='flex:1'></select>" +
      "<button class='btn btn-sm btn-outline' id='db-tables'>Tabellen</button></div>" +
      "<div id='db-tables-box'></div>" +
      "<textarea id='db-sql' placeholder='SELECT * FROM tabelle' style='min-height:60px'></textarea>" +
      "<div class='row'><button class='btn btn-sm' id='db-run'>Abfrage ausführen (nur SELECT)</button></div>" +
      "<div id='db-result'></div>";
    $("db-databases").onclick = async () => {
      const d = await api("/api/f/db/databases");
      const sel = $("db-select");
      sel.innerHTML = "";
      if (d.ok) (d.rows || []).forEach(row => {
        const o = document.createElement("option");
        o.value = row[0]; o.textContent = row[0]; sel.appendChild(o);
      });
      $("db-result").innerHTML = dbTableHtml(d);
    };
    $("db-tables").onclick = async () => {
      const db = $("db-select").value;
      if (!db) return;
      const d = await api("/api/f/db/tables?db=" + encodeURIComponent(db));
      const tbox = $("db-tables-box");
      if (!d.ok) { tbox.innerHTML = dbTableHtml(d); return; }
      tbox.innerHTML = (d.rows || []).map(row =>
        "<span class='chip' data-table='" + esc(row[0]) + "'>" + esc(row[0]) + "</span>").join("");
      tbox.querySelectorAll("[data-table]").forEach(chip => chip.onclick = async () => {
        const r = await api("/api/f/db/rows?db=" + encodeURIComponent(db) +
          "&table=" + encodeURIComponent(chip.dataset.table) + "&page=1");
        $("db-result").innerHTML = dbTableHtml(r);
      });
    };
    $("db-run").onclick = async () => {
      const r = await post("/api/f/db/query", {sql: $("db-sql").value});
      $("db-result").innerHTML = dbTableHtml(r);
    };
  } catch (e) { /* ignore */ }
}

function initServer() {
  card("page-server", "Dienst-Autostart (Termux:Boot)",
    "<div id='autostart-box'>Lade…</div><div id='autostart-msg'></div>" +
    "<div class='row'><button class='btn btn-sm' id='autostart-save'>Autostart speichern</button>" +
    "<button class='btn btn-sm btn-outline' id='autostart-refresh'>Status aktualisieren</button></div>");
  card("page-server", "Lokale Webseiten",
    "<ul class='pkg-list' id='websites-list'></ul><div id='websites-msg'></div>" +
    "<div id='websites-qr'></div><pre id='websites-log' class='log-box hidden'></pre>" +
    "<h3>Neue Seite</h3>" +
    "<input type='text' id='site-name' placeholder='Name (z. B. Meine Seite)'>" +
    "<input type='text' id='site-folder' placeholder='Ordner in Home (z. B. ~/www)'>" +
    "<div class='row'><input type='number' id='site-port' placeholder='Port (z. B. 8080)' style='flex:1'>" +
    "<label style='font-size:.9rem'><input type='checkbox' id='site-https'> HTTPS</label>" +
    "<button class='btn btn-sm' id='site-create'>Anlegen</button></div>" +
    "<p style='font-size:.82rem;color:var(--muted)'>Nur 127.0.0.1. HTTPS nutzt ein " +
    "selbstsigniertes Zertifikat (Browser-Warnung ist normal).</p>");
  card("page-server", "Datenbank-Browser (MariaDB, nur lesend)",
    "<div id='db-box'>Lade…</div>");
  $("autostart-save").onclick = async () => {
    const services = [...document.querySelectorAll(".autostart-svc:checked")]
      .map(el => el.value);
    const r = await post("/api/f/autostart",
      {services: services, include_pkgdash: $("autostart-pkgdash").checked});
    showMsg($("autostart-msg"), r.message || "", r.ok ? "ok" : "error");
    loadAutostart();
  };
  $("autostart-refresh").onclick = loadAutostart;
  $("site-create").onclick = async () => {
    const r = await post("/api/f/websites/create", {
      name: $("site-name").value, folder: $("site-folder").value,
      port: Number($("site-port").value), https: $("site-https").checked});
    showMsg($("websites-msg"), r.message || "", r.ok ? "ok" : "error");
    if (r.ok) loadWebsites();
  };
  loadAutostart(); loadWebsites(); loadDb();
}

/* ---------- Dateien: Editor mit Highlighting + Freigabe-Links ---------- */
function highlightCode(code, path) {
  const ext = (path.split(".").pop() || "").toLowerCase();
  const keywords = {
    py: "def class return if elif else for while import from as with try except finally lambda None True False and or not in is pass break continue print",
    php: "function return if else elseif foreach while echo class public private protected new try catch throw as use namespace",
    js: "function const let var return if else for while class new try catch throw async await of in typeof",
    sh: "if then else elif fi for while do done case esac function echo exit return local export",
    css: "",
    html: "",
    json: "true false null",
  }[ext] || "";
  const kw = keywords ? new RegExp("\\b(" + keywords.split(" ").join("|") + ")\\b", "g") : null;
  const tokenRe = /(\/\/[^\n]*|#[^\n]*|\/\*[\s\S]*?\*\/|<!--[\s\S]*?-->)|("(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`(?:[^`\\]|\\.)*`)|\b(\d+(?:\.\d+)?)\b|(<\/?[a-zA-Z][^>\s]*)/g;
  let out = "", last = 0, m;
  const plain = text => {
    let t = esc(text);
    if (kw) t = t.replace(kw, "<span class='tok-k'>$1</span>");
    return t;
  };
  while ((m = tokenRe.exec(code)) !== null) {
    out += plain(code.slice(last, m.index));
    const cls = m[1] ? "tok-c" : m[2] ? "tok-s" : m[3] ? "tok-n" : "tok-t";
    out += "<span class='" + cls + "'>" + esc(m[0]) + "</span>";
    last = m.index + m[0].length;
  }
  out += plain(code.slice(last));
  return out + "\n";
}

function editorSync() {
  const ta = $("ed-text"), pre = $("ed-pre"), lines = $("ed-lines");
  pre.innerHTML = highlightCode(ta.value, $("ed-path").value || "");
  pre.scrollTop = ta.scrollTop; pre.scrollLeft = ta.scrollLeft;
  const count = ta.value.split("\n").length;
  lines.innerHTML = Array.from({length: count}, (_, i) => i + 1).join("<br>");
  lines.scrollTop = ta.scrollTop;
}

function initFiles() {
  card("page-files", "Editor (Syntax-Highlighting)",
    "<div class='row'><input type='text' id='ed-path' placeholder='Dateipfad (z. B. ~/test.py)' style='flex:1'>" +
    "<button class='btn btn-sm' id='ed-open'>Öffnen</button>" +
    "<button class='btn btn-sm' id='ed-save'>Speichern (mit Sicherung)</button></div>" +
    "<div class='ed-wrap'><div class='ed-lines' id='ed-lines'>1</div>" +
    "<div class='ed-main'><pre id='ed-pre'></pre>" +
    "<textarea id='ed-text' spellcheck='false' placeholder='Datei öffnen oder hier schreiben…'></textarea></div></div>" +
    "<div id='ed-msg'></div>");
  card("page-files", "Freigabe-Links",
    "<p style='font-size:.85rem;color:var(--muted)'>Einzelne Datei zeitlich begrenzt " +
    "per Link freigeben (Download ohne Login, nur diese Datei). Jederzeit widerrufbar.</p>" +
    "<div class='row'><input type='text' id='share-path' placeholder='Dateipfad' style='flex:1'>" +
    "<input type='number' id='share-hours' value='24' min='1' style='width:90px' title='Stunden'>" +
    "<button class='btn btn-sm' id='share-create'>Link erstellen</button></div>" +
    "<div id='share-msg'></div><ul class='pkg-list' id='shares-list'></ul>");
  const ta = $("ed-text");
  ta.addEventListener("input", editorSync);
  ta.addEventListener("scroll", editorSync);
  ta.addEventListener("keydown", ev => {
    if (ev.key === "Tab") {
      ev.preventDefault();
      const start = ta.selectionStart;
      ta.setRangeText("    ", start, ta.selectionEnd, "end");
      editorSync();
    }
  });
  $("ed-open").onclick = async () => {
    const r = await api("/api/f/editor/open?path=" + encodeURIComponent($("ed-path").value));
    if (r.ok) {
      $("ed-path").value = r.path; ta.value = r.content; editorSync();
      showMsg($("ed-msg"), "Geöffnet: " + r.path + " (" + r.size + " Bytes)", "ok");
    } else showMsg($("ed-msg"), r.message || "Fehler", "error");
  };
  $("ed-save").onclick = async () => {
    const r = await post("/api/f/editor/save",
      {path: $("ed-path").value, content: ta.value});
    showMsg($("ed-msg"), r.message || "", r.ok ? "ok" : "error");
  };
  $("share-create").onclick = async () => {
    const r = await post("/api/f/shares/create",
      {path: $("share-path").value, hours: Number($("share-hours").value) || 24});
    if (r.ok) {
      const url = location.origin + r.url;
      showMsg($("share-msg"), r.message + "\n" + url, "ok");
    } else showMsg($("share-msg"), r.message || "Fehler", "error");
    loadShares();
  };
  loadShares();
}

async function loadShares() {
  const box = $("shares-list");
  if (!box) return;
  try {
    const d = await api("/api/f/shares");
    box.innerHTML = "";
    (d.shares || []).forEach(s => {
      const li = document.createElement("li");
      li.className = "pkg-item";
      li.innerHTML = "<span class='pkg-name'>" + esc(s.name) +
        " <span class='pkg-ver'>bis " + esc(s.expires) +
        (s.expired ? " (abgelaufen)" : "") + " · " + s.downloads + " Downloads</span></span>" +
        "<button class='btn btn-sm btn-danger'>Widerrufen</button>";
      li.querySelector("button").onclick = async () => {
        await post("/api/f/shares/revoke", {id: s.id}); loadShares();
      };
      box.appendChild(li);
    });
    if (!(d.shares || []).length)
      box.innerHTML = "<li class='pkg-item'>Keine Freigaben</li>";
  } catch (e) { /* ignore */ }
}

/* ---------- Backup: Verlauf + Remote (SFTP) ---------- */
async function loadBackupHistory() {
  const box = $("backup-history-list");
  if (!box) return;
  try {
    const d = await api("/api/f/backup-history");
    $("backup-remote-info").textContent =
      (d.sftp_target ? "SFTP-Ziel: " + d.sftp_target : "Kein SFTP-Ziel (Einstellungen).") +
      (d.hint ? " " + d.hint : "");
    box.innerHTML = "";
    (d.backups || []).forEach(b => {
      const li = document.createElement("li");
      li.className = "pkg-item";
      li.innerHTML = "<span class='pkg-name'>" + esc(b.name) +
        " <span class='pkg-ver'>" + b.size_mb + " MB · " + esc(b.time) + "</span></span>" +
        "<span><button class='btn btn-sm btn-outline' data-a='restore'>Wiederherstellen</button> " +
        "<button class='btn btn-sm' data-a='upload'>SFTP-Upload</button></span>";
      li.querySelectorAll("button").forEach(btn => btn.onclick = async () => {
        if (btn.dataset.a === "restore") {
          if (!confirm("Backup „" + b.name + "“ wiederherstellen? Dateien werden überschrieben.")) return;
          showMsg($("backup-remote-msg"), "Stelle wieder her…");
          const r = await post("/api/backup/restore",
            {name: b.name, restore_files: true, restore_packages: false});
          showMsg($("backup-remote-msg"), r.message || "", r.ok ? "ok" : "error");
        } else {
          showMsg($("backup-remote-msg"), "Lade hoch…");
          const r = await post("/api/f/backup-remote", {name: b.name});
          showMsg($("backup-remote-msg"), r.message || "", r.ok ? "ok" : "error");
        }
      });
      box.appendChild(li);
    });
    if (!(d.backups || []).length)
      box.innerHTML = "<li class='pkg-item'>Noch keine Backups</li>";
  } catch (e) { /* ignore */ }
}

function initBackup() {
  card("page-backup", "Backup-Verlauf & Remote (SFTP)",
    "<p id='backup-remote-info' style='font-size:.85rem;color:var(--muted)'></p>" +
    "<ul class='pkg-list' id='backup-history-list'></ul>" +
    "<div id='backup-remote-msg'></div>" +
    "<button class='btn btn-sm btn-outline' id='backup-history-refresh'>Aktualisieren</button>");
  $("backup-history-refresh").onclick = loadBackupHistory;
  loadBackupHistory();
}

/* ---------- Einstellungen: Features, Benutzer, Selbst-Update, Hilfe ---------- */
async function loadFeatureSettings() {
  try {
    const d = await api("/api/f/settings");
    const s = d.settings;
    $("fs-battery-warn").value = s.battery_warn_percent;
    $("fs-notify").checked = !!s.notify_termux;
    $("fs-speedtest").value = s.speedtest_url || "";
    $("fs-db-host").value = s.db_host || "";
    $("fs-db-port").value = s.db_port || 3306;
    $("fs-db-user").value = s.db_user || "";
    $("fs-db-pass").placeholder = s.db_pass_set ? "(gesetzt – leer lassen = unverändert)" : "Passwort";
    $("fs-sftp").value = s.sftp_target || "";
    $("fs-sftp-port").value = s.sftp_port || 22;
  } catch (e) { /* ignore */ }
}

async function loadUsers() {
  const box = $("users-list");
  if (!box) return;
  try {
    const d = await api("/api/f/users");
    box.innerHTML = "";
    (d.users || []).forEach(u => {
      const li = document.createElement("li");
      li.className = "pkg-item";
      li.innerHTML = "<span class='pkg-name'>" + esc(u.name) +
        " <span class='pkg-ver'>" + (u.role === "admin" ? "Admin" : "Nur Lesen") +
        "</span></span><button class='btn btn-sm btn-danger'>Löschen</button>";
      li.querySelector("button").onclick = async () => {
        if (!confirm("Benutzer „" + u.name + "“ löschen?")) return;
        await post("/api/f/users/delete", {name: u.name}); loadUsers();
      };
      box.appendChild(li);
    });
    if (!(d.users || []).length)
      box.innerHTML = "<li class='pkg-item'>Keine zusätzlichen Benutzer</li>";
  } catch (e) {
    box.innerHTML = "<li class='pkg-item'>Nur für Admins sichtbar.</li>";
  }
}

function initSettings() {
  card("page-settings", "Erweiterte Einstellungen",
    "<label style='font-size:.85rem'>Akku-Warnschwelle (%)</label>" +
    "<input type='number' id='fs-battery-warn' min='1' max='95'>" +
    "<label style='font-size:.9rem'><input type='checkbox' id='fs-notify'> " +
    "Ereignisse auch als Handy-Benachrichtigung (Termux:API)</label>" +
    "<label style='font-size:.85rem'>Speedtest-URL (https)</label>" +
    "<input type='text' id='fs-speedtest'>" +
    "<h3>Datenbank (MariaDB)</h3>" +
    "<div class='row'><input type='text' id='fs-db-host' placeholder='Host' style='flex:1'>" +
    "<input type='number' id='fs-db-port' placeholder='Port' style='width:100px'></div>" +
    "<div class='row'><input type='text' id='fs-db-user' placeholder='Benutzer' style='flex:1'>" +
    "<input type='password' id='fs-db-pass' placeholder='Passwort' style='flex:1'></div>" +
    "<h3>Remote-Backup (SFTP)</h3>" +
    "<div class='row'><input type='text' id='fs-sftp' placeholder='benutzer@server:/pfad/backups' style='flex:1'>" +
    "<input type='number' id='fs-sftp-port' placeholder='Port' style='width:100px'></div>" +
    "<div class='row'><button class='btn btn-sm' id='fs-save'>Speichern</button></div>" +
    "<div id='fs-msg'></div>");
  card("page-settings", "Benutzer & Rollen",
    "<p style='font-size:.85rem;color:var(--muted)'>Zusätzliche Benutzer mit " +
    "Benutzername + Passwort. „Nur Lesen“ darf nichts ändern (serverseitig geprüft).</p>" +
    "<ul class='pkg-list' id='users-list'></ul>" +
    "<div class='row'><input type='text' id='user-name' placeholder='Benutzername' style='flex:1'>" +
    "<input type='password' id='user-pass' placeholder='Passwort (min. 8 Zeichen)' style='flex:1'>" +
    "<select id='user-role'><option value='readonly'>Nur Lesen</option>" +
    "<option value='admin'>Admin</option></select>" +
    "<button class='btn btn-sm' id='user-create'>Anlegen</button></div>" +
    "<div id='users-msg'></div>");
  card("page-settings", "PkgDash-Update",
    "<div id='self-update-msg'></div>" +
    "<div class='row'><button class='btn btn-sm' id='self-update-check'>Auf GitHub prüfen</button>" +
    "<button class='btn btn-sm btn-outline hidden' id='self-update-install'>Update installieren</button>" +
    "<button class='btn btn-sm btn-outline hidden' id='self-update-restart'>Jetzt neu starten</button></div>" +
    "<p style='font-size:.82rem;color:var(--muted)'>Quelle: GitHub-Release " +
    "xxspobbixx/Termux-Pkg-Dash. Vor dem Ersetzen wird eine Sicherung angelegt.</p>");
  card("page-settings", "Hilfe & Tastaturkürzel",
    "<ul style='font-size:.92rem;line-height:1.7'>" +
    "<li><strong>Strg+K</strong> – Befehlspalette (Tabs & Aktionen suchen)</li>" +
    "<li><strong>Alt+1…9</strong> – Tabs wechseln</li>" +
    "<li><strong>?</strong> – diese Hilfe öffnen</li>" +
    "<li>Sprachbefehle im System-Tab (Handy-Steuerung), falls Termux:API vorhanden</li>" +
    "<li>Zugangsschlüssel: ~/.pkgdash/access_key · Daten: ~/.pkgdash/</li></ul>");
  $("fs-save").onclick = async () => {
    const body = {
      battery_warn_percent: Number($("fs-battery-warn").value),
      notify_termux: $("fs-notify").checked,
      speedtest_url: $("fs-speedtest").value,
      db_host: $("fs-db-host").value, db_port: Number($("fs-db-port").value),
      db_user: $("fs-db-user").value,
      sftp_target: $("fs-sftp").value, sftp_port: Number($("fs-sftp-port").value),
    };
    if ($("fs-db-pass").value) body.db_pass = $("fs-db-pass").value;
    const r = await post("/api/f/settings", body);
    showMsg($("fs-msg"), r.message || "", r.ok ? "ok" : "error");
    if (r.ok) { $("fs-db-pass").value = ""; loadFeatureSettings(); loadDb(); loadBackupHistory(); }
  };
  $("user-create").onclick = async () => {
    const r = await post("/api/f/users/create", {
      name: $("user-name").value, password: $("user-pass").value,
      role: $("user-role").value});
    showMsg($("users-msg"), r.message || "", r.ok ? "ok" : "error");
    if (r.ok) { $("user-pass").value = ""; loadUsers(); }
  };
  $("self-update-check").onclick = async () => {
    showMsg($("self-update-msg"), "Prüfe GitHub…");
    const r = await api("/api/f/self-update/check");
    showMsg($("self-update-msg"), r.message || "", r.ok ? "ok" : "error");
    $("self-update-install").classList.toggle("hidden", !r.update_available);
  };
  $("self-update-install").onclick = async () => {
    if (!confirm("Update jetzt herunterladen und installieren?")) return;
    showMsg($("self-update-msg"), "Installiere Update…");
    const r = await post("/api/f/self-update/install", {});
    showMsg($("self-update-msg"), r.message || "", r.ok ? "ok" : "error");
    $("self-update-restart").classList.toggle("hidden", !r.restart_needed);
  };
  $("self-update-restart").onclick = async () => {
    if (!confirm("PkgDash jetzt neu starten?")) return;
    const r = await post("/api/f/self-update/restart", {});
    showMsg($("self-update-msg"), r.message || "", "ok");
    setTimeout(() => location.reload(), 3000);
  };
  loadFeatureSettings(); loadUsers();
}

/* ---------- Befehlspalette & Tastaturkürzel ---------- */
const PALETTE_ACTIONS = [
  ["Übersicht öffnen", () => gotoPage("home")],
  ["Pakete öffnen", () => gotoPage("packages")],
  ["Katalog öffnen", () => gotoPage("katalog")],
  ["Terminal öffnen", () => gotoPage("terminal")],
  ["Server öffnen", () => gotoPage("server")],
  ["System öffnen", () => gotoPage("system")],
  ["Dateien öffnen", () => gotoPage("files")],
  ["Backup öffnen", () => gotoPage("backup")],
  ["Git öffnen", () => gotoPage("git")],
  ["Auto öffnen", () => gotoPage("auto")],
  ["Einstellungen öffnen", () => gotoPage("settings")],
  ["Updates prüfen", () => { gotoPage("packages"); loadUpdates(); }],
  ["Ereignisse anzeigen", () => { gotoPage("home"); loadEvents(); }],
  ["Netzwerk anzeigen", () => { gotoPage("system"); loadNetwork(); }],
  ["Speicher analysieren", () => { gotoPage("system"); loadStorage(); }],
  ["Webseiten verwalten", () => { gotoPage("server"); loadWebsites(); }],
  ["Datenbank-Browser", () => { gotoPage("server"); loadDb(); }],
  ["Editor öffnen", () => gotoPage("files")],
  ["Taschenlampe an", () => post("/api/f/torch", {on: true})],
  ["Taschenlampe aus", () => post("/api/f/torch", {on: false})],
  ["PkgDash-Update prüfen", () => { gotoPage("settings"); $("self-update-check").click(); }],
];

function initPalette() {
  const overlay = document.createElement("div");
  overlay.id = "palette";
  overlay.innerHTML = "<div class='box'><input type='text' id='palette-input' " +
    "placeholder='Befehl suchen… (Esc schließt)'><div id='palette-items'></div></div>";
  document.body.appendChild(overlay);
  const input = $("palette-input"), items = $("palette-items");
  let filtered = PALETTE_ACTIONS, selected = 0;
  function render() {
    items.innerHTML = "";
    filtered.forEach(([label, fn], i) => {
      const div = document.createElement("div");
      div.className = "item" + (i === selected ? " sel" : "");
      div.textContent = label;
      div.onclick = () => { close(); fn(); };
      items.appendChild(div);
    });
  }
  function open() {
    overlay.style.display = "block";
    input.value = ""; filtered = PALETTE_ACTIONS; selected = 0;
    render(); input.focus();
  }
  function close() { overlay.style.display = "none"; }
  overlay.onclick = ev => { if (ev.target === overlay) close(); };
  input.oninput = () => {
    const q = input.value.toLowerCase();
    filtered = PALETTE_ACTIONS.filter(([label]) => label.toLowerCase().includes(q));
    selected = 0; render();
  };
  input.onkeydown = ev => {
    if (ev.key === "Escape") close();
    else if (ev.key === "ArrowDown") { selected = Math.min(selected + 1, filtered.length - 1); render(); }
    else if (ev.key === "ArrowUp") { selected = Math.max(selected - 1, 0); render(); }
    else if (ev.key === "Enter" && filtered[selected]) { const fn = filtered[selected][1]; close(); fn(); }
  };
  const pageKeys = ["home", "packages", "katalog", "terminal", "server",
                    "system", "files", "backup", "git"];
  document.addEventListener("keydown", ev => {
    const tag = (document.activeElement || {}).tagName;
    const typing = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "k") {
      ev.preventDefault(); open();
    } else if (ev.altKey && /^[1-9]$/.test(ev.key)) {
      ev.preventDefault(); gotoPage(pageKeys[Number(ev.key) - 1]);
    } else if (ev.key === "?" && !typing) {
      gotoPage("settings");
    }
  });
}

/* ---------- Start ---------- */
function initAll() {
  initHeader();
  initHome();
  initPackages();
  initKatalog();
  initSystem();
  initServer();
  initFiles();
  initBackup();
  initSettings();
  initPalette();
}
if (document.readyState === "loading")
  document.addEventListener("DOMContentLoaded", initAll);
else initAll();
})();
