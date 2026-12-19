/* WaterPulse project site: renders the real data exported by pipeline/build_site.py. */
(() => {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmt = (n) => (n == null ? "–" : Number(n).toLocaleString("en-US"));
  const pct = (x) => `${Math.round(x * 100)}%`;
  const get = (o, path) => path.split(".").reduce((a, k) => (a == null ? a : a[k]), o);
  const load = (f) => fetch(`data/${f}`).then((r) => { if (!r.ok) throw new Error(f); return r.json(); });
  const riskColor = (r) => (r >= 0.7 ? "#c62828" : r >= 0.3 ? "#f0a020" : "#2e9d5b");
  const NICE = {
    nbr_broken_share: "Nearby points broken", clean_country_name: "Country", pay_clean: "Payment / user fees",
    management_clean: "Who manages it", water_tech_clean: "Pump technology", log_local_pop: "Local population",
    water_source_clean: "Water source", years_since_rehab: "Years since installed / repaired", age: "Age",
    log_dist_town: "Distance to town", log_dist_city: "Distance to city", prior_broken_share: "Past breakdowns",
    usage_cap: "Design capacity", prior_reports: "Number of past inspections", nbr_count_5km: "Points within 5 km",
  };

  Promise.all([load("stats.json"), load("model.json"), load("countries.json"), load("districts.json")])
    .then(([stats, model, countries, districts]) => {
      document.querySelectorAll("[data-stat]").forEach((el) => {
        const v = get(stats, el.dataset.stat);
        el.textContent = typeof v === "number" && !el.dataset.stat.endsWith("pct") && el.dataset.stat !== "median_years_since_report" ? fmt(v) : v ?? "–";
      });
      document.querySelectorAll("[data-model]").forEach((el) => {
        const v = model[el.dataset.model];
        el.textContent = typeof v === "number" ? fmt(v) : v ?? "–";
      });
      document.querySelectorAll("[data-metric]").forEach((el) => {
        const v = model.metrics[el.dataset.metric];
        el.textContent = "pct" in el.dataset ? pct(v) : v;
      });
      const top = model.permutation_importance_auc.slice(0, 8);
      const max = Math.max(...top.map((t) => t.importance));
      $("#importance").innerHTML = top.map((t) => `<li><span>${esc(NICE[t.feature] || t.feature)}</span><i style="width:${Math.max(2, (100 * t.importance) / max)}%"></i><small>${t.importance.toFixed(3)}</small></li>`).join("");
      $("#leakage").innerHTML = model.excluded_for_leakage.map((f) => `<code>${esc(f)}</code>`).join(" ");

      $("#countries tbody").innerHTML = countries.map((c) => `<tr><td>${esc(c.country)}</td><td class="n">${fmt(c.points)}</td><td class="n">${fmt(c.reported_broken)}</td><td class="n">${fmt(c.likely_broken)}</td><td class="n">${c.stale_pct}%</td><td class="n">${fmt(c.people_at_risk)}</td></tr>`).join("");

      const sel = $("#district-country");
      [...new Set(districts.map((d) => d.country))].sort().forEach((c) => sel.insertAdjacentHTML("beforeend", `<option>${esc(c)}</option>`));
      const renderDistricts = () => {
        const rows = districts.filter((d) => !sel.value || d.country === sel.value).slice(0, 25);
        $("#districts tbody").innerHTML = rows.map((d, i) => `<tr><td>${i + 1}</td><td><a href="#map-section" data-lat="${d.lat}" data-lon="${d.lon}">${esc(d.adm2)}</a></td><td>${esc(d.adm1)}</td><td>${esc(d.country)}</td><td class="n">${fmt(d.points)}</td><td class="n">${fmt(d.likely_broken)}</td><td class="n">${fmt(d.people_at_risk)}</td></tr>`).join("");
        document.querySelectorAll("#districts a[data-lat]").forEach((a) => a.addEventListener("click", () => map.setView([+a.dataset.lat, +a.dataset.lon], 9)));
      };
      sel.addEventListener("change", renderDistricts);
      renderDistricts();
    })
    .catch((e) => console.error("Could not load site data", e));

  const map = L.map("map", { preferCanvas: true, worldCopyJump: true, scrollWheelZoom: false }).setView([6, 15], 3);
  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 12, attribution: "© OpenStreetMap contributors" }).addTo(map);
  map.on("focus", () => map.scrollWheelZoom.enable());
  load("grid.json").then((g) => {
    const maxN = Math.max(...g.rows.map((r) => r[2]));
    for (const [lat, lon, n, risk, broken, people] of g.rows) {
      L.circleMarker([lat, lon], { radius: 2 + 9 * Math.sqrt(n / maxN), stroke: false, fillColor: riskColor(risk), fillOpacity: 0.75 })
        .bindPopup(`<b>${fmt(n)}</b> water points<br>${fmt(broken)} likely broken today<br>average risk ${pct(risk)}<br>~${fmt(people)} people relying on likely-broken points`)
        .addTo(map);
    }
  });
})();
