"use strict";
const $ = (s) => document.querySelector(s);
let queries = [];
let busy = false;
let appState = null;

async function api(path, opts = {}) {
  const r = await fetch(path, opts);
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch (_) {}
    throw new Error(msg);
  }
  return r.json();
}
const json = (method, body) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
const fmtSize = (n) => n == null ? "-" : n > 1e6 ? (n / 1e6).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1e3)) + " KB";
const fmtDate = (s) => s ? s.replace("T", " ") : "-";
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const year = () => Number($("#year").value);
const STATE = { "none": "nicht vorhanden", "xml": "XML", "xml+sqlite": "XML + SQLite" };

function log(line) { const p = $("#log"); p.textContent += line + "\n"; p.scrollTop = p.scrollHeight; }

// Schutz gegen veraltetes app.js aus dem Browser-Cache: Version der Seite (Meta) gegen die des Servers prüfen.
function checkPageVersion(serverVersion) {
  const meta = document.querySelector('meta[name="app-version"]');
  const pageVersion = meta ? meta.content : "";
  if (!serverVersion || pageVersion === serverVersion) return false;
  let tried = false;
  try { tried = sessionStorage.getItem("app-reload-for") === serverVersion; } catch (_) { /* ignorieren */ }
  if (tried) return false;
  try { sessionStorage.setItem("app-reload-for", serverVersion); } catch (_) { return false; }
  location.reload();
  return true;
}

async function loadStatus() {
  const st = await api("/api/status");
  if (checkPageVersion(st.app_version_number)) return;
  const b = $("#status");
  b.textContent = st.ok ? "Tool bereit" : "Tool: " + st.message;
  b.className = "badge " + (st.ok ? "ok" : "err");
  const SRC = { settings: "Einstellungen", env: "Umgebungsvariable", home: "Benutzerordner", app: "App-eigener Ordner", bundled: "mitgeliefert" };
  const KIND = { git: "Git", zip: "ZIP", unknown: "unbekannt" };
  const bundled = !!st.bundled;
  $("#tool-info").textContent = bundled
    ? (st.ok ? `Tool: ${st.bundled_text || "mitgeliefert"}` : `Tool: ${st.message}`)
    : `Ordner: ${st.tool_repo} (${SRC[st.tool_source] || st.tool_source})` +
    (st.ok ? ` | Installationsart: ${KIND[st.install_kind] || "-"} | Stand: ${st.version || "unbekannt"}` : " | nicht installiert oder nicht funktionsfähig");
  $("#btn-tool-install").hidden = st.ok || bundled;
  $("#btn-tool-update").hidden = !st.ok || bundled;
  $("#tool-repo-label").hidden = bundled;
  const upd = $("#btn-tool-update");
  upd.textContent = st.version_state === "newer" ? "Zurück zur getesteten Version"
    : st.version_state === "tested" ? "Tool prüfen" : "Tool aktualisieren";
  upd.dataset.state = st.version_state || "unknown";
  upd.dataset.tested = st.tested_commit || "";
  $("#btn-tool-latest").hidden = !st.ok || bundled;
  const vi = $("#tool-version");
  vi.hidden = !st.tested_commit || bundled;
  $("#data-info").textContent = "Datenordner: " + (st.data_dir || "-") +
    (st.app_version_number ? ` | Programmversion: ${st.app_version_number}` : "");
  vi.innerHTML = st.tested_commit
    ? `Installierter Commit: <b>${esc(st.installed_commit || "unbekannt")}</b> | Getesteter Commit: <b>${esc(st.tested_commit)}</b>` +
      (st.tested_on ? ` (getestet am ${esc(st.tested_on)})` : "") +
      ` | Zustand: <b class="ver-${esc(st.version_state)}">${esc(st.version_state_text)}</b>`
    : "";
  if (!$("#year").options.length) {
    const cur = new Date().getFullYear();
    for (let y = cur; y >= 2020; y--) $("#year").add(new Option(y, y));
    $("#year").value = st.default_year;
  }
  return st;
}

async function loadKursliste() {
  const d = await api("/api/kursliste");
  $("#kl-dir").textContent = d.directory ? "Ablage: " + d.directory : "Ablage unbekannt (Tool nicht bereit).";
  $("#kl-table tbody").innerHTML = d.years.slice().reverse().map((y) => `<tr>
    <td>${y.year}</td><td class="s-${y.state}">${STATE[y.state]}</td>
    <td>${fmtSize(y.xml_size)}${y.sqlite_size ? " / " + fmtSize(y.sqlite_size) : ""}</td><td>${fmtDate(y.date)}</td>
    <td><button class="small kl-dl" data-y="${y.year}">${y.state === "none" ? "Herunterladen" : "Aktualisieren"}</button></td></tr>`).join("");
  document.querySelectorAll(".kl-dl").forEach((b) => b.onclick = () => runJob(`/api/kursliste/${b.dataset.y}/download`, {}));
}

async function loadFiles() {
  const files = await api("/api/files");
  $("#files-empty").hidden = files.length > 0;
  $("#files-table tbody").innerHTML = files.map((f) => `<tr>
    <td><input type="checkbox" class="sel" value="${esc(f.name)}" checked></td><td>${esc(f.name)}</td>
    <td>${esc(f.account || "-")}</td><td>${esc(f.period || "-")}</td><td>${fmtSize(f.size)}</td>
    <td><button class="small del" data-n="${esc(f.name)}">Löschen</button></td></tr>`).join("");
  document.querySelectorAll(".del").forEach((b) => b.onclick = async () => {
    await api("/api/files/" + encodeURIComponent(b.dataset.n), { method: "DELETE" }); loadFiles();
  });
}

async function loadSettings() {
  const s = await api("/api/settings");
  $("#token-masked").textContent = s.flex_token_set ? s.flex_token_masked : "nicht gesetzt";
  $("#flex-token").value = "";
  $("#tool-repo").value = s.tool_repo;
  queries = s.flex_queries;
  renderQueries();
}

function renderQueries() {
  $("#q-table tbody").innerHTML = queries.map((q, i) => `<tr>
    <td><input type="text" data-i="${i}" data-k="name" value="${esc(q.name)}"></td>
    <td><input type="text" data-i="${i}" data-k="query_id" value="${esc(q.query_id)}"></td>
    <td><button class="small q-del" data-i="${i}">x</button></td></tr>`).join("");
  document.querySelectorAll("#q-table input").forEach((el) => el.oninput = () => { queries[el.dataset.i][el.dataset.k] = el.value; });
  document.querySelectorAll(".q-del").forEach((b) => b.onclick = () => { queries.splice(b.dataset.i, 1); renderQueries(); });
}

async function saveSettings(extra = {}) {
  await api("/api/settings", json("PUT", { tool_repo: $("#tool-repo").value, flex_token: $("#flex-token").value, flex_queries: queries, ...extra }));
  await loadSettings();
}

async function loadHistory() {
  const h = await api("/api/history");
  $("#history").innerHTML = h.length ? h.map((y) => `<div class="hist-year">${y.year}</div><div class="hist-files">` +
    y.files.map((f) => `<a href="/api/output/${y.year}/${encodeURIComponent(f.name)}">${esc(f.name)}</a>`).join("") + "</div>").join("")
    : '<p class="hint">Noch keine Ergebnisse.</p>';
}

function setBusy(v) { busy = v; document.querySelectorAll("button").forEach((b) => b.disabled = v); }

async function runJob(path, body) {
  if (busy) return;
  setBusy(true);
  $("#log").textContent = "";
  try {
    const { job_id } = await api(path, json("POST", body));
    let since = 0, status = "running";
    while (status === "running") {
      const j = await api(`/api/jobs/${job_id}?since=${since}`);
      $("#job-title").textContent = "- " + j.title;
      j.lines.forEach(log); since = j.next; status = j.status;
      if (status === "running") await new Promise((r) => setTimeout(r, 1000));
      else (j.results || []).filter((x) => x.kind === "warning").forEach((x) => log("WARNUNG: " + x.message));
    }
  } catch (e) { log("FEHLER: " + e.message); }
  setBusy(false);
  loadStatus().catch(() => {}); loadKursliste().catch(() => {}); loadHistory(); loadFiles(); loadAppUpdate();
}

async function upload(fileList) {
  const fd = new FormData();
  [...fileList].forEach((f) => fd.append("files", f));
  try { await api("/api/upload", { method: "POST", body: fd }); } catch (e) { log("FEHLER: " + e.message); }
  loadFiles();
}

$("#btn-all").onclick = () => runJob("/api/workflow/all", { year: year() });
$("#btn-tool-install").onclick = () => runJob("/api/tool/install", {});
$("#btn-tool-update").onclick = (e) => {
  const d = e.currentTarget.dataset;
  if (d.state === "newer") {
    if (!confirm(`Das Tool wird auf die getestete Version ${d.tested} zurückgesetzt, eigene Dateien bleiben erhalten.`)) return;
    runJob("/api/tool/update", { target: "tested", force: true });
    return;
  }
  runJob("/api/tool/update", { target: "tested" });
};
$("#btn-tool-latest").onclick = () => {
  if (!confirm("Neueste Version von main installieren (ungetestet)?\n\n" +
    "Das kann die App unbrauchbar machen. Bei Problemen führt \"Zurück zur getesteten Version\" zurück auf die getestete Version.")) return;
  runJob("/api/tool/update", { target: "latest" });
};
$("#btn-flex").onclick = () => runJob("/api/flex/fetch", { year: year() });
$("#btn-generate").onclick = () => {
  const files = [...document.querySelectorAll(".sel:checked")].map((c) => c.value);
  if (!files.length) { log("Keine Datei ausgewählt."); return; }
  runJob("/api/generate", { year: year(), files });
};
$("#btn-add-q").onclick = () => { queries.push({ name: "", query_id: "" }); renderQueries(); };
$("#btn-save-settings").onclick = () => saveSettings().catch((e) => log("FEHLER: " + e.message));
$("#btn-clear-token").onclick = () => saveSettings({ clear_token: true, flex_token: "" });
$("#file-input").onchange = (e) => upload(e.target.files);
const drop = $("#drop");
["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => upload(e.dataTransfer.files));

// ---- App-Update ----
function appMsg(text, cls) {
  const m = $("#app-msg");
  m.hidden = !text; m.textContent = text || ""; m.className = "hint " + (cls || "");
}

function renderProgram(u) {
  const c = u.last_check;
  const avail = !!(c && c.ok && c.update_available && !u.pending);
  $("#app-info").textContent = `Programmversion: ${u.version || "unbekannt"}` +
    (u.pending ? ` | Version ${u.pending} installiert, Neustart nötig` : "");
  if (u.releases_url) $("#app-releases").href = u.releases_url;
  $("#app-commits").hidden = true;
  $("#btn-app-check").hidden = false;
  const auto = $("#app-autocheck");
  auto.checked = !!u.auto_check;
  // Release-Notizen nur als Text (textContent), nie als HTML
  const notes = $("#app-notes");
  notes.hidden = $("#app-notes-title").hidden = !(avail && c.notes);
  notes.textContent = avail ? (c.notes || "") : "";
  $("#app-notes-title").textContent = avail ? `Neu in Version ${c.latest}:` : "";
  const apply = $("#btn-app-apply");
  apply.hidden = !(avail && c.installable);
  apply.disabled = busy;
  apply.textContent = avail ? `Update auf ${c.latest} installieren` + (c.asset_size ? ` (${fmtSize(c.asset_size)})` : "") : "Update installieren";
  const restart = $("#btn-app-restart");
  restart.hidden = !u.pending;
  restart.disabled = busy;
  const rb = $("#btn-app-rollback");
  rb.hidden = !u.can_rollback;
  rb.disabled = busy;
  rb.textContent = u.previous ? `Vorherige Version wiederherstellen (${u.previous})` : "Vorherige Version wiederherstellen";
  const failed = $("#app-failed");
  failed.hidden = !u.failed;
  failed.textContent = u.failed ? `Update auf ${u.failed.version} ist fehlgeschlagen, die vorherige Version läuft.` +
    (u.failed.reason ? ` Grund: ${u.failed.reason}` : "") : "";
  $("#update-badge").hidden = !(avail || u.pending);
  $("#update-badge").textContent = u.pending ? "Neustart nötig" : (avail ? `Update ${c.latest} verfügbar` : "");
  if (u.pending) {
    appMsg(`Version ${u.pending} ist installiert. Zum Aktivieren die App neu starten; startet sie nicht, kehrt das Programm automatisch zur jetzigen Version zurück.`, "app-ok");
  } else if (c && !c.ok) {
    appMsg(c.error, "app-err");
  } else if (avail && !c.installable) {
    appMsg(`Version ${c.latest} ist verfügbar, aber nicht installierbar: ${c.install_problem || ""}`, "app-warn");
  } else if (avail) {
    appMsg(`Neue Version ${c.latest} verfügbar.`, "app-warn");
  } else if (c) {
    appMsg("Aktuell." + (c.checked_at ? ` Zuletzt geprüft: ${fmtDate(c.checked_at)}` : ""), "app-ok");
  } else {
    appMsg("");
  }
}

function renderApp(u) {
  appState = u;
  const info = $("#app-info");
  const program = u.mode === "program";
  $("#app-program").hidden = !program;
  $("#app-nogit").hidden = u.is_git || program;
  $("#btn-app-check").hidden = !u.is_git;
  if (program) { renderProgram(u); return; }
  $("#update-badge").hidden = true;
  if (!u.is_git) {
    info.textContent = "Update nicht verfügbar: " + (u.reason || "unbekannt");
    $("#btn-app-apply").hidden = true; $("#btn-app-restart").hidden = true; $("#app-commits").hidden = true;
    appMsg("");
    return;
  }
  info.textContent = `Version: ${u.version || u.commit || "unbekannt"} | Branch: ${u.branch || "(losgelöst)"}` +
    (u.upstream ? ` | Upstream: ${u.upstream}` : "");
  const c = u.last_check;
  const avail = !!(c && c.ok && c.update_available && !u.restart_required);
  const list = $("#app-commits");
  list.hidden = !(avail && c.commits.length);
  list.innerHTML = avail ? c.commits.map((x) => `<li><code>${esc(x.hash)}</code>${esc(x.subject)}</li>`).join("") : "";
  const apply = $("#btn-app-apply");
  apply.hidden = !avail;
  apply.disabled = busy || !!u.blocker || (c && c.ahead > 0);
  const restart = $("#btn-app-restart");
  restart.hidden = !(u.restart_required && u.restart_supported);
  restart.disabled = busy;
  if (u.restart_required) {
    appMsg(u.restart_supported ? "Update installiert. Zum Aktivieren die App neu starten."
      : "Update installiert. Bitte das Fenster schließen und start.bat / start.command erneut starten.", "app-ok");
  } else if (u.blocker) {
    appMsg(u.blocker, "app-warn");
  } else if (c && !c.ok) {
    appMsg(c.error, "app-err");
  } else if (c && c.ahead > 0) {
    appMsg(`Der lokale Stand ist ${c.ahead} Commit(s) voraus; automatisches Update nicht möglich.`, "app-warn");
  } else if (c && c.update_available) {
    appMsg(`${c.behind} neue Änderung${c.behind === 1 ? "" : "en"}` + (c.latest_tag ? ` (Version ${c.latest_tag})` : ""), "app-warn");
  } else if (c) {
    appMsg("Aktuell.", "app-ok");
  } else {
    appMsg("");
  }
}

async function loadAppUpdate() {
  try { renderApp(await api("/api/app/update")); }
  catch (e) { $("#app-info").textContent = "App-Version: " + e.message; }
}

async function checkAppUpdate() {
  const btn = $("#btn-app-check");
  btn.disabled = true; appMsg("Suche ...");
  try {
    const r = await api("/api/app/update/check", json("POST", {}));
    const u = await api("/api/app/update");
    u.last_check = r;
    renderApp(u);
  } catch (e) { appMsg("FEHLER: " + e.message, "app-err"); }
  btn.disabled = false;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// Wartet, bis der alte Server weg ist und der neue antwortet, und lädt die Seite dann neu.
async function waitForRestart() {
  const downBy = Date.now() + 20000;
  while (Date.now() < downBy) {
    try { const r = await fetch("/api/health", { cache: "no-store" }); if (!r.ok) break; } catch (_) { break; }
    await sleep(500);
  }
  const deadline = Date.now() + 90000;
  while (Date.now() < deadline) {
    try {
      const r = await fetch("/api/health", { cache: "no-store" });
      if (r.ok) { location.reload(); return; }
    } catch (_) { /* Server noch nicht erreichbar */ }
    await sleep(1000);
  }
  appMsg("Die App ist nach 90 s nicht wieder erreichbar. Bitte das Programm bzw. start.bat / start.command prüfen.", "app-err");
  setBusy(false);
}

async function restartApp(path = "/api/app/restart", question = "Die App jetzt neu starten?") {
  if (!confirm(question)) return;
  setBusy(true);
  appMsg("Neustart läuft ...", "app-warn");
  try { await api(path, json("POST", {})); }
  catch (e) { appMsg("FEHLER: " + e.message, "app-err"); setBusy(false); return; }
  await sleep(1000);
  await waitForRestart();
}

$("#btn-app-check").onclick = checkAppUpdate;
$("#btn-app-apply").onclick = async () => {
  const prog = appState && appState.mode === "program";
  if (!confirm(prog ? "Update jetzt herunterladen und installieren? Aktiviert wird es erst nach dem Neustart; eigene Daten (Einstellungen, Uploads, Ergebnisse) bleiben unberührt."
    : "Update jetzt installieren? Nur Fast-Forward, eigene Daten (Einstellungen, Uploads, Ergebnisse) bleiben unberührt.")) return;
  await runJob("/api/app/update/apply", {});
};
$("#btn-app-restart").onclick = () => restartApp();
$("#btn-app-rollback").onclick = () => restartApp("/api/app/update/rollback",
  `Zur vorherigen Version ${appState && appState.previous || ""} zurückkehren? Die App wird dabei neu gestartet; Ihre Daten bleiben unberührt.`);
$("#app-autocheck").onchange = async (e) => {
  try { await api("/api/settings", json("PUT", { auto_update_check: e.target.checked })); }
  catch (err) { appMsg("FEHLER: " + err.message, "app-err"); }
};

// ---- Ordner öffnen / App beenden ----
async function openFolder(which) {
  try { await api("/api/open-folder", json("POST", { which })); }
  catch (e) { log("FEHLER: " + e.message); }
}
$("#btn-open-data").onclick = () => openFolder("data");
$("#btn-open-output").onclick = () => openFolder("output");
$("#btn-quit").onclick = async () => {
  if (!confirm("Den Steuerauszug-Assistenten jetzt beenden? Ihre Daten bleiben gespeichert.")) return;
  const msg = $("#quit-msg");
  let force = false;
  try { await api("/api/app/quit", json("POST", {})); }
  catch (e) {
    if (!/Job/.test(e.message) || !confirm(e.message + "\nTrotzdem beenden?")) { log("FEHLER: " + e.message); return; }
    force = true;
    try { await api("/api/app/quit", json("POST", { force })); } catch (e2) { log("FEHLER: " + e2.message); return; }
  }
  msg.hidden = false;
  msg.textContent = "Der Steuerauszug-Assistent wurde beendet. Sie können dieses Fenster schließen. Zum erneuten Starten das Programm öffnen.";
  document.querySelectorAll("button").forEach((b) => { b.disabled = true; });
};

// Anleitung: statische <dialog>-Elemente; Fokus geht nach dem Schliessen zurück auf den "?"-Knopf.
(() => {
  let opener = null;
  const closeDialog = (d) => {
    d.close();
    if (opener) { const o = opener; opener = null; o.focus(); }
  };
  document.querySelectorAll("[data-help]").forEach((el) => {
    el.addEventListener("click", (ev) => {
      ev.preventDefault();
      const d = document.getElementById(el.dataset.help);
      if (!d) return;
      const current = el.closest("dialog");
      if (current) { const keep = opener; current.close(); opener = keep; } else opener = el;
      d.showModal();
      d.scrollTop = 0;
    });
  });
  document.querySelectorAll("dialog.help").forEach((d) => {
    d.querySelector("[data-help-close]").addEventListener("click", () => closeDialog(d));
    d.addEventListener("click", (ev) => { if (ev.target === d) closeDialog(d); });   // Klick auf den Hintergrund
    d.addEventListener("close", () => {                                              // Esc
      if (opener && !document.querySelector("dialog.help[open]")) { const o = opener; opener = null; o.focus(); }
    });
  });
})();

(async () => {
  await loadStatus().catch((e) => log(e.message));
  loadSettings(); loadKursliste().catch(() => {}); loadFiles(); loadHistory(); loadAppUpdate();
})();
