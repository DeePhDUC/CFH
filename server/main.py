"""WaterPulse API + web app.

Run:  uvicorn server.main:app --reload     (interactive API docs at /docs)
"""
from __future__ import annotations

import csv
import hashlib
import io
import ipaddress
import json
import math
import os
import secrets
import socket
import time
import uuid
from collections import defaultdict, deque
from pathlib import Path
from urllib.parse import urlparse

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import district, evidence, payments, ussd, webhooks
from .db import Database, log_event, now_iso
from .routing import plan_route
from .sms import HELP_TEXT, mask_phone, parse_sms

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
MODEL_CARD = ROOT / "data" / "processed" / "model_card.json"
VERIFICATIONS_REQUIRED = int(os.environ.get("WATERPULSE_VERIFICATIONS_REQUIRED", "2"))
ACTIVE_JOB = ("open", "in_progress", "awaiting_verification")
MAX_VERIFY_KM = float(os.environ.get("WATERPULSE_MAX_VERIFY_KM", "2"))   # GPS must be this close to the pump
REQUIRE_GPS = bool(os.environ.get("WATERPULSE_REQUIRE_GPS"))            # make on-site GPS mandatory to verify
UPLOADS = Path(os.environ.get("WATERPULSE_UPLOADS", ROOT / "data" / "uploads"))
OSRM_URL = os.environ.get("WATERPULSE_OSRM_URL", "").rstrip("/")         # optional road routing, e.g. self-hosted OSRM

app = FastAPI(
    title="WaterPulse API",
    version="1.0.0",
    description="Open API for predicting, reporting and fixing broken rural water points. "
                "Data: Water Point Data Exchange (WPdx+). License: MIT.",
)
db = Database()


def get_db() -> Database:
    return db


# ---------------------------------------------------------------- helpers
_hits: dict[str, deque] = defaultdict(deque)


def rate_limit(request: Request, limit: int = 30, window: float = 60.0):
    """Tiny in-memory limiter for write endpoints (deters spam; use a proxy limiter at scale)."""
    if os.environ.get("WATERPULSE_DISABLE_RATE_LIMIT"):
        return
    key = request.client.host if request.client else "?"
    q, t = _hits[key], time.monotonic()
    while q and t - q[0] > window:
        q.popleft()
    if len(q) >= limit:
        raise HTTPException(429, "Too many requests, slow down")
    q.append(t)


def current_user(authorization: str | None = Header(default=None), d: Database = Depends(get_db)) -> dict:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Sign up first (POST /api/users) and send 'Authorization: Bearer <token>'")
    u = d.one("SELECT * FROM users WHERE token = ?", (authorization[7:].strip(),))
    if not u:
        raise HTTPException(401, "Invalid token")
    return u


def optional_user(authorization: str | None = Header(default=None), d: Database = Depends(get_db)) -> dict | None:
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    return d.one("SELECT * FROM users WHERE token = ?", (authorization[7:].strip(),))


def public_user(u: dict) -> dict:
    return {k: u[k] for k in ("id", "name", "skills", "mode", "created_at")}


def emit(background: BackgroundTasks, d: Database, event: dict):
    hooks = d.query("SELECT * FROM webhooks WHERE active = 1")
    if webhooks.matching(hooks, event["type"]):
        background.add_task(webhooks.deliver, hooks, event)


def get_point(d: Database, point_id: int) -> dict:
    p = d.one("SELECT * FROM points WHERE id = ?", (point_id,))
    if not p:
        raise HTTPException(404, f"Water point {point_id} not found")
    return p


def apply_status(c, point: dict, status: str):
    """Update a point after a trusted observation (community report or verified repair)."""
    if status == "broken":
        risk, last = 1.0, "No"
    else:
        risk, last = round((point["model_p"] or 0.2) * 0.25, 4), "Yes"
    c.execute(
        "UPDATE points SET risk=?, last_status=?, last_report=?, years_since_report=0, verified_at=?, "
        "expected_people_affected=CAST(ROUND(? * served_population) AS INTEGER) WHERE id=?",
        (risk, last, now_iso()[:10], now_iso(), risk, point["id"]),
    )


def area_filter(country, adm1, adm2, prefix="") -> tuple[str, list]:
    where, params = [], []
    for col, val in (("country", country), ("adm1", adm1), ("adm2", adm2)):
        if val:
            where.append(f"{prefix}{col} = ?")
            params.append(val)
    return (" AND ".join(where) or "1=1"), params


def safe_webhook_url(url: str) -> str:
    """Block SSRF: only public http(s) hosts unless explicitly allowed (local development)."""
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise HTTPException(422, "Webhook URL must be http(s)")
    if os.environ.get("WATERPULSE_ALLOW_PRIVATE_WEBHOOKS"):
        return url
    try:
        infos = socket.getaddrinfo(u.hostname, None)
    except socket.gaierror:
        raise HTTPException(422, "Webhook host does not resolve")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise HTTPException(422, "Webhook URL must point to a public host")
    return url


# ---------------------------------------------------------------- data & model
@app.get("/api/stats", tags=["data"])
def stats(country: str | None = None, d: Database = Depends(get_db)):
    where, params = area_filter(country, None, None)
    s = d.one(f"""SELECT COUNT(*) points,
                    SUM(last_status='No') reported_broken,
                    SUM(risk >= 0.5) likely_broken_now,
                    SUM(CASE WHEN risk >= 0.5 THEN served_population ELSE 0 END) people_at_risk,
                    SUM(years_since_report > 5) stale_over_5y,
                    COUNT(DISTINCT country) countries
                  FROM points WHERE {where}""", params)
    c = d.one("""SELECT
                   (SELECT COUNT(*) FROM reports) reports,
                   (SELECT COUNT(*) FROM users WHERE mode != 'sponsor') volunteers,
                   (SELECT COUNT(*) FROM jobs WHERE status IN ('open','in_progress','awaiting_verification')) active_jobs,
                   (SELECT COUNT(*) FROM jobs WHERE status = 'verified') verified_repairs,
                   (SELECT COALESCE(SUM(p.served_population),0) FROM jobs j JOIN points p ON p.id=j.point_id
                      WHERE j.status='verified') people_restored,
                   (SELECT COALESCE(SUM(amount_usd),0) FROM pledges) pledged_usd,
                   (SELECT COALESCE(SUM(amount_usd),0) FROM payouts) paid_out_usd""")
    return {**{k: (v or 0) for k, v in s.items()}, **c}


@app.get("/api/countries", tags=["data"])
def countries(d: Database = Depends(get_db)):
    return d.query("""SELECT country, COUNT(*) points, SUM(risk >= 0.5) likely_broken,
                         SUM(CASE WHEN risk >= 0.5 THEN served_population ELSE 0 END) people_at_risk,
                         AVG(lat) lat, AVG(lon) lon
                      FROM points GROUP BY country ORDER BY points DESC""")


@app.get("/api/regions", tags=["data"])
def regions(country: str, adm1: str | None = None, d: Database = Depends(get_db)):
    """Districts ranked by people likely without water — where should money go first?"""
    level = "adm2" if adm1 else "adm1"
    where, params = area_filter(country, adm1, None)
    return d.query(f"""SELECT {level} name, COUNT(*) points, SUM(risk >= 0.5) likely_broken,
                         SUM(CASE WHEN risk >= 0.5 THEN served_population ELSE 0 END) people_at_risk,
                         ROUND(AVG(risk), 3) avg_risk, AVG(lat) lat, AVG(lon) lon
                       FROM points WHERE {where} AND {level} != ''
                       GROUP BY {level} ORDER BY people_at_risk DESC""", params)


@app.get("/api/grid", tags=["data"])
def grid(min_lat: float, min_lon: float, max_lat: float, max_lon: float,
         cell: float = Query(0.25, gt=0.001, le=5), d: Database = Depends(get_db)):
    """Aggregated heat-map cells for zoomed-out map views."""
    rows = d.query("""SELECT CAST((lat + 90) / ? AS INTEGER) gy, CAST((lon + 180) / ? AS INTEGER) gx,
                        COUNT(*) n, ROUND(AVG(risk), 3) avg_risk, SUM(risk >= 0.5) likely_broken,
                        SUM(CASE WHEN risk >= 0.5 THEN served_population ELSE 0 END) people
                      FROM points WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?
                      GROUP BY gy, gx""", (cell, cell, min_lat, max_lat, min_lon, max_lon))
    for r in rows:
        r["lat"] = round(r.pop("gy") * cell - 90 + cell / 2, 5)
        r["lon"] = round(r.pop("gx") * cell - 180 + cell / 2, 5)
    return {"cell": cell, "cells": rows}


@app.get("/api/points", tags=["data"])
def points(min_lat: float, min_lon: float, max_lat: float, max_lon: float,
           min_risk: float = 0.0, limit: int = Query(8000, le=20000), d: Database = Depends(get_db)):
    """Compact rows for the map: [id, lat, lon, risk, served_population, last_status]."""
    rows = d.query("""SELECT id, lat, lon, risk, served_population, last_status FROM points
                      WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ? AND risk >= ?
                      ORDER BY expected_people_affected DESC LIMIT ?""",
                   (min_lat, max_lat, min_lon, max_lon, min_risk, limit))
    return {"fields": ["id", "lat", "lon", "risk", "served", "status"],
            "rows": [list(r.values()) for r in rows], "truncated": len(rows) == limit}


@app.get("/api/points/{point_id}", tags=["data"])
def point_detail(point_id: int, d: Database = Depends(get_db)):
    p = get_point(d, point_id)
    p["reports"] = d.query("SELECT id, status, note, reporter, channel, created_at FROM reports "
                           "WHERE point_id=? ORDER BY id DESC LIMIT 20", (point_id,))
    p["jobs"] = d.query("SELECT id, status, est_cost_usd, created_at FROM jobs WHERE point_id=? ORDER BY id DESC",
                        (point_id,))
    return p


@app.get("/api/priorities", tags=["data"])
def priorities(country: str | None = None, adm1: str | None = None, adm2: str | None = None,
               limit: int = Query(50, le=500), d: Database = Depends(get_db)):
    """Repairs ranked by expected people who regain water (risk × people served)."""
    where, params = area_filter(country, adm1, adm2)
    return d.query(f"""SELECT id, lat, lon, country, adm1, adm2, adm3, tech, source_type, install_year,
                         last_status, last_report, years_since_report, risk, served_population,
                         expected_people_affected
                       FROM points WHERE {where} AND risk >= 0.5
                       ORDER BY expected_people_affected DESC LIMIT ?""", params + [limit])


@app.get("/api/maintenance", tags=["data"])
def maintenance(country: str | None = None, adm1: str | None = None, adm2: str | None = None,
                limit: int = Query(50, le=500), d: Database = Depends(get_db)):
    """Preventive maintenance: points last reported *working* that are most likely to fail next,
    ranked by risk × people served. Servicing a pump before it breaks is far cheaper than a repair."""
    where, params = area_filter(country, adm1, adm2)
    return d.query(f"""SELECT id, lat, lon, country, adm1, adm2, adm3, tech, source_type, install_year,
                         last_report, years_since_report, risk, served_population,
                         CAST(ROUND(risk * served_population) AS INTEGER) expected_people_affected
                       FROM points WHERE {where} AND last_status = 'Yes' AND risk >= 0.3
                       ORDER BY risk * served_population DESC LIMIT ?""", params + [limit])


class RouteRequest(BaseModel):
    start_lat: float = Field(ge=-90, le=90)
    start_lon: float = Field(ge=-180, le=180)
    max_km: float = Field(120, gt=1, le=1000, description="Driving budget for the day, round trip")
    max_stops: int = Field(6, ge=1, le=25, description="Repairs one crew can do in a day")
    min_risk: float = Field(0.5, ge=0, le=1)
    mode: str = Field("repair", pattern="^(repair|inspect)$",
                      description="repair: fix likely-broken points; inspect: check the most uncertain points")


# Value of information for one inspection: people served × 4·p·(1−p). It peaks when the
# model is least sure (p = 0.5) and is ~0 when the answer is already known. Points a person
# has checked recently are skipped. This is what turns blind surveys into targeted ones.
INSPECT_VALUE = "CAST(ROUND(served_population * 4 * risk * (1 - risk)) AS INTEGER)"


@app.get("/api/inspect", tags=["planning"])
def inspect_priorities(country: str | None = None, adm1: str | None = None, adm2: str | None = None,
                       limit: int = Query(50, le=500), d: Database = Depends(get_db)):
    """Smart inspection list: the checks that teach us the most, weighted by people served.
    Use it to replace blanket re-surveys of every water point."""
    where, params = area_filter(country, adm1, adm2)
    return d.query(f"""SELECT id, lat, lon, country, adm1, adm2, adm3, tech, last_status, last_report,
                         years_since_report, risk, served_population, {INSPECT_VALUE} information_value
                       FROM points WHERE {where} AND verified_at IS NULL AND risk BETWEEN 0.2 AND 0.8
                       ORDER BY information_value DESC LIMIT ?""", params + [limit])


@app.get("/api/inspection-savings", tags=["planning"])
def inspection_savings():
    """How many field visits targeting saves, from the held-out validation metrics:
    visits needed to find 100 broken points by random checks vs. WaterPulse's top-10% list."""
    if not MODEL_CARD.exists():
        raise HTTPException(404, "Model not trained yet")
    m = json.loads(MODEL_CARD.read_text())["metrics"]
    random_visits = round(100 / m["base_rate"])
    targeted_visits = round(100 / m["precision_top10pct"])
    return {"broken_points_to_find": 100, "random_visits": random_visits, "targeted_visits": targeted_visits,
            "wasted_visits_avoided_pct": round(100 * (1 - targeted_visits / random_visits)),
            "basis": "5-fold spatial cross-validation (whole districts held out)"}


@app.post("/api/route", tags=["planning"])
def route(req: RouteRequest, d: Database = Depends(get_db)):
    """Plan a one-day trip. mode=repair restores water to the most people; mode=inspect
    checks the points where a visit tells us the most (smart inspection)."""
    # crude bounding box from the radius budget (half the round trip, straight-line)
    r_km = req.max_km / 2
    dlat = r_km / 111.0
    dlon = r_km / max(111.0 * abs(math.cos(math.radians(req.start_lat))), 1e-6)
    box = (req.start_lat - dlat, req.start_lat + dlat, req.start_lon - dlon, req.start_lon + dlon)
    if req.mode == "inspect":
        rows = d.query(f"""SELECT id, lat, lon, risk, served_population, {INSPECT_VALUE} value, tech, adm3, last_status
                           FROM points WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?
                             AND verified_at IS NULL AND risk BETWEEN 0.2 AND 0.8
                           ORDER BY value DESC LIMIT 400""", box)
    else:
        rows = d.query("""SELECT id, lat, lon, risk, served_population, expected_people_affected value, tech, adm3,
                            last_status FROM points WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ? AND risk >= ?
                            AND expected_people_affected > 0
                          ORDER BY expected_people_affected DESC LIMIT 400""", box + (req.min_risk,))
    plan = plan_route((req.start_lat, req.start_lon), rows, req.max_km, req.max_stops)
    plan["mode"] = req.mode
    plan["routing"] = "straight-line x1.35"
    if OSRM_URL and plan["stops"]:
        road = osrm_route([(req.start_lat, req.start_lon)] + [(s["lat"], s["lon"]) for s in plan["stops"]]
                          + [(req.start_lat, req.start_lon)])
        if road:
            plan.update(road_km=road["km"], geometry=road["geometry"], routing="osrm")
    return plan


def osrm_route(latlons: list[tuple[float, float]]) -> dict | None:
    """Real road distance + geometry from an OSRM server (open source, self-hostable on
    OpenStreetMap data). Returns None on any failure so the planner keeps working offline."""
    import httpx
    coords = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in latlons)
    try:
        r = httpx.get(f"{OSRM_URL}/route/v1/driving/{coords}",
                      params={"overview": "simplified", "geometries": "geojson"}, timeout=8)
        r.raise_for_status()
        route0 = r.json()["routes"][0]
        return {"km": round(route0["distance"] / 1000, 1),
                "geometry": [[lat, lon] for lon, lat in route0["geometry"]["coordinates"]]}
    except Exception:
        return None


@app.get("/api/model", tags=["data"])
def model_card():
    if not MODEL_CARD.exists():
        raise HTTPException(404, "Model not trained yet (run pipeline/train.py)")
    return json.loads(MODEL_CARD.read_text())


# ---------------------------------------------------------------- community reports
class ReportIn(BaseModel):
    point_id: int
    status: str = Field(pattern="^(working|broken)$")
    note: str = Field("", max_length=500)
    reporter: str = Field("", max_length=80)


def _create_report(c, point: dict, status: str, note: str, reporter: str, channel: str,
                   user_id: int | None, verifier_key: str | None) -> list[dict]:
    """Shared by web, SMS and KoboToolbox. Returns events to emit."""
    events = []
    cur = c.execute("INSERT INTO reports(point_id,status,note,reporter,channel,user_id,created_at) "
                    "VALUES (?,?,?,?,?,?,?)", (point["id"], status, note, reporter, channel, user_id, now_iso()))
    events.append(log_event(c, "report.created", {"report_id": cur.lastrowid, "point_id": point["id"],
                                                  "status": status, "channel": channel, "reporter": reporter}))
    job = c.execute("SELECT * FROM jobs WHERE point_id=? AND status IN ('open','in_progress','awaiting_verification') "
                    "ORDER BY id DESC LIMIT 1", (point["id"],)).fetchone()
    if job and job["status"] == "awaiting_verification":
        # A report on a just-repaired pump counts as a community verification when we can
        # tell reporters apart (account / phone / form user); anonymous reports are only logged.
        if verifier_key:
            events += _verify(c, dict(job), status, reporter or "community", verifier_key, note, user_id)
        return events
    apply_status(c, point, status)
    if status == "broken" and not job:
        # every broken report automatically opens a repair job on the Fix-It board
        cur = c.execute("INSERT INTO jobs(point_id,description,est_cost_usd,created_at) VALUES (?,?,?,?)",
                        (point["id"], note or "Reported broken by community",
                         payments.estimate_cost(point["tech"]), now_iso()))
        events.append(log_event(c, "job.created", {"job_id": cur.lastrowid, "point_id": point["id"], "auto": True}))
    return events


@app.post("/api/reports", tags=["community"], status_code=201)
def create_report(body: ReportIn, request: Request, background: BackgroundTasks,
                  user: dict | None = Depends(optional_user), d: Database = Depends(get_db)):
    rate_limit(request)
    point = get_point(d, body.point_id)
    reporter = (user["name"] if user else body.reporter) or "anonymous"
    key = f"user:{user['id']}" if user else None
    with d.tx() as c:
        events = _create_report(c, point, body.status, body.note, reporter, "web",
                                user["id"] if user else None, key)
    for e in events:
        emit(background, d, e)
    return {"ok": True, "events": [e["type"] for e in events], "point": get_point(d, body.point_id)}


@app.post("/api/sms/inbound", tags=["integrations"])
async def sms_inbound(request: Request, background: BackgroundTasks, d: Database = Depends(get_db)):
    """Generic SMS gateway webhook. Accepts form or JSON with `from`/`From`/`phone` and
    `text`/`Body`/`message`. Replies with JSON {reply}, or TwiML if `?format=twiml`."""
    rate_limit(request, limit=60)
    if "json" in request.headers.get("content-type", ""):
        data = await request.json()
    else:
        data = dict(await request.form())
    phone = str(data.get("from") or data.get("From") or data.get("phone") or data.get("urn") or "")
    text = str(data.get("text") or data.get("Body") or data.get("message") or "")
    cmd = parse_sms(text)
    if cmd.action in ("help", "unknown"):
        reply = HELP_TEXT
    else:
        p = d.one("SELECT * FROM points WHERE id = ?", (cmd.point_id,))
        if not p:
            reply = f"Pump {cmd.point_id} not found. Check the ID and try again."
        elif cmd.action == "status":
            state = "reported BROKEN" if p["last_status"] == "No" else "last seen working"
            reply = (f"Pump {p['id']} ({p['adm3'] or p['adm2']}): {state} on {p['last_report'] or 'unknown date'}. "
                     f"Breakdown risk {round(p['risk'] * 100)}%.")
        else:
            key = "phone:" + hashlib.sha256(phone.encode()).hexdigest()[:16] if phone else None
            with d.tx() as c:
                events = _create_report(c, p, cmd.action, cmd.note, mask_phone(phone), "sms", None, key)
            for e in events:
                emit(background, d, e)
            reply = f"Thank you! Pump {p['id']} recorded as {cmd.action.upper()}."
            if any(e["type"] == "job.created" for e in events):
                reply += " A repair job is now open for volunteers & mechanics."
    if request.query_params.get("format") == "twiml":
        from xml.sax.saxutils import escape
        return Response(f'<?xml version="1.0" encoding="UTF-8"?><Response><Message>{escape(reply)}</Message></Response>',
                        media_type="application/xml")
    return {"reply": reply}


@app.post("/api/ussd", tags=["integrations"], response_class=PlainTextResponse)
async def ussd_session(request: Request, background: BackgroundTasks, d: Database = Depends(get_db)):
    """USSD menu for any phone (Africa's Talking-style contract: form fields `sessionId`,
    `phoneNumber`, `text`; reply text starts with CON to continue or END to finish)."""
    rate_limit(request, limit=120)
    data = dict(await request.form())
    phone = str(data.get("phoneNumber") or data.get("msisdn") or "")
    st = ussd.step(str(data.get("text") or ""))
    t = ussd.T[st.lang]
    p = d.one("SELECT * FROM points WHERE id = ?", (st.point_id,)) if st.point_id else None
    if st.point_id and not p:
        return PlainTextResponse("END " + t["bad_id"])
    if not st.action:
        return PlainTextResponse(st.reply)
    if st.action == "status":
        state = t["status_broken"] if p["last_status"] == "No" else t["status_ok"]
        return PlainTextResponse("END " + t["status"].format(id=p["id"], place=p["adm3"] or p["adm2"] or "", state=state,
                                                             date=p["last_report"] or "?", risk=round(p["risk"] * 100)))
    key = "phone:" + hashlib.sha256(phone.encode()).hexdigest()[:16] if phone else None
    with d.tx() as c:
        events = _create_report(c, p, st.action, st.note, mask_phone(phone), "ussd", None, key)
    for e in events:
        emit(background, d, e)
    msg = t["thanks"].format(id=p["id"], status=t[st.action.upper()])
    if any(e["type"] == "job.created" for e in events):
        msg += t["job"]
    return PlainTextResponse("END " + msg)


@app.post("/api/integrations/kobo", tags=["integrations"])
async def kobo_submission(request: Request, background: BackgroundTasks, secret: str | None = None,
                          d: Database = Depends(get_db)):
    """KoboToolbox / ODK Central REST-service receiver for the WaterPulse XLSForm.
    Configure the REST service URL as /api/integrations/kobo?secret=<WATERPULSE_KOBO_SECRET>."""
    expected = os.environ.get("WATERPULSE_KOBO_SECRET")
    if expected and not secrets.compare_digest(secret or "", expected):
        raise HTTPException(403, "Bad secret")
    sub = await request.json()
    # Kobo may prefix field names with group paths, e.g. "report/pump_id"
    flat = {k.split("/")[-1]: v for k, v in sub.items()}
    try:
        point_id, status = int(flat["pump_id"]), str(flat["status"])
    except (KeyError, ValueError):
        raise HTTPException(422, "Submission needs pump_id and status")
    if status not in ("working", "broken"):
        raise HTTPException(422, "status must be working or broken")
    p = get_point(d, point_id)
    who = str(flat.get("_submitted_by") or flat.get("reporter") or "kobo")
    with d.tx() as c:
        events = _create_report(c, p, status, str(flat.get("note", ""))[:500], who, "kobo", None,
                                f"kobo:{who}")
    for e in events:
        emit(background, d, e)
    return {"ok": True}


# ---------------------------------------------------------------- people
class UserIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    contact: str = Field("", max_length=120, description="Phone or email (kept private)")
    skills: list[str] = Field(default_factory=list, description="e.g. mechanic, plumber, driver, organiser")
    mode: str = Field("volunteer", pattern="^(volunteer|paid|both|sponsor)$")
    lat: float | None = Field(None, ge=-90, le=90)
    lon: float | None = Field(None, ge=-180, le=180)

    @field_validator("skills")
    @classmethod
    def _skills(cls, v):
        return [s.strip().lower()[:30] for s in v if s.strip()][:10]


@app.post("/api/users", tags=["people"], status_code=201)
def register(body: UserIn, request: Request, d: Database = Depends(get_db)):
    """Join as a volunteer, a paid local mechanic, or a sponsor. Returns your private token."""
    rate_limit(request, limit=10)
    token = secrets.token_urlsafe(24)
    with d.tx() as c:
        cur = c.execute("INSERT INTO users(name,contact,skills,mode,lat,lon,token,created_at) VALUES (?,?,?,?,?,?,?,?)",
                        (body.name, body.contact, ",".join(body.skills), body.mode, body.lat, body.lon, token, now_iso()))
        log_event(c, "user.joined", {"user_id": cur.lastrowid, "name": body.name, "mode": body.mode})
    return {"id": cur.lastrowid, "token": token, "name": body.name, "mode": body.mode}


@app.get("/api/users/me", tags=["people"])
def me(user: dict = Depends(current_user), d: Database = Depends(get_db)):
    jobs = d.query("""SELECT j.id, j.status, j.point_id, m.role, m.paid FROM job_members m JOIN jobs j ON j.id=m.job_id
                      WHERE m.user_id=? ORDER BY j.id DESC""", (user["id"],))
    earned = d.one("SELECT COALESCE(SUM(amount_usd),0) total FROM payouts WHERE user_id=?", (user["id"],))["total"]
    return {**public_user(user), "jobs": jobs, "earned_usd": earned}


@app.get("/api/leaderboard", tags=["people"])
def leaderboard(d: Database = Depends(get_db)):
    """Recognise the people restoring water (volunteer & paid)."""
    return d.query("""SELECT u.id, u.name, u.mode, COUNT(*) repairs, SUM(p.served_population) people_restored
                      FROM job_members m JOIN jobs j ON j.id=m.job_id AND j.status='verified'
                      JOIN users u ON u.id=m.user_id JOIN points p ON p.id=j.point_id
                      GROUP BY u.id ORDER BY people_restored DESC LIMIT 20""")


# ---------------------------------------------------------------- Fix-It board (jobs)
def job_view(d: Database, job_id: int) -> dict:
    j = d.one("""SELECT j.*, p.lat, p.lon, p.country, p.adm1, p.adm2, p.adm3, p.tech, p.source_type,
                    p.served_population, p.risk
                 FROM jobs j JOIN points p ON p.id=j.point_id WHERE j.id=?""", (job_id,))
    if not j:
        raise HTTPException(404, "Job not found")
    j["members"] = d.query("""SELECT u.id, u.name, u.skills, m.role, m.paid FROM job_members m
                              JOIN users u ON u.id=m.user_id WHERE m.job_id=?""", (job_id,))
    j["pledged_usd"] = d.one("SELECT COALESCE(SUM(amount_usd),0) s FROM pledges WHERE job_id=? AND status!='refunded'",
                             (job_id,))["s"]
    j["pledges"] = d.query("SELECT sponsor, amount_usd, status, created_at FROM pledges WHERE job_id=?", (job_id,))
    j["verifications"] = d.query("SELECT verifier, verdict, note, distance_km, created_at FROM verifications "
                                 "WHERE job_id=?", (job_id,))
    j["evidence"] = [{**e, "url": f"/api/evidence/{e['id']}"} for e in d.query(
        """SELECT e.id, u.name, e.note, e.distance_km, e.by_team, e.created_at FROM evidence e
           JOIN users u ON u.id=e.user_id WHERE e.job_id=? ORDER BY e.id""", (job_id,))]
    j["verifications_required"] = VERIFICATIONS_REQUIRED
    return j


@app.get("/api/jobs", tags=["fix-it board"])
def list_jobs(status: str | None = None, country: str | None = None,
              near_lat: float | None = None, near_lon: float | None = None,
              limit: int = Query(50, le=200), d: Database = Depends(get_db)):
    where, params = area_filter(country, None, None, prefix="p.")
    if status:
        where += " AND j.status = ?"
        params.append(status)
    order = "p.served_population DESC"
    if near_lat is not None and near_lon is not None:
        order = "((p.lat-?)*(p.lat-?) + (p.lon-?)*(p.lon-?)) ASC"
        params_order = [near_lat, near_lat, near_lon, near_lon]
    else:
        params_order = []
    return d.query(f"""SELECT j.id, j.status, j.point_id, j.est_cost_usd, j.description, j.created_at,
                          p.lat, p.lon, p.country, p.adm1, p.adm2, p.adm3, p.tech, p.served_population,
                          (SELECT COUNT(*) FROM job_members m WHERE m.job_id=j.id) members,
                          (SELECT COALESCE(SUM(amount_usd),0) FROM pledges g WHERE g.job_id=j.id AND g.status!='refunded') pledged_usd
                       FROM jobs j JOIN points p ON p.id=j.point_id WHERE {where}
                       ORDER BY {order} LIMIT ?""", params + params_order + [limit])


@app.get("/api/jobs/{job_id}", tags=["fix-it board"])
def get_job(job_id: int, d: Database = Depends(get_db)):
    return job_view(d, job_id)


class JobIn(BaseModel):
    point_id: int
    description: str = Field("", max_length=1000)
    parts_needed: str = Field("", max_length=500)
    est_cost_usd: float | None = Field(None, ge=0, le=100000)


@app.post("/api/jobs", tags=["fix-it board"], status_code=201)
def create_job(body: JobIn, background: BackgroundTasks, user: dict = Depends(current_user),
               d: Database = Depends(get_db)):
    point = get_point(d, body.point_id)
    with d.tx() as c:
        if c.execute(f"SELECT 1 FROM jobs WHERE point_id=? AND status IN {ACTIVE_JOB}", (body.point_id,)).fetchone():
            raise HTTPException(409, "This water point already has an active repair job")
        cost = body.est_cost_usd if body.est_cost_usd is not None else payments.estimate_cost(point["tech"])
        cur = c.execute("INSERT INTO jobs(point_id,description,parts_needed,est_cost_usd,created_by,created_at) "
                        "VALUES (?,?,?,?,?,?)", (body.point_id, body.description, body.parts_needed, cost,
                                                 user["id"], now_iso()))
        ev = log_event(c, "job.created", {"job_id": cur.lastrowid, "point_id": body.point_id, "by": user["name"]})
    emit(background, d, ev)
    return job_view(d, cur.lastrowid)


class JoinIn(BaseModel):
    role: str = Field("helper", pattern="^(lead mechanic|mechanic|helper|driver|organiser|supplier)$")
    paid: bool = False


@app.post("/api/jobs/{job_id}/join", tags=["fix-it board"])
def join_job(job_id: int, body: JoinIn, background: BackgroundTasks, user: dict = Depends(current_user),
             d: Database = Depends(get_db)):
    """Team up on a repair — as a volunteer, or as a paid worker (shares the bounty)."""
    if body.paid and user["mode"] not in ("paid", "both"):
        raise HTTPException(403, "Your profile is volunteer-only; register with mode 'paid' or 'both' to earn")
    if user["mode"] == "sponsor":
        raise HTTPException(403, "Sponsors fund jobs via /pledge")
    with d.tx() as c:
        j = c.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not j:
            raise HTTPException(404, "Job not found")
        if j["status"] not in ("open", "in_progress"):
            raise HTTPException(409, f"Job is {j['status']}")
        c.execute("INSERT INTO job_members(job_id,user_id,role,paid,joined_at) VALUES (?,?,?,?,?) "
                  "ON CONFLICT(job_id,user_id) DO UPDATE SET role=excluded.role, paid=excluded.paid",
                  (job_id, user["id"], body.role, int(body.paid), now_iso()))
        c.execute("UPDATE jobs SET status='in_progress' WHERE id=? AND status='open'", (job_id,))
        ev = log_event(c, "job.member_joined", {"job_id": job_id, "user": user["name"], "role": body.role,
                                                "paid": body.paid})
    emit(background, d, ev)
    return job_view(d, job_id)


class PledgeIn(BaseModel):
    amount_usd: float = Field(gt=0, le=50000)
    sponsor: str = Field("", max_length=80)


@app.post("/api/jobs/{job_id}/pledge", tags=["fix-it board"])
def pledge(job_id: int, body: PledgeIn, request: Request, background: BackgroundTasks,
           user: dict | None = Depends(optional_user), d: Database = Depends(get_db)):
    """Sponsor a repair. Money is only released after the community verifies the pump works."""
    rate_limit(request)
    sponsor = (user["name"] if user else body.sponsor) or "Anonymous sponsor"
    with d.tx() as c:
        j = c.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not j:
            raise HTTPException(404, "Job not found")
        if j["status"] not in ACTIVE_JOB:
            raise HTTPException(409, f"Job is {j['status']}")
        if user and c.execute("SELECT 1 FROM job_members WHERE job_id=? AND user_id=?", (job_id, user["id"])).fetchone():
            raise HTTPException(403, "Team members cannot sponsor their own repair")
        c.execute("INSERT INTO pledges(job_id,sponsor,amount_usd,provider,user_id,created_at) VALUES (?,?,?,?,?,?)",
                  (job_id, sponsor, round(body.amount_usd, 2), payments.get_provider().name,
                   user["id"] if user else None, now_iso()))
        ev = log_event(c, "job.pledged", {"job_id": job_id, "sponsor": sponsor, "amount_usd": round(body.amount_usd, 2)})
    emit(background, d, ev)
    return job_view(d, job_id)


class CompleteIn(BaseModel):
    note: str = Field("", max_length=1000)


@app.post("/api/jobs/{job_id}/complete", tags=["fix-it board"])
def complete_job(job_id: int, body: CompleteIn, background: BackgroundTasks, user: dict = Depends(current_user),
                 d: Database = Depends(get_db)):
    """Team member marks the repair done. It now needs independent community verification."""
    with d.tx() as c:
        if not c.execute("SELECT 1 FROM job_members WHERE job_id=? AND user_id=?", (job_id, user["id"])).fetchone():
            raise HTTPException(403, "Only team members can mark a job complete")
        j = c.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
        if j["status"] != "in_progress":
            raise HTTPException(409, f"Job is {j['status']}")
        c.execute("UPDATE jobs SET status='awaiting_verification', completed_at=? WHERE id=?", (now_iso(), job_id))
        ev = log_event(c, "job.completed", {"job_id": job_id, "by": user["name"], "note": body.note})
    emit(background, d, ev)
    return job_view(d, job_id)


class VerifyIn(BaseModel):
    verdict: str = Field(pattern="^(working|broken)$")
    verifier: str = Field("", max_length=80)
    contact: str = Field("", max_length=120, description="Phone/email; used only to prevent duplicate votes")
    note: str = Field("", max_length=500)
    lat: float | None = Field(None, ge=-90, le=90, description="Optional GPS; proves the verifier is at the pump")
    lon: float | None = Field(None, ge=-180, le=180)


def check_on_site(point: dict, lat: float | None, lon: float | None) -> float | None:
    """Distance (km) from the pump, or None without GPS. Rejects positions too far away."""
    if lat is None or lon is None:
        if REQUIRE_GPS:
            raise HTTPException(422, "Share your location: verification must happen at the water point")
        return None
    km = round(evidence.haversine_km(lat, lon, point["lat"], point["lon"]), 3)
    if km > MAX_VERIFY_KM:
        raise HTTPException(422, f"You appear to be {km:.1f} km from this water point. "
                                 f"Please verify on site (within {MAX_VERIFY_KM:g} km).")
    return km


def _verify(c, job: dict, verdict: str, verifier: str, verifier_key: str, note: str,
            user_id: int | None, distance_km: float | None = None, lat: float | None = None,
            lon: float | None = None) -> list[dict]:
    events = []
    if user_id is not None and c.execute("SELECT 1 FROM job_members WHERE job_id=? AND user_id=?",
                                         (job["id"], user_id)).fetchone():
        raise HTTPException(403, "Team members cannot verify their own repair")
    try:
        c.execute("INSERT INTO verifications(job_id,verdict,verifier,verifier_key,note,lat,lon,distance_km,created_at) "
                  "VALUES (?,?,?,?,?,?,?,?,?)",
                  (job["id"], verdict, verifier, verifier_key, note, lat, lon, distance_km, now_iso()))
    except Exception as e:  # sqlite3.IntegrityError on UNIQUE(job_id, verifier_key)
        if "UNIQUE" in str(e):
            raise HTTPException(409, "You have already verified this repair")
        raise
    point = dict(c.execute("SELECT * FROM points WHERE id=?", (job["point_id"],)).fetchone())
    if verdict == "broken":
        # dispute: send the job back to the team, clear earlier confirmations
        c.execute("UPDATE jobs SET status='in_progress', completed_at=NULL WHERE id=?", (job["id"],))
        c.execute("DELETE FROM verifications WHERE job_id=? AND verdict='working'", (job["id"],))
        events.append(log_event(c, "job.disputed", {"job_id": job["id"], "by": verifier, "note": note,
                                                    "on_site": distance_km is not None}))
        return events
    confirms = c.execute("SELECT COUNT(*) n FROM verifications WHERE job_id=? AND verdict='working'",
                         (job["id"],)).fetchone()["n"]
    if confirms < VERIFICATIONS_REQUIRED:
        events.append(log_event(c, "job.verification_added",
                                {"job_id": job["id"], "confirmations": confirms, "required": VERIFICATIONS_REQUIRED,
                                 "on_site": distance_km is not None}))
        return events
    # ---- verified: update the map, release pledges, pay the paid team members
    c.execute("UPDATE jobs SET status='verified', verified_at=? WHERE id=?", (now_iso(), job["id"]))
    apply_status(c, point, "working")
    events.append(log_event(c, "job.verified", {"job_id": job["id"], "point_id": point["id"],
                                                "people_restored": point["served_population"]}))
    total = c.execute("SELECT COALESCE(SUM(amount_usd),0) s FROM pledges WHERE job_id=? AND status='pledged'",
                      (job["id"],)).fetchone()["s"]
    paid_members = [dict(r) for r in c.execute(
        "SELECT u.* FROM job_members m JOIN users u ON u.id=m.user_id WHERE m.job_id=? AND m.paid=1 ORDER BY u.id",
        (job["id"],))]
    if total > 0 and paid_members:
        c.execute("UPDATE pledges SET status='released' WHERE job_id=? AND status='pledged'", (job["id"],))
        provider = payments.get_provider()
        for u, share in zip(paid_members, payments.split_evenly(total, len(paid_members))):
            res = provider.create_payout(job_id=job["id"], user=u, amount_usd=share)
            cur = c.execute("INSERT INTO payouts(job_id,user_id,amount_usd,provider,status,created_at) "
                            "VALUES (?,?,?,?,?,?)", (job["id"], u["id"], share, res["provider"], res["status"], now_iso()))
            events.append(log_event(c, "payout.created", {"payout_id": cur.lastrowid, "job_id": job["id"],
                                                          "user": u["name"], "amount_usd": share,
                                                          "provider": res["provider"]}))
    return events


@app.post("/api/jobs/{job_id}/verify", tags=["fix-it board"])
def verify_job(job_id: int, body: VerifyIn, request: Request, background: BackgroundTasks,
               user: dict | None = Depends(optional_user), d: Database = Depends(get_db)):
    """Community members confirm the pump works. Needs N independent confirmations
    (default 2) from people outside the repair team before money is released."""
    rate_limit(request)
    if user:
        key, name = f"user:{user['id']}", user["name"]
    else:
        if not body.contact.strip():
            raise HTTPException(422, "Give a phone or email (kept private) so each person verifies once")
        key = "contact:" + hashlib.sha256(body.contact.strip().lower().encode()).hexdigest()[:16]
        name = body.verifier or "community member"
    with d.tx() as c:
        j = c.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not j:
            raise HTTPException(404, "Job not found")
        if j["status"] != "awaiting_verification":
            raise HTTPException(409, f"Job is {j['status']}, not awaiting verification")
        point = dict(c.execute("SELECT * FROM points WHERE id=?", (j["point_id"],)).fetchone())
        km = check_on_site(point, body.lat, body.lon)
        events = _verify(c, dict(j), body.verdict, name, key, body.note, user["id"] if user else None,
                         distance_km=km, lat=body.lat, lon=body.lon)
    for e in events:
        emit(background, d, e)
    return job_view(d, job_id)


@app.post("/api/jobs/{job_id}/evidence", tags=["fix-it board"], status_code=201)
async def add_evidence(job_id: int, request: Request, background: BackgroundTasks,
                       photo: UploadFile = File(..., description="JPEG, PNG or WebP, max 5 MB"),
                       note: str = Form("", max_length=500),
                       lat: float | None = Form(None, ge=-90, le=90), lon: float | None = Form(None, ge=-180, le=180),
                       user: dict = Depends(current_user), d: Database = Depends(get_db)):
    """Attach a photo (before/after, parts receipt, water flowing) with optional GPS to a repair.
    Image type is checked from its bytes and JPEG metadata (EXIF/GPS/camera serial) is stripped."""
    rate_limit(request, limit=20)
    data = await photo.read(evidence.MAX_BYTES + 1)
    if len(data) > evidence.MAX_BYTES:
        raise HTTPException(413, "Photo too large (max 5 MB)")
    ext = evidence.sniff_image(data)
    if not ext:
        raise HTTPException(415, "Only JPEG, PNG or WebP photos are accepted")
    if ext == "jpg":
        data = evidence.strip_jpeg_metadata(data)
    j = d.one("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not j:
        raise HTTPException(404, "Job not found")
    if j["status"] not in ACTIVE_JOB:
        raise HTTPException(409, f"Job is {j['status']}")
    point = get_point(d, j["point_id"])
    km = check_on_site(point, lat, lon) if (lat is not None and lon is not None) else None
    by_team = bool(d.one("SELECT 1 FROM job_members WHERE job_id=? AND user_id=?", (job_id, user["id"])))
    folder = UPLOADS / str(job_id)
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.{ext}"
    (folder / name).write_bytes(data)
    with d.tx() as c:
        cur = c.execute("INSERT INTO evidence(job_id,user_id,path,note,lat,lon,distance_km,by_team,created_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?)", (job_id, user["id"], f"{job_id}/{name}", note, lat, lon, km,
                                                       int(by_team), now_iso()))
        ev = log_event(c, "job.evidence_added", {"job_id": job_id, "by": user["name"], "evidence_id": cur.lastrowid,
                                                 "on_site": km is not None, "by_team": by_team})
    emit(background, d, ev)
    return job_view(d, job_id)


@app.get("/api/evidence/{evidence_id}", tags=["fix-it board"])
def get_evidence(evidence_id: int, d: Database = Depends(get_db)):
    e = d.one("SELECT path FROM evidence WHERE id=?", (evidence_id,))
    if not e:
        raise HTTPException(404, "Not found")
    f = (UPLOADS / e["path"]).resolve()
    if UPLOADS.resolve() not in f.parents or not f.exists():
        raise HTTPException(404, "Not found")
    media = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}[f.suffix[1:]]
    return FileResponse(f, media_type=media, headers={"Cache-Control": "public, max-age=86400",
                                                      "X-Content-Type-Options": "nosniff"})


# ---------------------------------------------------------------- transparency & integrations
@app.get("/api/ledger", tags=["transparency"])
def ledger(limit: int = Query(100, le=1000), before_id: int | None = None, d: Database = Depends(get_db)):
    """Public, append-only log of every report, job, pledge, verification and payout."""
    sql, params = "SELECT * FROM events", []
    if before_id:
        sql += " WHERE id < ?"
        params.append(before_id)
    rows = d.query(sql + " ORDER BY id DESC LIMIT ?", params + [limit])
    for r in rows:
        r["payload"] = json.loads(r["payload"])
    return rows


class WebhookIn(BaseModel):
    url: str = Field(max_length=500)
    events: list[str] = Field(default_factory=lambda: ["*"])

    @field_validator("events")
    @classmethod
    def _events(cls, v):
        bad = [e for e in v if e not in webhooks.EVENT_TYPES]
        if bad or not v:
            raise ValueError(f"Unknown events {bad}; choose from {webhooks.EVENT_TYPES}")
        return v


@app.post("/api/webhooks", tags=["integrations"], status_code=201)
def create_webhook(body: WebhookIn, user: dict = Depends(current_user), d: Database = Depends(get_db)):
    """Subscribe any service to events. Deliveries are signed with HMAC-SHA256 using the returned secret."""
    url = safe_webhook_url(body.url)
    secret = secrets.token_hex(24)
    with d.tx() as c:
        cur = c.execute("INSERT INTO webhooks(url,events,secret,owner_id,created_at) VALUES (?,?,?,?,?)",
                        (url, ",".join(body.events), secret, user["id"], now_iso()))
    return {"id": cur.lastrowid, "url": url, "events": body.events, "secret": secret}


@app.get("/api/webhooks", tags=["integrations"])
def list_webhooks(user: dict = Depends(current_user), d: Database = Depends(get_db)):
    return d.query("SELECT id, url, events, created_at, active FROM webhooks WHERE owner_id=?", (user["id"],))


@app.delete("/api/webhooks/{hook_id}", tags=["integrations"])
def delete_webhook(hook_id: int, user: dict = Depends(current_user), d: Database = Depends(get_db)):
    with d.tx() as c:
        n = c.execute("DELETE FROM webhooks WHERE id=? AND owner_id=?", (hook_id, user["id"])).rowcount
    if not n:
        raise HTTPException(404, "Webhook not found")
    return {"ok": True}


EXPORT_COLS = ["id", "wpdx_id", "lat", "lon", "country", "adm1", "adm2", "adm3", "source_type", "tech",
               "install_year", "last_status", "last_report", "risk", "served_population", "expected_people_affected"]


@app.get("/api/export/points.csv", tags=["integrations"])
def export_csv(country: str | None = None, adm1: str | None = None, adm2: str | None = None,
               min_risk: float = 0.0, d: Database = Depends(get_db)):
    """Open data export (for Excel, QGIS, district planning). Filter to keep files small."""
    where, params = area_filter(country, adm1, adm2)
    rows = d.query(f"SELECT {','.join(EXPORT_COLS)} FROM points WHERE {where} AND risk >= ? "
                   "ORDER BY expected_people_affected DESC LIMIT 200000", params + [min_risk])
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=EXPORT_COLS)
    w.writeheader()
    w.writerows(rows)
    return PlainTextResponse(buf.getvalue(), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=waterpulse_points.csv"})


@app.get("/api/export/points.geojson", tags=["integrations"])
def export_geojson(country: str | None = None, adm1: str | None = None, adm2: str | None = None,
                   min_risk: float = 0.5, d: Database = Depends(get_db)):
    """GeoJSON for QGIS / ArcGIS / Google Earth / OpenStreetMap tools."""
    where, params = area_filter(country, adm1, adm2)
    rows = d.query(f"SELECT {','.join(EXPORT_COLS)} FROM points WHERE {where} AND risk >= ? "
                   "ORDER BY expected_people_affected DESC LIMIT 50000", params + [min_risk])
    feats = [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [r["lon"], r["lat"]]},
              "properties": {k: v for k, v in r.items() if k not in ("lat", "lon")}} for r in rows]
    return JSONResponse({"type": "FeatureCollection", "features": feats},
                        headers={"Content-Disposition": "attachment; filename=waterpulse_points.geojson"})


@app.get("/api/export/wpdx-reports.csv", tags=["integrations"])
def export_wpdx(d: Database = Depends(get_db)):
    """Community reports in WPdx-standard columns, so new observations can be contributed
    back to the global Water Point Data Exchange — closing the stale-data loop."""
    rows = d.query("""SELECT p.lat, p.lon, r.created_at, r.status, p.source_type, p.tech, p.country, p.adm1, p.adm2,
                         p.wpdx_id, r.channel FROM reports r JOIN points p ON p.id=r.point_id ORDER BY r.id""")
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["#lat_deg", "#lon_deg", "#report_date", "#status_id", "#water_source", "#water_tech",
                "#country_name", "#adm1", "#adm2", "#wpdx_id", "#notes"])
    for r in rows:
        w.writerow([r["lat"], r["lon"], r["created_at"][:10], "Yes" if r["status"] == "working" else "No",
                    r["source_type"], r["tech"], r["country"], r["adm1"], r["adm2"], r["wpdx_id"],
                    f"WaterPulse community report via {r['channel']}"])
    return PlainTextResponse(buf.getvalue(), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=waterpulse_wpdx_reports.csv"})


@app.get("/api/xlsform", tags=["integrations"])
def xlsform():
    """Ready-made ODK / KoboToolbox form for offline field reporting by enumerators."""
    from openpyxl import Workbook
    wb = Workbook()
    s = wb.active
    s.title = "survey"
    s.append(["type", "name", "label", "label::French (fr)", "label::Swahili (sw)", "required", "constraint"])
    s.append(["integer", "pump_id", "Water point ID (on plate / map)", "ID du point d'eau", "Namba ya kisima", "yes", ". > 0"])
    s.append(["select_one status", "status", "Is it giving water right now?", "Donne-t-il de l'eau maintenant ?",
              "Je, kinatoa maji sasa hivi?", "yes", ""])
    s.append(["text", "note", "What is wrong? (optional)", "Quel est le problème ? (facultatif)", "Tatizo ni nini? (si lazima)", "", ""])
    s.append(["geopoint", "location", "Your location", "Votre position", "Mahali ulipo", "", ""])
    s.append(["image", "photo", "Photo (optional)", "Photo (facultatif)", "Picha (si lazima)", "", ""])
    ch = wb.create_sheet("choices")
    ch.append(["list_name", "name", "label", "label::French (fr)", "label::Swahili (sw)"])
    ch.append(["status", "working", "Working", "Fonctionne", "Kinafanya kazi"])
    ch.append(["status", "broken", "Broken", "En panne", "Kimeharibika"])
    st = wb.create_sheet("settings")
    st.append(["form_title", "form_id", "version", "default_language"])
    st.append(["WaterPulse water point report", "waterpulse_report", "1", "English (en)"])
    buf = io.BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": "attachment; filename=waterpulse_xlsform.xlsx"})


@app.get("/district", tags=["planning"], response_class=HTMLResponse)
def district_sheet(request: Request, country: str | None = None, adm1: str | None = None, adm2: str | None = None,
                   d: Database = Depends(get_db)):
    """Printable one-page action sheet for a district water office (works on paper, offline)."""
    where, params = area_filter(country, adm1, adm2)
    s = d.one(f"""SELECT COUNT(*) points, SUM(risk >= 0.5) likely_broken_now,
                    SUM(CASE WHEN risk >= 0.5 THEN served_population ELSE 0 END) people_at_risk,
                    SUM(years_since_report > 5) stale_over_5y FROM points WHERE {where}""", params)
    if not s["points"]:
        raise HTTPException(404, "No water points in this area")
    jobs = list_jobs(status=None, country=country, near_lat=None, near_lon=None, limit=200, d=d)
    jobs = [j for j in jobs if j["status"] in ACTIVE_JOB and (not adm1 or j["adm1"] == adm1)
            and (not adm2 or j["adm2"] == adm2)][:30]
    html = district.render(country=country, adm1=adm1, adm2=adm2, stats=s,
                           priorities=priorities(country, adm1, adm2, limit=30, d=d),
                           maintenance=maintenance(country, adm1, adm2, limit=20, d=d),
                           inspect=inspect_priorities(country, adm1, adm2, limit=15, d=d),
                           jobs=jobs, base_url=str(request.base_url))
    return HTMLResponse(html)


@app.get("/api/health", tags=["meta"])
def health(d: Database = Depends(get_db)):
    return {"ok": True, "points": d.one("SELECT COUNT(*) n FROM points")["n"]}


# ---------------------------------------------------------------- web app
if STATIC.exists():
    app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/sw.js", include_in_schema=False)
def service_worker():
    return FileResponse(STATIC / "sw.js", media_type="application/javascript")
