"""Feature engineering for WaterPulse.

Leakage note: WPdx's `served_population`, `pressure`, `crucialness`, `rehab_priority` and
`cluster_size` are derived *after* functionality is known (e.g. for broken points
served_population == people who would regain access). They must NOT be model inputs.
We only use them afterwards to estimate impact.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
from sklearn.neighbors import BallTree

CATEGORICAL = ["water_source_clean", "water_tech_clean", "management_clean", "pay_clean",
               "clean_country_name", "is_urban"]
NUMERIC = ["age", "years_since_rehab", "log_dist_primary", "log_dist_secondary",
           "log_dist_tertiary", "log_dist_city", "log_dist_town", "log_local_pop",
           "usage_cap", "prior_reports", "prior_broken_share", "nbr_broken_share",
           "nbr_count_5km", "install_year_missing"]
EARTH_KM = 6371.0


def _history_features(h: str | None, latest_date: pd.Timestamp | None):
    """Count earlier observations (before the latest report) in the WPdx history JSON."""
    if not isinstance(h, str) or not h:
        return 0, np.nan
    try:
        obs = json.loads(h)
    except (ValueError, TypeError):
        return 0, np.nan
    prior = []
    for date, v in obs.items():
        try:
            dt = pd.Timestamp(date)
        except (ValueError, TypeError):
            continue
        if latest_date is not None and not pd.isna(latest_date) and dt >= latest_date:
            continue
        s = (v or {}).get("status_id")
        if s in ("Yes", "No"):
            prior.append(s == "No")
    if not prior:
        return 0, np.nan
    return len(prior), float(np.mean(prior))


def clean(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy()
    d = d[d.lat_deg.between(-90, 90) & d.lon_deg.between(-180, 180)]
    d = d[~((d.lat_deg == 0) & (d.lon_deg == 0))]
    d["report_date"] = pd.to_datetime(d.report_date, errors="coerce")
    d.loc[d.report_date.dt.year < 1980, "report_date"] = pd.NaT
    iy = pd.to_numeric(d.install_year, errors="coerce")
    ry = pd.to_numeric(d.rehab_year, errors="coerce")
    max_year = pd.Timestamp.now().year
    d["install_year"] = iy.where(iy.between(1940, max_year))
    d["rehab_year"] = ry.where(ry.between(1940, max_year))
    d["is_urban"] = d.is_urban.astype(str)
    for c in CATEGORICAL:
        d[c] = d[c].fillna("Unknown").astype(str)
    return d.reset_index(drop=True)


def add_features(d: pd.DataFrame, as_of_year: float | None = None) -> pd.DataFrame:
    """Add model features. If as_of_year is given, ages are computed as of that year
    (used to project risk to *today*); otherwise as of each record's report date."""
    d = d.copy()
    ref_year = (d.report_date.dt.year + d.report_date.dt.day_of_year / 365.25) if as_of_year is None \
        else pd.Series(as_of_year, index=d.index, dtype=float)
    ref_year = ref_year.fillna(ref_year.median() if as_of_year is None else as_of_year)
    d["age"] = (ref_year - d.install_year).clip(0, 80)
    last_work = d.rehab_year.fillna(d.install_year)
    d["years_since_rehab"] = (ref_year - last_work).clip(0, 80)
    d["install_year_missing"] = d.install_year.isna().astype(int)
    for src, dst in [("distance_to_primary", "log_dist_primary"), ("distance_to_secondary", "log_dist_secondary"),
                     ("distance_to_tertiary", "log_dist_tertiary"), ("distance_to_city", "log_dist_city"),
                     ("distance_to_town", "log_dist_town"), ("local_population", "log_local_pop")]:
        d[dst] = np.log1p(pd.to_numeric(d[src], errors="coerce").clip(lower=0))
    d["usage_cap"] = pd.to_numeric(d.usage_cap, errors="coerce")
    if "prior_reports" not in d:
        hist = [_history_features(h, r) for h, r in zip(d.water_point_history, d.report_date)]
        d["prior_reports"] = [h[0] for h in hist]
        d["prior_broken_share"] = [h[1] for h in hist]
    return d


def add_neighbor_features(d: pd.DataFrame, k: int = 10, radius_km: float = 5.0) -> pd.DataFrame:
    """Share of the k nearest *other* labelled water points within radius that were broken.
    Breakdowns cluster (same aquifer, same spare-parts supply chain, same mechanic)."""
    d = d.copy()
    labelled = d[d.status_id.isin(["Yes", "No"])]
    coords_l = np.radians(labelled[["lat_deg", "lon_deg"]].to_numpy())
    broken = (labelled.status_id == "No").to_numpy().astype(float)
    tree = BallTree(coords_l, metric="haversine")
    coords = np.radians(d[["lat_deg", "lon_deg"]].to_numpy())
    dist, idx = tree.query(coords, k=min(k + 1, len(labelled)))
    dist_km = dist * EARTH_KM
    # drop self-matches (distance 0 to the same row) — use row identity, not just distance
    labelled_rowpos = labelled.index.to_numpy()
    self_mask = labelled_rowpos[idx] == d.index.to_numpy()[:, None]
    valid = (~self_mask) & (dist_km <= radius_km)
    # keep at most k neighbours
    valid &= np.cumsum(valid, axis=1) <= k
    vals = np.where(valid, broken[idx], np.nan)
    cnt = valid.sum(axis=1)
    with np.errstate(invalid="ignore"):
        d["nbr_broken_share"] = np.where(cnt > 0, np.nansum(vals, axis=1) / np.maximum(cnt, 1), np.nan)
    d["nbr_count_5km"] = cnt
    return d


def model_matrix(d: pd.DataFrame) -> pd.DataFrame:
    X = d[CATEGORICAL + NUMERIC].copy()
    for c in CATEGORICAL:
        X[c] = X[c].astype("category")
    return X
