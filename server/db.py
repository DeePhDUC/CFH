"""SQLite storage. Open-source, zero-config, a single file — easy for any NGO to self-host."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "data" / "waterpulse.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS points (
    id INTEGER PRIMARY KEY,
    wpdx_id TEXT, lat REAL NOT NULL, lon REAL NOT NULL,
    country TEXT, adm1 TEXT, adm2 TEXT, adm3 TEXT,
    source_type TEXT, tech TEXT, management TEXT, install_year REAL,
    last_report TEXT, last_status TEXT, years_since_report REAL,
    risk REAL, model_p REAL, served_population INTEGER,
    nbr_broken_share REAL, expected_people_affected INTEGER,
    verified_at TEXT            -- set when a community report updates the point
);
CREATE INDEX IF NOT EXISTS ix_points_area ON points(country, adm1, adm2);
CREATE INDEX IF NOT EXISTS ix_points_latlon ON points(lat, lon);
CREATE INDEX IF NOT EXISTS ix_points_impact ON points(expected_people_affected DESC);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL, contact TEXT, skills TEXT DEFAULT '',
    mode TEXT NOT NULL DEFAULT 'volunteer',      -- volunteer | paid | both | sponsor
    lat REAL, lon REAL, token TEXT UNIQUE NOT NULL, created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    point_id INTEGER NOT NULL REFERENCES points(id),
    status TEXT NOT NULL,                         -- working | broken
    note TEXT DEFAULT '', reporter TEXT DEFAULT '', channel TEXT NOT NULL DEFAULT 'web',
    user_id INTEGER REFERENCES users(id), created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_reports_point ON reports(point_id);

CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    point_id INTEGER NOT NULL REFERENCES points(id),
    status TEXT NOT NULL DEFAULT 'open',          -- open | in_progress | awaiting_verification | verified | cancelled
    description TEXT DEFAULT '', parts_needed TEXT DEFAULT '',
    est_cost_usd REAL DEFAULT 0, created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL, completed_at TEXT, verified_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_jobs_status ON jobs(status);

CREATE TABLE IF NOT EXISTS job_members (
    job_id INTEGER NOT NULL REFERENCES jobs(id), user_id INTEGER NOT NULL REFERENCES users(id),
    role TEXT NOT NULL DEFAULT 'helper', paid INTEGER NOT NULL DEFAULT 0, joined_at TEXT NOT NULL,
    PRIMARY KEY (job_id, user_id)
);

CREATE TABLE IF NOT EXISTS pledges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES jobs(id), sponsor TEXT NOT NULL,
    amount_usd REAL NOT NULL, status TEXT NOT NULL DEFAULT 'pledged',   -- pledged | released | refunded
    provider TEXT NOT NULL DEFAULT 'manual', user_id INTEGER REFERENCES users(id), created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS payouts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES jobs(id), user_id INTEGER NOT NULL REFERENCES users(id),
    amount_usd REAL NOT NULL, provider TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS verifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES jobs(id), verdict TEXT NOT NULL,   -- working | broken
    verifier TEXT NOT NULL, verifier_key TEXT NOT NULL, note TEXT DEFAULT '', created_at TEXT NOT NULL,
    lat REAL, lon REAL, distance_km REAL,          -- optional GPS: was the verifier at the pump?
    UNIQUE (job_id, verifier_key)
);

-- Photo + GPS evidence attached to a repair (before/after photos, parts receipts)
CREATE TABLE IF NOT EXISTS evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES jobs(id), user_id INTEGER NOT NULL REFERENCES users(id),
    path TEXT NOT NULL, note TEXT DEFAULT '', lat REAL, lon REAL, distance_km REAL,
    by_team INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_evidence_job ON evidence(job_id);

CREATE TABLE IF NOT EXISTS webhooks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT NOT NULL, events TEXT NOT NULL, secret TEXT NOT NULL,
    owner_id INTEGER REFERENCES users(id), created_at TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1
);

-- Append-only public ledger: every report, pledge, payout and verification. Transparency builds trust.
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    type TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: str | os.PathLike | None = None):
        self.path = str(path or os.environ.get("WATERPULSE_DB", DEFAULT_DB))
        self._lock = threading.RLock()
        self._local = threading.local()
        with self.conn() as c:
            c.executescript(SCHEMA)
            self._migrate(c)

    @staticmethod
    def _migrate(c: sqlite3.Connection):
        """Add columns introduced after a database was first created (SQLite has no IF NOT EXISTS for columns)."""
        have = {r[1] for r in c.execute("PRAGMA table_info(verifications)")}
        for col in ("lat", "lon", "distance_km"):
            if col not in have:
                c.execute(f"ALTER TABLE verifications ADD COLUMN {col} REAL")
        c.commit()

    def _connect(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        return c

    @contextmanager
    def conn(self):
        c = getattr(self._local, "c", None)
        if c is None:
            c = self._local.c = self._connect()
        yield c

    @contextmanager
    def tx(self):
        """Serialized write transaction."""
        with self._lock, self.conn() as c:
            try:
                c.execute("BEGIN IMMEDIATE")
                yield c
                c.execute("COMMIT")
            except Exception:
                c.execute("ROLLBACK")
                raise

    def query(self, sql: str, params=()) -> list[dict]:
        with self.conn() as c:
            return [dict(r) for r in c.execute(sql, params).fetchall()]

    def one(self, sql: str, params=()) -> dict | None:
        with self.conn() as c:
            r = c.execute(sql, params).fetchone()
            return dict(r) if r else None


def log_event(c: sqlite3.Connection, type_: str, payload: dict) -> dict:
    ev = {"type": type_, "payload": payload, "created_at": now_iso()}
    cur = c.execute("INSERT INTO events(type, payload, created_at) VALUES (?,?,?)",
                    (type_, json.dumps(payload), ev["created_at"]))
    ev["id"] = cur.lastrowid
    return ev
