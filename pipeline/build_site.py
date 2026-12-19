"""Build the static project website (GitHub Pages) from the real, committed data.

Usage: python pipeline/build_site.py [--out _site]

Every number on the site is computed here from data/processed/points.parquet (440k scored
WPdx+ water points) and data/processed/model_card.json (held-out validation metrics), using
the same definitions as the API (likely broken = risk >= 0.5; stale = not checked in 5+ years;
people relying on likely-broken points = their served population, capped at design capacity).
"""
from __future__ import annotations

import argparse
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
SITE_SRC = ROOT / "site"
GRID_DEG = 0.2


def r(x, nd=3):
    return None if pd.isna(x) else round(float(x), nd)


def build(out: Path):
    d = pd.read_parquet(ROOT / "data/processed/points.parquet")
    card = json.loads((ROOT / "data/processed/model_card.json").read_text())
    d["likely_broken"] = d.risk >= 0.5
    d["stale"] = d.years_since_report > 5
    d["people_at_risk"] = d.served_population.where(d.likely_broken, 0).fillna(0)

    m = card["metrics"]
    random_visits, targeted_visits = round(100 / m["base_rate"]), round(100 / m["precision_top10pct"])
    stats = {
        "points": int(len(d)),
        "countries": int(d.country.nunique()),
        "reported_broken": int((d.last_status == "No").sum()),
        "likely_broken_now": int(d.likely_broken.sum()),
        "stale_over_5y": int(d.stale.sum()),
        "stale_pct": round(100 * d.stale.mean(), 1),
        "people_at_risk": int(d.people_at_risk.sum()),
        "median_years_since_report": r(d.years_since_report.median(), 1),
        "inspection": {"random_visits": random_visits, "targeted_visits": targeted_visits,
                       "wasted_visits_avoided_pct": round(100 * (1 - targeted_visits / random_visits))},
        "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
    }

    countries = (d.groupby("country")
                 .agg(points=("id", "size"), likely_broken=("likely_broken", "sum"),
                      people_at_risk=("people_at_risk", "sum"), stale=("stale", "sum"),
                      reported_broken=("last_status", lambda s: int((s == "No").sum())))
                 .sort_values("people_at_risk", ascending=False).reset_index())
    countries["stale_pct"] = (100 * countries.stale / countries.points).round(1)

    districts = (d[d.adm2.fillna("") != ""].groupby(["country", "adm1", "adm2"])
                 .agg(points=("id", "size"), likely_broken=("likely_broken", "sum"),
                      people_at_risk=("people_at_risk", "sum"), avg_risk=("risk", "mean"),
                      lat=("lat", "mean"), lon=("lon", "mean"))
                 .sort_values("people_at_risk", ascending=False).head(100).reset_index())

    gy = ((d.lat + 90) // GRID_DEG).astype(int)
    gx = ((d.lon + 180) // GRID_DEG).astype(int)
    g = (d.assign(gy=gy, gx=gx).groupby(["gy", "gx"])
         .agg(n=("id", "size"), avg_risk=("risk", "mean"), broken=("likely_broken", "sum"),
              people=("people_at_risk", "sum")).reset_index())
    grid = [[round(row.gy * GRID_DEG - 90 + GRID_DEG / 2, 3), round(row.gx * GRID_DEG - 180 + GRID_DEG / 2, 3),
             int(row.n), round(float(row.avg_risk), 3), int(row.broken), int(row.people)]
            for row in g.itertuples()]

    model = {k: card[k] for k in ("rows_labelled", "rows_scored", "validation", "metrics",
                                  "excluded_for_leakage", "permutation_importance_auc", "data_source")
             if k in card}

    shutil.rmtree(out, ignore_errors=True)
    shutil.copytree(SITE_SRC, out)
    shutil.copytree(ROOT / "static/vendor/leaflet", out / "vendor/leaflet")
    for name in ("1-map.png", "3-plan.png", "6-job.png", "14-evidence.png", "13-district-sheet.png", "9-mobile-fr.png"):
        src = ROOT / "docs/screenshots" / name
        if src.exists():
            (out / "img").mkdir(exist_ok=True)
            shutil.copy(src, out / "img" / name)
    data = out / "data"
    data.mkdir(exist_ok=True)

    def dump(name, obj):
        (data / name).write_text(json.dumps(obj, separators=(",", ":")))

    dump("stats.json", stats)
    dump("countries.json", json.loads(countries.drop(columns="stale").to_json(orient="records")))
    dump("districts.json", json.loads(districts.round({"avg_risk": 3, "lat": 4, "lon": 4}).to_json(orient="records")))
    dump("grid.json", {"cell": GRID_DEG, "fields": ["lat", "lon", "n", "avg_risk", "likely_broken", "people"],
                       "rows": grid})
    dump("model.json", model)
    (out / ".nojekyll").write_text("")
    print(f"site built in {out}: {len(grid)} map cells, {len(countries)} countries, {len(districts)} districts")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "_site"))
    build(Path(ap.parse_args().out))
