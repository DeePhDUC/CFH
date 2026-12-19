"""Load scored water points into the SQLite database used by the server.

Usage: python pipeline/load_db.py [--country "Sierra Leone"] [--db path]
Existing community data (reports, jobs, users, ...) is preserved; points are refreshed,
but points that the community has verified keep their verified status.
"""
import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from server.db import Database  # noqa: E402

COLS = ["id", "wpdx_id", "lat", "lon", "country", "adm1", "adm2", "adm3", "source_type", "tech",
        "management", "install_year", "last_report", "last_status", "years_since_report", "risk",
        "model_p", "served_population", "nbr_broken_share", "expected_people_affected"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--country", action="append", help="only load these countries (repeatable)")
    ap.add_argument("--db", default=None)
    ap.add_argument("--points", default=str(ROOT / "data/processed/points.parquet"))
    args = ap.parse_args()
    df = pd.read_parquet(args.points)
    if args.country:
        df = df[df.country.isin(args.country)]
    db = Database(args.db)
    rows = df[COLS].astype(object).where(df[COLS].notna(), None).itertuples(index=False, name=None)
    placeholders = ",".join("?" * len(COLS))
    updates = ",".join(f"{c}=excluded.{c}" for c in COLS if c != "id")
    with db.tx() as c:
        c.executemany(
            f"INSERT INTO points({','.join(COLS)}) VALUES ({placeholders}) "
            f"ON CONFLICT(id) DO UPDATE SET {updates} WHERE points.verified_at IS NULL",
            rows,
        )
    n = db.one("SELECT COUNT(*) n FROM points")["n"]
    print(f"loaded {len(df)} points; database now has {n} points -> {db.path}")


if __name__ == "__main__":
    main()
