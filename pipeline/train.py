"""Train the WaterPulse breakdown-risk model and score every water point.

Usage: python pipeline/train.py
Inputs : data/raw/wpdx.parquet
Outputs: data/processed/points.parquet, data/processed/model_card.json, models/risk_model.joblib
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.inspection import permutation_importance
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.model_selection import GroupKFold

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from waterpulse_core.features import (CATEGORICAL, NUMERIC, add_features,  # noqa: E402
                                      add_neighbor_features, clean, model_matrix)


def make_model():
    cat_mask = [c in CATEGORICAL for c in CATEGORICAL + NUMERIC]
    return HistGradientBoostingClassifier(
        max_iter=400, learning_rate=0.06, max_leaf_nodes=63, min_samples_leaf=80,
        l2_regularization=1.0, categorical_features=cat_mask, random_state=7,
        early_stopping=True, validation_fraction=0.1)


def main():
    raw = pd.read_parquet(ROOT / "data/raw/wpdx.parquet")
    d = clean(raw)
    print(f"clean rows: {len(d)}")
    d = add_features(d)
    d = add_neighbor_features(d)
    lab = d[d.status_id.isin(["Yes", "No"])].copy()
    y = (lab.status_id == "No").astype(int).to_numpy()
    X = model_matrix(lab)
    # Spatial cross-validation: whole districts are held out, so the model is scored on
    # places it has never seen (much more honest than a random split).
    groups = (lab.clean_country_name + "|" + lab.clean_adm2.fillna("?")).to_numpy()
    oof = np.zeros(len(lab))
    for fold, (tr, te) in enumerate(GroupKFold(n_splits=5).split(X, y, groups)):
        m = make_model().fit(X.iloc[tr], y[tr])
        oof[te] = m.predict_proba(X.iloc[te])[:, 1]
        print(f"fold {fold}: AUC {roc_auc_score(y[te], oof[te]):.3f}")
    base_rate = y.mean()
    # baseline: just use the country breakdown rate
    country_rate = lab.groupby("clean_country_name").status_id.transform(lambda s: (s == "No").mean())
    metrics = {
        "auc": round(roc_auc_score(y, oof), 4),
        "average_precision": round(average_precision_score(y, oof), 4),
        "brier": round(brier_score_loss(y, oof), 4),
        "base_rate": round(float(base_rate), 4),
        "baseline_country_rate_auc": round(roc_auc_score(y, country_rate), 4),
    }
    # How much better than random inspection? Of the top 10% riskiest points, what share are broken?
    top = oof >= np.quantile(oof, 0.9)
    metrics["precision_top10pct"] = round(float(y[top].mean()), 4)
    metrics["lift_top10pct"] = round(float(y[top].mean() / base_rate), 2)
    print(json.dumps(metrics, indent=2))

    model = make_model().fit(X, y)
    sample = np.random.default_rng(0).choice(len(X), size=min(30000, len(X)), replace=False)
    pi = permutation_importance(model, X.iloc[sample], y[sample], scoring="roc_auc",
                                n_repeats=3, random_state=0)
    importance = sorted(zip(X.columns, pi.importances_mean), key=lambda t: -t[1])

    # ---- Score every point *as of today* ----
    now = datetime.now(timezone.utc)
    now_year = now.year + now.timetuple().tm_yday / 365.25
    today = add_features(d.drop(columns=["age", "years_since_rehab"]), as_of_year=now_year)
    p_today = model.predict_proba(model_matrix(today))[:, 1]
    last_broken = (d.status_id == "No").to_numpy()
    # A point last reported broken stays broken unless a repair is reported; we keep a
    # small chance it was fixed without anyone updating the record.
    risk_now = np.where(last_broken, 0.85 + 0.15 * p_today, p_today)
    years_since_report = (now_year - (d.report_date.dt.year + d.report_date.dt.day_of_year / 365.25)).to_numpy()
    # People a repair can realistically restore: WPdx's served_population counts everyone
    # nearby (and overlaps between points), so cap it at the pump's design capacity
    # (usage_cap, e.g. ~300 people for a hand pump, per WPdx/Sphere standards).
    cap = pd.to_numeric(d.usage_cap, errors="coerce").fillna(500).clip(50, 5000)
    served = pd.to_numeric(d.served_population, errors="coerce").fillna(0).clip(lower=0)
    served = np.minimum(served, cap)

    out = pd.DataFrame({
        "id": d.row_id.astype(int), "wpdx_id": d.wpdx_id, "lat": d.lat_deg.round(6), "lon": d.lon_deg.round(6),
        "country": d.clean_country_name, "adm1": d.clean_adm1.fillna(""), "adm2": d.clean_adm2.fillna(""),
        "adm3": d.clean_adm3.fillna(""), "source_type": d.water_source_clean, "tech": d.water_tech_clean,
        "management": d.management_clean, "install_year": d.install_year,
        "last_report": d.report_date.dt.strftime("%Y-%m-%d"), "last_status": d.status_id,
        "years_since_report": np.round(years_since_report, 1),
        "risk": np.round(risk_now, 4), "model_p": np.round(p_today, 4),
        "served_population": served.astype(int),
        "nbr_broken_share": d.nbr_broken_share.round(3),
    })
    out["expected_people_affected"] = np.round(out.risk * out.served_population).astype(int)
    out.to_parquet(ROOT / "data/processed/points.parquet", index=False)

    card = {
        "trained_at": now.isoformat(timespec="seconds"),
        "rows_scored": int(len(out)), "rows_labelled": int(len(lab)),
        "countries": sorted(out.country.unique().tolist()),
        "validation": "5-fold GroupKFold holding out whole districts (adm2)",
        "metrics": metrics,
        "features": CATEGORICAL + NUMERIC,
        "excluded_for_leakage": ["served_population", "pressure", "crucialness", "rehab_priority", "cluster_size"],
        "permutation_importance_auc": [{"feature": f, "importance": round(float(v), 4)} for f, v in importance],
        "data_source": "Water Point Data Exchange (WPdx+), https://www.waterpointdata.org",
    }
    (ROOT / "data/processed/model_card.json").write_text(json.dumps(card, indent=2))
    (ROOT / "models").mkdir(exist_ok=True)
    joblib.dump(model, ROOT / "models/risk_model.joblib")
    print("top features:", importance[:8])
    print(f"scored {len(out)} points; predicted broken now (risk>0.5): {(out.risk > 0.5).sum()}")


if __name__ == "__main__":
    main()
