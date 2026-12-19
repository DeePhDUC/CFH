/* WaterPulse web app — vanilla JS + Leaflet, no build step. */
(() => {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmt = (n) => (n == null ? "–" : Number(n).toLocaleString());
  const pct = (r) => `${Math.round((r || 0) * 100)}%`;
  const store = {
    get(k, d = null) { try { const v = localStorage.getItem("wp:" + k); return v == null ? d : JSON.parse(v); } catch { return d; } },
    set(k, v) { try { localStorage.setItem("wp:" + k, JSON.stringify(v)); } catch { /* private mode */ } },
  };

  // ------------------------------------------------------------------ i18n
  let lang = store.get("lang", (navigator.language || "en").slice(0, 2));
  if (!window.I18N[lang]) lang = "en";
  const defaults = {};
  $$("[data-i18n]").forEach((el) => (defaults[el.dataset.i18n] = el.textContent));
  function applyLang() {
    document.documentElement.lang = lang;
    $("#lang").value = lang;
    $$("[data-i18n]").forEach((el) => (el.textContent = window.I18N[lang][el.dataset.i18n] || defaults[el.dataset.i18n]));
  }
  $("#lang").addEventListener("change", (e) => { lang = e.target.value; store.set("lang", lang); applyLang(); });
  applyLang();

  // ------------------------------------------------------------------ api
  const auth = () => store.get("user");
  async function api(path, opts = {}) {
    const headers = { ...(opts.body ? { "Content-Type": "application/json" } : {}), ...(opts.headers || {}) };
    const u = auth();
    if (u?.token) headers.Authorization = `Bearer ${u.token}`;
    const res = await fetch(path, { ...opts, headers, body: opts.body ? JSON.stringify(opts.body) : undefined });
    const data = res.headers.get("content-type")?.includes("json") ? await res.json() : await res.text();
    if (!res.ok) {
      const msg = typeof data === "object" ? (Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("; ") : data.detail) : data;
      throw new Error(msg || res.statusText);
    }
    return data;
  }
  function toast(msg) {
    const t = $("#toast");
    t.textContent = msg;
    t.classList.add("show");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => t.classList.remove("show"), 3500);
  }
  const fail = (e) => toast("⚠ " + e.message);
  const getPos = (ms = 6000) => new Promise((res) => {
    if (!navigator.geolocation) return res(null);
    navigator.geolocation.getCurrentPosition((p) => res({ lat: p.coords.latitude, lon: p.coords.longitude }),
      () => res(null), { enableHighAccuracy: true, timeout: ms, maximumAge: 60000 });
  });

  // ------------------------------------------------------------------ offline outbox
  function updateNet() { $("#net").classList.toggle("off", !navigator.onLine); $("#net").title = navigator.onLine ? "Online" : "Offline"; }
  window.addEventListener("online", () => { updateNet(); flushOutbox(); });
  window.addEventListener("offline", updateNet);
  updateNet();
  async function flushOutbox() {
    const box = store.get("outbox", []);
    if (!box.length || !navigator.onLine) return;
    const left = [];
    for (const r of box) {
      try { await api("/api/reports", { method: "POST", body: r }); } catch (e) { if (!navigator.onLine) left.push(r); }
    }
    store.set("outbox", left);
    if (box.length > left.length) { toast(`✓ ${box.length - left.length} saved report(s) sent`); refreshStats(); }
  }
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});

  // ------------------------------------------------------------------ navigation
  const loaders = {};
  function show(view) {
    $$(".tabs button").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
    $$(".view").forEach((v) => v.classList.toggle("active", v.id === "view-" + view));
    history.replaceState(null, "", "#" + view);
    loaders[view]?.();
    setTimeout(() => { map.invalidateSize(); planMap?.invalidateSize(); }, 50);
  }
  $$(".tabs button").forEach((b) => b.addEventListener("click", () => show(b.dataset.view)));

  // ------------------------------------------------------------------ stats ribbon
  async function refreshStats() {
    try {
      const s = await api("/api/stats");
      $("#s-points").textContent = fmt(s.points);
      $("#s-broken").textContent = fmt(s.likely_broken_now);
      $("#s-stale").textContent = fmt(s.stale_over_5y);
      $("#s-fixed").textContent = fmt(s.verified_repairs);
      $("#s-restored").textContent = fmt(s.people_restored);
    } catch (e) { /* offline */ }
  }

  // ------------------------------------------------------------------ main map
  const tiles = () => L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 18, attribution: "© OpenStreetMap contributors",
  });
  const map = L.map("map", { preferCanvas: true, worldCopyJump: true }).setView([5, 15], 4);
  tiles().addTo(map);
  const layer = L.layerGroup().addTo(map);
  const riskColor = (r) => (r >= 0.7 ? "#c62828" : r >= 0.3 ? "#f0a020" : "#2e9d5b");

  let loadSeq = 0;
  async function loadMapData() {
    const seq = ++loadSeq;
    const b = map.getBounds(), z = map.getZoom();
    const q = `min_lat=${b.getSouth().toFixed(4)}&max_lat=${b.getNorth().toFixed(4)}&min_lon=${b.getWest().toFixed(4)}&max_lon=${b.getEast().toFixed(4)}`;
    try {
      if (z < 10) {
        const cell = z <= 4 ? 1 : z <= 6 ? 0.5 : z <= 8 ? 0.15 : 0.05;
        const g = await api(`/api/grid?${q}&cell=${cell}`);
        if (seq !== loadSeq) return;
        layer.clearLayers();
        const maxN = Math.max(1, ...g.cells.map((c) => c.n));
        for (const c of g.cells) {
          const rad = 4 + 18 * Math.sqrt(c.n / maxN);
          L.circleMarker([c.lat, c.lon], { radius: rad, color: "#fff", weight: 1, fillColor: riskColor(c.avg_risk), fillOpacity: 0.8 })
            .bindTooltip(`${fmt(c.n)} water points · ${fmt(c.likely_broken)} likely broken · avg risk ${pct(c.avg_risk)}`)
            .on("click", () => map.setView([c.lat, c.lon], Math.min(z + 2, 12)))
            .addTo(layer);
        }
      } else {
        const p = await api(`/api/points?${q}&limit=6000`);
        if (seq !== loadSeq) return;
        layer.clearLayers();
        for (const [id, lat, lon, risk, served, status] of p.rows) {
          L.circleMarker([lat, lon], { radius: z >= 13 ? 7 : 5, color: status === "No" ? "#7a1010" : "#fff", weight: 1, fillColor: riskColor(risk), fillOpacity: 0.9 })
            .on("click", () => openPoint(id))
            .bindTooltip(`#${id} · risk ${pct(risk)} · ${fmt(served)} people`)
            .addTo(layer);
        }
      }
    } catch (e) { if (navigator.onLine) fail(e); }
  }
  let mapTimer;
  map.on("moveend", () => { clearTimeout(mapTimer); mapTimer = setTimeout(loadMapData, 200); });

  async function loadCountries() {
    const cs = await api("/api/countries");
    const sel = $("#country");
    sel.innerHTML = `<option value="">All countries (${cs.length})</option>` +
      cs.map((c) => `<option value="${esc(c.country)}" data-lat="${c.lat}" data-lon="${c.lon}">${esc(c.country)} — ${fmt(c.likely_broken)} likely broken</option>`).join("");
    return cs;
  }
  $("#country").addEventListener("change", async (e) => {
    const o = e.target.selectedOptions[0];
    if (!e.target.value) { map.setView([5, 15], 4); $("#regions").innerHTML = ""; $("#region-tools").innerHTML = ""; return; }
    map.setView([+o.dataset.lat, +o.dataset.lon], 7);
    loadRegions(e.target.value);
  });
  function setArea(area) {
    const qs = new URLSearchParams(Object.entries(area).filter(([, v]) => v)).toString();
    const label = [area.adm2, area.adm1, area.country].filter(Boolean)[0];
    $("#region-tools").innerHTML = `<p class="hint"><b>${esc(label)}</b></p>
      <div class="btn-row"><a class="btn small" href="/district?${qs}" target="_blank" rel="noopener">Printable district sheet</a>
      <button class="secondary small" id="maint-go">Service before they fail</button></div>`;
    $("#maint-go").addEventListener("click", () => showMaintenance(qs, label));
  }
  async function showMaintenance(qs, label) {
    try {
      const rows = await api(`/api/maintenance?${qs}&limit=10`);
      $("#detail").innerHTML = `<h3>Preventive maintenance: ${esc(label)}</h3>
        <p class="hint">Last reported working, but most likely to fail next. A pump-minder visit costs far less than a repair after a breakdown.</p>
        ${rows.length ? `<ol class="regions">${rows.map((r) => `<li tabindex="0" data-id="${r.id}" data-lat="${r.lat}" data-lon="${r.lon}"><b>#${r.id} ${esc(r.adm3 || "")}</b>
          <small>${esc(r.tech)} · risk ${pct(r.risk)} · ${fmt(r.served_population)} people</small></li>`).join("")}</ol>` : `<p class="hint">No at-risk working points here.</p>`}`;
      $$("#detail li[data-id]").forEach((li) => {
        const go = () => { map.setView([+li.dataset.lat, +li.dataset.lon], 14); openPoint(+li.dataset.id); };
        li.addEventListener("click", go);
        li.addEventListener("keydown", (e) => e.key === "Enter" && go());
      });
    } catch (e) { fail(e); }
  }
  async function loadRegions(country, adm1) {
    const rs = await api(`/api/regions?country=${encodeURIComponent(country)}${adm1 ? "&adm1=" + encodeURIComponent(adm1) : ""}`);
    setArea({ country, adm1 });
    $("#regions").innerHTML = (adm1 ? `<li data-back="1">← ${esc(country)}</li>` : "") + rs.slice(0, 15).map((r) =>
      `<li tabindex="0" data-name="${esc(r.name)}" data-lat="${r.lat}" data-lon="${r.lon}"><b>${esc(r.name)}</b>
         <small>${fmt(r.people_at_risk)} people · ${fmt(r.likely_broken)} of ${fmt(r.points)} points likely broken</small></li>`).join("");
    $$("#regions li").forEach((li) => {
      const go = () => {
        if (li.dataset.back) return loadRegions(country);
        map.setView([+li.dataset.lat, +li.dataset.lon], adm1 ? 11 : 9);
        if (!adm1) loadRegions(country, li.dataset.name);
        else setArea({ country, adm1, adm2: li.dataset.name });
      };
      li.addEventListener("click", go);
      li.addEventListener("keydown", (e) => e.key === "Enter" && go());
    });
  }

  function riskBadge(r, status) {
    if (status === "No") return `<span class="badge bad">Reported broken</span>`;
    if (r >= 0.7) return `<span class="badge bad">Likely broken</span>`;
    if (r >= 0.3) return `<span class="badge warn">At risk</span>`;
    return `<span class="badge good">Likely working</span>`;
  }
  async function openPoint(id) {
    try {
      const p = await api(`/api/points/${id}`);
      const job = p.jobs.find((j) => ["open", "in_progress", "awaiting_verification"].includes(j.status));
      $("#detail").innerHTML = `
        <h3>Water point #${p.id} ${riskBadge(p.risk, p.last_status)}</h3>
        <div class="risk-bar" title="Breakdown risk"><i style="width:${pct(p.risk)};background:${riskColor(p.risk)}"></i></div>
        <p><b>${pct(p.risk)}</b> chance it is broken today${p.verified_at ? " (community-verified)" : " (model estimate)"}</p>
        <dl class="kv">
          <dt>Place</dt><dd>${esc([p.adm3, p.adm2, p.adm1, p.country].filter(Boolean).join(", "))}</dd>
          <dt>Type</dt><dd>${esc(p.tech)} · ${esc(p.source_type)}</dd>
          <dt>Installed</dt><dd>${p.install_year ? Math.round(p.install_year) : "unknown"}</dd>
          <dt>Last checked</dt><dd>${esc(p.last_report || "never")} ${p.years_since_report > 1 ? `<span class="badge warn">${p.years_since_report} yrs ago</span>` : ""}</dd>
          <dt>People served</dt><dd>${fmt(p.served_population)}</dd>
          <dt>Nearby broken</dt><dd>${p.nbr_broken_share == null ? "–" : pct(p.nbr_broken_share)} of neighbours</dd>
        </dl>
        <p class="hint">Are you here? Tell us:</p>
        <div class="btn-row">
          <button class="good-btn small" data-r="working">✓ Working</button>
          <button class="bad-btn small" data-r="broken">✗ Broken</button>
          ${job ? `<button class="secondary small" data-job="${job.id}">Repair job #${job.id} (${esc(job.status.replace(/_/g, " "))})</button>` : ""}
        </div>
        ${p.reports.length ? `<h4>Recent reports</h4><ul class="ledger">${p.reports.map((r) => `<li>${r.status === "broken" ? "✗" : "✓"} ${esc(r.status)} — ${esc(r.reporter)} via ${esc(r.channel)}${r.note ? `: “${esc(r.note)}”` : ""}<time>${esc(r.created_at)}</time></li>`).join("")}</ul>` : ""}`;
      $$("#detail [data-r]").forEach((b) => b.addEventListener("click", () => sendReport({ point_id: p.id, status: b.dataset.r, note: "", reporter: auth()?.name || "" }, () => openPoint(id))));
      $("#detail [data-job]")?.addEventListener("click", () => openJob(job.id));
      $("#detail").scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (e) { fail(e); }
  }

  async function sendReport(body, after) {
    if (!navigator.onLine) {
      store.set("outbox", [...store.get("outbox", []), body]);
      toast("Saved offline — will send when you reconnect");
      return;
    }
    try {
      const r = await api("/api/reports", { method: "POST", body });
      toast(r.events.includes("job.created") ? "✓ Thank you! A repair job is now open on the Fix-It Board." : "✓ Thank you for reporting!");
      refreshStats(); loadMapData(); after?.();
    } catch (e) { fail(e); }
  }

  // ------------------------------------------------------------------ trip planner
  let planMap, planLayer, planBase;
  loaders.plan = () => {
    if (planMap) return;
    planMap = L.map("plan-map", { preferCanvas: true }).setView(map.getCenter(), Math.max(map.getZoom(), 8));
    tiles().addTo(planMap);
    planLayer = L.layerGroup().addTo(planMap);
    planMap.on("click", (e) => setBase(e.latlng.lat, e.latlng.lng));
  };
  function setBase(lat, lon) {
    planBase = [lat, lon];
    planLayer.clearLayers();
    L.marker(planBase, { icon: L.divIcon({ className: "", html: '<div class="base-marker">BASE</div>', iconSize: [44, 22] }) }).addTo(planLayer);
    $("#plan-base").textContent = `Base: ${lat.toFixed(4)}, ${lon.toFixed(4)}`;
    $("#plan-go").disabled = false;
  }
  $("#use-loc").addEventListener("click", () => {
    if (!navigator.geolocation) return toast("Location not available");
    navigator.geolocation.getCurrentPosition((p) => { setBase(p.coords.latitude, p.coords.longitude); planMap.setView(planBase, 10); },
      () => toast("Could not get your location"));
  });
  $("#plan-go").addEventListener("click", async () => {
    try {
      $("#plan-go").disabled = true;
      const r = await api("/api/route", { method: "POST", body: { start_lat: planBase[0], start_lon: planBase[1], max_km: +$("#plan-km").value, max_stops: +$("#plan-stops").value, mode: $("#plan-mode").value } });
      setBase(...planBase);
      if (!r.stops.length) {
        $("#plan-result").innerHTML = `<p class="hint">No ${r.mode === "inspect" ? "uncertain" : "likely-broken"} water points within this budget. Try a larger distance.</p>`;
        return;
      }
      const line = [planBase, ...r.stops.map((s) => [s.lat, s.lon]), planBase];
      L.polyline(r.geometry || line, { color: "#0b5cad", weight: 4, opacity: 0.8, dashArray: r.geometry ? null : "6 6" }).addTo(planLayer);
      r.stops.forEach((s, i) => L.marker([s.lat, s.lon], { icon: L.divIcon({ className: "", html: `<div class="num-marker">${i + 1}</div>`, iconSize: [26, 26] }) })
        .bindPopup(`#${s.id} · ${esc(s.tech)} · risk ${pct(s.risk)} · ${fmt(s.served_population)} people`).addTo(planLayer));
      const insp = r.mode === "inspect";
      const servedTotal = r.stops.reduce((a, s) => a + (s.served_population || 0), 0);
      planMap.fitBounds(L.latLngBounds(line).pad(0.15));
      $("#plan-result").innerHTML = `
        <div class="card">${insp ? `Check <b>${r.stops.length}</b> pumps serving <b>${fmt(servedTotal)}</b> people where the model is least sure` : `<b>${fmt(r.people_helped)}</b> people could get water back · ${r.stops.length} stops`} · <b>${r.road_km ?? r.total_km} km</b>
        ${insp ? `<p class="hint">Each answer updates the map and makes the next prediction better. No more blanket re-surveys.</p>` : ""}
        <p class="hint">Considered ${fmt(r.candidates_considered)} ${insp ? "uncertain" : "likely-broken"} points. ${r.routing === "osrm" ? "Road distance from OpenStreetMap (OSRM)." : "Distances are straight-line × 1.35 road factor."}</p></div>
        <ol class="stops">${r.stops.map((s, i) => `<li><span class="stop-n">${i + 1}</span><div><b>#${s.id}</b> ${esc(s.adm3 || "")}<br><small>${esc(s.tech)} · risk ${pct(s.risk)} · ${insp ? `${fmt(s.served_population)} people served` : `~${fmt(s.value)} people`} · ${s.leg_km} km</small></div></li>`).join("")}
          <li><span class="stop-n">⌂</span><div>Return to base · ${r.return_km} km</div></li></ol>
        ${insp ? "" : '<button class="primary" id="plan-jobs">Open repair jobs for these stops</button>'}
        <button class="secondary" id="plan-csv" style="width:100%;margin-top:8px">Download trip sheet (CSV)</button>`;
      $("#plan-jobs")?.addEventListener("click", async () => {
        if (!auth()) { toast("Join first so jobs are linked to you"); return show("join"); }
        let n = 0;
        for (const s of r.stops) { try { await api("/api/jobs", { method: "POST", body: { point_id: s.id, description: "Planned repair trip" } }); n++; } catch { /* already has job */ } }
        toast(`✓ ${n} new job(s) on the Fix-It Board`);
      });
      $("#plan-csv").addEventListener("click", () => {
        const rows = [["stop", "point_id", "lat", "lon", "tech", "risk", "people", "leg_km"], ...r.stops.map((s, i) => [i + 1, s.id, s.lat, s.lon, s.tech, s.risk, s.value, s.leg_km])];
        const blob = new Blob([rows.map((x) => x.map((v) => `"${String(v ?? "").replace(/"/g, '""')}"`).join(",")).join("\n")], { type: "text/csv" });
        const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(blob), download: "waterpulse_trip.csv" });
        a.click(); URL.revokeObjectURL(a.href);
      });
    } catch (e) { fail(e); } finally { $("#plan-go").disabled = !planBase; }
  });

  // ------------------------------------------------------------------ Fix-It board
  const statusBadge = (s) => ({
    open: '<span class="badge bad">Needs a team</span>', in_progress: '<span class="badge warn">In progress</span>',
    awaiting_verification: '<span class="badge info">Needs verification</span>', verified: '<span class="badge good">Verified ✓</span>',
  }[s] || `<span class="badge info">${esc(s)}</span>`);
  loaders.jobs = async () => {
    try {
      const f = $("#job-filter").value;
      let jobs = await api(`/api/jobs?limit=100${f ? "&status=" + f : ""}`);
      if (!f) jobs = jobs.filter((j) => j.status !== "verified" && j.status !== "cancelled");
      $("#jobs").innerHTML = jobs.length ? jobs.map((j) => {
        const pctFunded = j.est_cost_usd ? Math.min(100, Math.round((100 * j.pledged_usd) / j.est_cost_usd)) : 0;
        return `<article class="card"><div class="head-row"><b>Job #${j.id}</b>${statusBadge(j.status)}</div>
          <p>${esc([j.adm3, j.adm2, j.country].filter(Boolean).join(", "))}<br><small class="hint">${esc(j.tech)} · ${fmt(j.served_population)} people depend on it</small></p>
          <div class="progress" title="Funding"><i style="width:${pctFunded}%"></i></div>
          <small>$${fmt(j.pledged_usd)} pledged of ~$${fmt(j.est_cost_usd)} estimated · ${j.members} on team</small>
          <div class="btn-row"><button class="secondary small" data-open="${j.id}">Open</button></div></article>`;
      }).join("") : `<p class="hint">No jobs here yet. Report a broken water point (or plan a trip) to create one.</p>`;
      $$("#jobs [data-open]").forEach((b) => b.addEventListener("click", () => openJob(+b.dataset.open)));
    } catch (e) { fail(e); }
  };
  $("#job-filter").addEventListener("change", loaders.jobs);

  function modal(html) { $("#modal-body").innerHTML = html; $("#modal").hidden = false; $("#modal .close").focus(); }
  function closeModal() { $("#modal").hidden = true; }
  $("#modal .close").addEventListener("click", closeModal);
  $("#modal").addEventListener("click", (e) => e.target.id === "modal" && closeModal());
  document.addEventListener("keydown", (e) => e.key === "Escape" && closeModal());

  async function openJob(id) {
    try {
      const j = await api(`/api/jobs/${id}`);
      const u = auth();
      const isMember = u && j.members.some((m) => m.id === u.id);
      const canJoin = ["open", "in_progress"].includes(j.status) && u && u.mode !== "sponsor" && !isMember;
      const confirms = j.verifications.filter((v) => v.verdict === "working").length;
      modal(`
        <h2>Repair job #${j.id} ${statusBadge(j.status)}</h2>
        <p>${esc([j.adm3, j.adm2, j.adm1, j.country].filter(Boolean).join(", "))} · water point #${j.point_id}</p>
        <dl class="kv"><dt>Type</dt><dd>${esc(j.tech)}</dd><dt>People</dt><dd>${fmt(j.served_population)}</dd>
          <dt>Problem</dt><dd>${esc(j.description || "–")}</dd><dt>Parts</dt><dd>${esc(j.parts_needed || "–")}</dd>
          <dt>Funding</dt><dd>$${fmt(j.pledged_usd)} of ~$${fmt(j.est_cost_usd)}</dd></dl>
        <h3>Team (${j.members.length})</h3>
        <ul>${j.members.map((m) => `<li>${esc(m.name)} — ${esc(m.role)} ${m.paid ? '<span class="badge info">paid</span>' : '<span class="badge good">volunteer</span>'}</li>`).join("") || "<li class='hint'>No one yet — be the first!</li>"}</ul>
        ${canJoin ? `<div class="card"><b>Join this repair</b>
            <label>Role<select id="jm-role"><option>helper</option><option>lead mechanic</option><option>mechanic</option><option>driver</option><option>organiser</option><option>supplier</option></select></label>
            ${["paid", "both"].includes(u.mode) ? `<label class="choice"><input type="checkbox" id="jm-paid"> I want a share of the bounty</label>` : ""}
            <button class="primary" id="jm-go">Join team</button></div>` : ""}
        ${!u && ["open", "in_progress"].includes(j.status) ? `<p class="hint">Want to help fix it? <a href="#join" id="go-join">Join the network</a> first.</p>` : ""}
        ${isMember && j.status === "in_progress" ? `<button class="primary" id="jm-done">Mark repair complete</button>` : ""}
        ${["open", "in_progress", "awaiting_verification"].includes(j.status) && !isMember ? `<div class="card"><b>Sponsor this repair</b>
            <p class="hint">Money is released to the paid team only after ${j.verifications_required} community members confirm water flows.</p>
            <div class="row"><input id="pl-amt" type="number" min="1" placeholder="USD" aria-label="Amount in USD">
            ${u ? "" : '<input id="pl-name" placeholder="Your name" aria-label="Sponsor name">'}</div>
            <button class="primary" id="pl-go">Pledge</button></div>` : ""}
        ${j.status === "awaiting_verification" && !isMember ? `<div class="card"><b>Is water flowing now?</b> (${confirms}/${j.verifications_required} confirmations)
            ${u ? "" : '<div class="row"><input id="v-name" placeholder="Your name" aria-label="Your name"><input id="v-contact" placeholder="Phone or email (private)" aria-label="Phone or email"></div>'}
            <label class="choice"><input type="checkbox" id="v-gps" checked> Attach my location (proves I'm at the water point)</label>
            <div class="btn-row"><button class="good-btn" data-v="working">✓ Yes, it works</button><button class="bad-btn" data-v="broken">✗ Still broken</button></div></div>` : ""}
        ${j.pledges.length ? `<h3>Pledges</h3><ul>${j.pledges.map((p) => `<li>${esc(p.sponsor)} — $${fmt(p.amount_usd)} <span class="badge info">${esc(p.status)}</span></li>`).join("")}</ul>` : ""}
        ${j.verifications.length ? `<h3>Verifications</h3><ul>${j.verifications.map((v) => `<li>${esc(v.verifier)}: ${esc(v.verdict)} ${v.distance_km != null ? `<span class="badge good">on site (${Math.round(v.distance_km * 1000)} m)</span>` : ""}</li>`).join("")}</ul>` : ""}
        <h3>Evidence (${j.evidence.length})</h3>
        ${j.evidence.length ? `<div class="gallery">${j.evidence.map((e) => `<figure><a href="${esc(e.url)}" target="_blank" rel="noopener"><img src="${esc(e.url)}" alt="Repair photo by ${esc(e.name)}" loading="lazy"></a>
          <figcaption>${esc(e.name)}${e.by_team ? " (team)" : ""}${e.distance_km != null ? " · on site" : ""}${e.note ? ` · ${esc(e.note)}` : ""}</figcaption></figure>`).join("")}</div>` : `<p class="hint">No photos yet.</p>`}
        ${u && ["open", "in_progress", "awaiting_verification"].includes(j.status) ? `<form id="ev-form" class="card"><b>Add a photo</b>
            <p class="hint">Before/after, the part replaced, or water flowing. Camera metadata is removed before the photo is stored.</p>
            <input type="file" id="ev-file" accept="image/jpeg,image/png,image/webp" capture="environment" required aria-label="Photo">
            <input id="ev-note" maxlength="500" placeholder="What does it show?" aria-label="Photo note">
            <label class="choice"><input type="checkbox" id="ev-gps" checked> Attach my location</label>
            <button class="secondary">Upload photo</button></form>` : ""}`);
      $("#go-join")?.addEventListener("click", () => { closeModal(); show("join"); });
      $("#jm-go")?.addEventListener("click", () => act(`/api/jobs/${id}/join`, { role: $("#jm-role").value, paid: !!$("#jm-paid")?.checked }, "✓ You're on the team!", id));
      $("#jm-done")?.addEventListener("click", () => act(`/api/jobs/${id}/complete`, {}, "✓ Marked complete — waiting for community verification", id));
      $("#pl-go")?.addEventListener("click", () => act(`/api/jobs/${id}/pledge`, { amount_usd: +$("#pl-amt").value, sponsor: $("#pl-name")?.value || "" }, "✓ Thank you for your pledge!", id));
      $$("[data-v]").forEach((b) => b.addEventListener("click", async () => {
        const pos = $("#v-gps")?.checked ? await getPos() : null;
        act(`/api/jobs/${id}/verify`, { verdict: b.dataset.v, verifier: $("#v-name")?.value || "", contact: $("#v-contact")?.value || "", ...(pos || {}) }, "✓ Verification recorded", id);
      }));
      $("#ev-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const f = $("#ev-file").files[0];
        if (!f) return;
        if (f.size > 5 * 1024 * 1024) return toast("⚠ Photo too large (max 5 MB)");
        const fd = new FormData();
        fd.append("photo", f);
        fd.append("note", $("#ev-note").value);
        const pos = $("#ev-gps").checked ? await getPos() : null;
        if (pos) { fd.append("lat", pos.lat); fd.append("lon", pos.lon); }
        try {
          const res = await fetch(`/api/jobs/${id}/evidence`, { method: "POST", body: fd, headers: { Authorization: `Bearer ${auth().token}` } });
          const data = await res.json();
          if (!res.ok) throw new Error(Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("; ") : data.detail);
          toast("✓ Photo added"); openJob(id);
        } catch (err) { fail(err); }
      });
    } catch (e) { fail(e); }
  }
  async function act(path, body, okMsg, jobId) {
    try {
      const j = await api(path, { method: "POST", body });
      toast(j.status === "verified" ? "✓ Repair verified! Water restored and payments released." : okMsg);
      openJob(jobId); loaders.jobs(); refreshStats();
    } catch (e) { fail(e); }
  }

  // ------------------------------------------------------------------ report
  $("#report-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const status = $("input[name=r-status]:checked")?.value;
    sendReport({ point_id: +$("#r-id").value, status, note: $("#r-note").value, reporter: $("#r-name").value || auth()?.name || "" }, () => e.target.reset());
  });

  // ------------------------------------------------------------------ join / profile
  loaders.join = async () => {
    const u = auth();
    $("#join-form").hidden = !!u;
    if (u) {
      try {
        const me = await api("/api/users/me");
        $("#profile").innerHTML = `<div class="card"><h2>Hi ${esc(me.name)}</h2>
          <p><span class="badge info">${esc(me.mode)}</span> ${me.skills ? esc(me.skills) : ""}</p>
          <dl class="kv"><dt>Jobs</dt><dd>${me.jobs.length}</dd><dt>Earned</dt><dd>$${fmt(me.earned_usd)}</dd></dl>
          <ul>${me.jobs.map((j) => `<li><a href="#" data-job="${j.id}">Job #${j.id}</a> — ${esc(j.role)} · ${esc(j.status.replace(/_/g, " "))}</li>`).join("")}</ul>
          <div class="btn-row"><button class="secondary small" id="find-jobs">Find jobs near me</button><button class="secondary small" id="logout">Sign out</button></div></div>`;
        $$("#profile [data-job]").forEach((a) => a.addEventListener("click", (e) => { e.preventDefault(); openJob(+a.dataset.job); }));
        $("#logout").addEventListener("click", () => { store.set("user", null); loaders.join(); });
        $("#find-jobs").addEventListener("click", () => show("jobs"));
      } catch (e) { store.set("user", null); $("#profile").innerHTML = ""; $("#join-form").hidden = false; }
    } else $("#profile").innerHTML = "";
    try {
      const lb = await api("/api/leaderboard");
      $("#leaderboard").innerHTML = `<h3>Water heroes</h3>` + (lb.length
        ? `<table><tr><th>Name</th><th class="n">Repairs</th><th class="n">People restored</th></tr>${lb.map((x) => `<tr><td>${esc(x.name)}</td><td class="n">${x.repairs}</td><td class="n">${fmt(x.people_restored)}</td></tr>`).join("")}</table>`
        : `<p class="hint">Verified repairs will appear here.</p>`);
    } catch { /* offline */ }
  };
  $("#join-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const body = {
        name: $("#j-name").value, contact: $("#j-contact").value,
        mode: $("input[name=j-mode]:checked").value,
        skills: $$(".skills input:checked").map((i) => i.value),
      };
      const r = await api("/api/users", { method: "POST", body });
      store.set("user", r);
      toast(`✓ Welcome, ${r.name}!`);
      loaders.join();
    } catch (err) { fail(err); }
  });

  // ------------------------------------------------------------------ impact
  loaders.impact = async () => {
    try {
      const [m, led, cs, sav] = await Promise.all([api("/api/model").catch(() => null), api("/api/ledger?limit=60"), api("/api/countries"), api("/api/inspection-savings").catch(() => null)]);
      if (m) {
        const top = m.permutation_importance_auc.slice(0, 8);
        const max = Math.max(...top.map((t) => t.importance));
        const nice = { nbr_broken_share: "Nearby points broken", clean_country_name: "Country", pay_clean: "Payment / user fees", management_clean: "Who manages it", water_tech_clean: "Pump technology", log_local_pop: "Local population", water_source_clean: "Water source", years_since_rehab: "Years since installed / repaired", age: "Age", log_dist_town: "Distance to town", prior_broken_share: "Past breakdowns", usage_cap: "Design capacity" };
        $("#model-card").innerHTML = `<h3>How the prediction works</h3>
          <p>A gradient-boosted model trained on <b>${fmt(m.rows_labelled)}</b> real water-point inspections across ${m.countries.length} countries.
          Tested on <b>whole districts it never saw</b>:</p>
          <dl class="kv"><dt>AUC</dt><dd>${m.metrics.auc} (country average alone: ${m.metrics.baseline_country_rate_auc})</dd>
          <dt>Top-10% precision</dt><dd>${pct(m.metrics.precision_top10pct)} of flagged points really were broken — <b>${m.metrics.lift_top10pct}×</b> better than random checks</dd></dl>
          ${sav ? `<div class="savings"><b>${sav.wasted_visits_avoided_pct}% fewer wasted field visits.</b> To find 100 broken water points, random checks need about ${fmt(sav.random_visits)} visits; WaterPulse's list needs about ${fmt(sav.targeted_visits)}.</div>` : ""}
          <h4>What predicts breakdowns</h4>
          <ul class="bars">${top.map((t) => `<li><span>${esc(nice[t.feature] || t.feature)}</span><i style="width:${Math.max(2, (100 * t.importance) / max)}%"></i></li>`).join("")}</ul>
          <p class="hint">Excluded to avoid leakage: ${m.excluded_for_leakage.join(", ")}. Source: ${esc(m.data_source)}.</p>`;
      }
      $("#ledger").innerHTML = led.length ? led.map((e) => `<li><b>${esc(e.type)}</b> ${esc(describe(e))}<time>${esc(e.created_at)}</time></li>`).join("") : `<li class="hint">No activity yet.</li>`;
      $("#countries-table").innerHTML = `<h3>By country</h3><table><tr><th>Country</th><th class="n">Water points</th><th class="n">Likely broken</th><th class="n">People relying on them*</th></tr>
        ${cs.map((c) => `<tr><td>${esc(c.country)}</td><td class="n">${fmt(c.points)}</td><td class="n">${fmt(c.likely_broken)}</td><td class="n">${fmt(c.people_at_risk)}</td></tr>`).join("")}</table>
        <p class="hint">* Capped at each water point's design capacity; nearby points can overlap.</p>`;
    } catch (e) { fail(e); }
  };
  function describe(e) {
    const p = e.payload;
    switch (e.type) {
      case "report.created": return `point #${p.point_id} reported ${p.status} via ${p.channel}`;
      case "job.created": return `job #${p.job_id} for point #${p.point_id}`;
      case "job.member_joined": return `${p.user} joined job #${p.job_id} as ${p.role}${p.paid ? " (paid)" : " (volunteer)"}`;
      case "job.pledged": return `${p.sponsor} pledged $${p.amount_usd} to job #${p.job_id}`;
      case "job.completed": return `job #${p.job_id} marked done by ${p.by}`;
      case "job.verification_added": return `job #${p.job_id}: ${p.confirmations}/${p.required} confirmations`;
      case "job.verified": return `job #${p.job_id} verified — ${fmt(p.people_restored)} people have water again`;
      case "job.disputed": return `job #${p.job_id} disputed by ${p.by}`;
      case "job.evidence_added": return `${p.by} added a photo to job #${p.job_id}${p.on_site ? " (on site)" : ""}`;
      case "payout.created": return `$${p.amount_usd} to ${p.user} for job #${p.job_id} (${p.provider})`;
      case "user.joined": return `${p.name} joined as ${p.mode}`;
      default: return JSON.stringify(p);
    }
  }

  // ------------------------------------------------------------------ integrations
  $("#hook-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!auth()) { toast("Join first to manage webhooks"); return show("join"); }
    try {
      const h = await api("/api/webhooks", { method: "POST", body: { url: $("#hook-url").value, events: ["*"] } });
      $("#hook-out").innerHTML = `✓ Subscribed. Signing secret (shown once): <code>${esc(h.secret)}</code>`;
    } catch (err) { fail(err); }
  });

  // ------------------------------------------------------------------ boot
  refreshStats();
  loadCountries().catch(() => {});
  loadMapData();
  flushOutbox();
  const start = location.hash.slice(1);
  if (start && $("#view-" + start)) show(start);
})();
