"""Download the full WPdx+ water point dataset from the open Socrata API (no key needed).

Usage: python pipeline/fetch_data.py [--limit N]
Writes data/raw/wpdx.parquet
"""
import argparse
import io
import sys
import time
from pathlib import Path

import httpx
import pandas as pd

BASE = "https://data.waterpointdata.org/resource/eqje-vguj.csv"
COLUMNS = [
    "row_id", "wpdx_id", "lat_deg", "lon_deg", "report_date", "status_id", "status_clean",
    "water_source_clean", "water_source_category", "water_tech_clean", "facility_type",
    "clean_country_name", "clean_country_id", "clean_adm1", "clean_adm2", "clean_adm3",
    "install_year", "installer", "rehab_year", "management_clean", "pay_clean",
    "distance_to_primary", "distance_to_secondary", "distance_to_tertiary",
    "distance_to_city", "distance_to_town", "water_point_history", "local_population",
    "served_population", "rehab_priority", "crucialness", "pressure", "usage_cap",
    "is_urban", "cluster_size", "source",
]
PAGE = 50_000
OUT = Path(__file__).resolve().parent.parent / "data" / "raw" / "wpdx.parquet"


def fetch_page(client: httpx.Client, offset: int, limit: int) -> pd.DataFrame:
    params = {
        "$select": ",".join(COLUMNS),
        "$where": "is_latest = true",
        "$order": "row_id",
        "$limit": limit,
        "$offset": offset,
    }
    for attempt in range(5):
        try:
            r = client.get(BASE, params=params, timeout=180)
            r.raise_for_status()
            return pd.read_csv(io.StringIO(r.text), low_memory=False)
        except (httpx.HTTPError, pd.errors.ParserError) as e:
            wait = 2 ** attempt * 3
            print(f"  retry {attempt + 1} after error: {e} (sleep {wait}s)", file=sys.stderr)
            time.sleep(wait)
    raise RuntimeError(f"Failed to fetch offset {offset}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None, help="max rows (for quick tests)")
    args = ap.parse_args()
    frames, offset = [], 0
    headers = {"User-Agent": "WaterPulse-open-source/1.0"}
    with httpx.Client(headers=headers, follow_redirects=True) as client:
        while True:
            n = PAGE if args.limit is None else min(PAGE, args.limit - offset)
            if n <= 0:
                break
            df = fetch_page(client, offset, n)
            print(f"offset {offset:>7}: {len(df)} rows")
            if df.empty:
                break
            frames.append(df)
            offset += len(df)
            if len(df) < n:
                break
    data = pd.concat(frames, ignore_index=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    data.to_parquet(OUT, index=False)
    print(f"saved {len(data)} rows -> {OUT}")


if __name__ == "__main__":
    main()
