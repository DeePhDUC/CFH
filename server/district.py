"""Printable district action sheet.

Many district water offices plan on paper and have unreliable internet. This renders a
single self-contained HTML page (prints cleanly to A4 / PDF) with the numbers, the repair
priority list, the preventive-maintenance list and open jobs for one area.
"""
from __future__ import annotations

from datetime import date
from html import escape


def _area(country, adm1, adm2) -> str:
    return ", ".join(x for x in (adm2, adm1, country) if x) or "All countries"


def _n(v) -> str:
    return "–" if v is None else f"{int(round(v)):,}"


def _rows(items, cols) -> str:
    if not items:
        return '<tr><td colspan="%d" class="muted">None</td></tr>' % len(cols)
    out = []
    for i, it in enumerate(items, 1):
        cells = [f"<td>{i}</td>"]
        for key, fmt in cols[1:]:
            cells.append(f"<td>{escape(fmt(it.get(key)) if fmt else str(it.get(key) or ''))}</td>")
        out.append("<tr>" + "".join(cells) + "</tr>")
    return "\n".join(out)


def render(*, country, adm1, adm2, stats: dict, priorities: list, maintenance: list, jobs: list, inspect: list,
           base_url: str) -> str:
    area = _area(country, adm1, adm2)
    pct = lambda v: f"{round((v or 0) * 100)}%"  # noqa: E731
    place = lambda v: v or ""  # noqa: E731
    pcols = [("#", None), ("id", str), ("adm3", place), ("tech", place), ("last_report", place),
             ("risk", pct), ("expected_people_affected", _n), ("lat", lambda v: f"{v:.5f}"),
             ("lon", lambda v: f"{v:.5f}")]
    mcols = [("#", None), ("id", str), ("adm3", place), ("tech", place), ("install_year", lambda v: _n(v) if v else "?"),
             ("risk", pct), ("served_population", _n)]
    icols = [("#", None), ("id", str), ("adm3", place), ("tech", place), ("last_report", place),
             ("risk", pct), ("served_population", _n)]
    jcols = [("#", None), ("id", str), ("point_id", str), ("adm3", place), ("status", lambda v: (v or "").replace("_", " ")),
             ("members", str), ("pledged_usd", lambda v: f"${v or 0:,.0f}")]
    head = lambda cols, labels: "<tr>" + "".join(f"<th>{l}</th>" for l in labels) + "</tr>"  # noqa: E731,E741
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>District sheet: {escape(area)}</title>
<style>
 body{{font:13px/1.4 system-ui,sans-serif;color:#111;max-width:960px;margin:24px auto;padding:0 16px}}
 h1{{font-size:20px;margin:0}} h2{{font-size:15px;margin:22px 0 6px;border-bottom:2px solid #0b5cad;padding-bottom:2px}}
 .muted{{color:#666}} .kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px;margin:12px 0}}
 .kpis div{{border:1px solid #ccc;border-radius:6px;padding:8px}} .kpis b{{display:block;font-size:18px}}
 table{{width:100%;border-collapse:collapse}} th,td{{text-align:left;padding:3px 6px;border-bottom:1px solid #ddd}}
 th{{background:#f1f5fa}} .check{{width:70px}} .noprint{{margin:12px 0}}
 @media print{{.noprint{{display:none}} body{{margin:0}} h2{{break-after:avoid}} tr{{break-inside:avoid}}}}
</style></head><body>
<div class="noprint"><button onclick="window.print()">Print / save as PDF</button></div>
<h1>WaterPulse district action sheet: {escape(area)}</h1>
<p class="muted">Generated {date.today().isoformat()} from open WPdx+ data, the WaterPulse risk model and community reports. Live: {escape(base_url)}</p>
<div class="kpis">
 <div><b>{_n(stats.get('points'))}</b>water points</div>
 <div><b>{_n(stats.get('likely_broken_now'))}</b>likely broken now</div>
 <div><b>{_n(stats.get('people_at_risk'))}</b>people relying on them</div>
 <div><b>{_n(stats.get('stale_over_5y'))}</b>not checked in 5+ years</div>
</div>
<h2>1. Repair first (most people regain water)</h2>
<p class="muted">Risk = chance the point is broken today. People = risk × people served (capped at design capacity). Tick when visited.</p>
<table>{head(pcols, ['#', 'Point', 'Village/area', 'Type', 'Last checked', 'Risk', 'People', 'Lat', 'Lon'])}
{_rows(priorities, pcols)}</table>
<h2>2. Service before they fail (preventive maintenance)</h2>
<p class="muted">Last reported working but at high risk. A visit by a pump minder usually costs far less than a repair after a breakdown.</p>
<table>{head(mcols, ['#', 'Point', 'Village/area', 'Type', 'Installed', 'Risk', 'People served'])}
{_rows(maintenance, mcols)}</table>
<h2>3. Check first (smart inspection)</h2>
<p class="muted">The model is least sure about these. One visit each settles the question for the most people, instead of re-surveying every point.</p>
<table>{head(icols, ['#', 'Point', 'Village/area', 'Type', 'Last checked', 'Risk', 'People served'])}
{_rows(inspect, icols)}</table>
<h2>4. Active community repair jobs</h2>
<table>{head(jcols, ['#', 'Job', 'Point', 'Village/area', 'Status', 'Team', 'Pledged'])}
{_rows(jobs, jcols)}</table>
<h2>Report back</h2>
<p>SMS: <b>BROKEN &lt;point&gt;</b> / <b>WORKING &lt;point&gt;</b> to your WaterPulse number · USSD menu · web app · KoboToolbox form.</p>
<p class="muted">Open source (MIT). Data: Water Point Data Exchange (waterpointdata.org) and original government/NGO sources.</p>
</body></html>"""
