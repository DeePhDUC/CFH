import os

os.environ["WATERPULSE_DISABLE_RATE_LIMIT"] = "1"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from server import main  # noqa: E402
from server.db import Database  # noqa: E402
from server.webhooks import sign, verify  # noqa: E402

POINTS = [
    # id, lat, lon, country, adm1, adm2, adm3, tech, last_status, risk, model_p, served
    (1, 0.30, 32.50, "Uganda", "Central", "Kampala", "A", "Hand Pump - Afridev", "No", 0.95, 0.6, 300),
    (2, 0.31, 32.51, "Uganda", "Central", "Kampala", "A", "Hand Pump", "Yes", 0.70, 0.7, 250),
    (3, 0.32, 32.52, "Uganda", "Central", "Wakiso", "B", "Public Tapstand", "Yes", 0.10, 0.1, 400),
    (4, 2.50, 32.40, "Uganda", "Northern", "Gulu", "C", "Motorized Pump", "No", 0.90, 0.5, 1000),
]


@pytest.fixture()
def client(tmp_path):
    d = Database(tmp_path / "t.db")
    with d.tx() as c:
        for p in POINTS:
            c.execute("""INSERT INTO points(id,lat,lon,country,adm1,adm2,adm3,tech,last_status,risk,model_p,
                         served_population,expected_people_affected,source_type,last_report,years_since_report)
                         VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?, 'Borehole', '2015-01-01', 9.9)""",
                      (*p, round(p[9] * p[11])))
    main.app.dependency_overrides[main.get_db] = lambda: d
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def signup(client, name, mode="volunteer", skills=("mechanic",)):
    r = client.post("/api/users", json={"name": name, "mode": mode, "skills": list(skills), "contact": f"{name}@x.org"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_stats_and_priorities(client):
    s = client.get("/api/stats").json()
    assert s["points"] == 4 and s["reported_broken"] == 2 and s["likely_broken_now"] == 3
    pr = client.get("/api/priorities", params={"country": "Uganda"}).json()
    assert [p["id"] for p in pr] == [4, 1, 2]  # ranked by expected people affected


def test_regions_rank_by_people(client):
    r = client.get("/api/regions", params={"country": "Uganda"}).json()
    assert r[0]["name"] == "Northern"


def test_points_bbox_and_grid(client):
    r = client.get("/api/points", params=dict(min_lat=0, max_lat=1, min_lon=32, max_lon=33)).json()
    assert {row[0] for row in r["rows"]} == {1, 2, 3}
    g = client.get("/api/grid", params=dict(min_lat=-1, max_lat=3, min_lon=32, max_lon=33, cell=1)).json()
    assert sum(c["n"] for c in g["cells"]) == 4


def test_route_planner_endpoint(client):
    r = client.post("/api/route", json={"start_lat": 0.3, "start_lon": 32.5, "max_km": 30, "max_stops": 5}).json()
    ids = [s["id"] for s in r["stops"]]
    assert set(ids) == {1, 2}  # Gulu is far beyond the budget; point 3 is low risk
    assert r["total_km"] <= 30


def test_broken_report_auto_opens_job(client):
    r = client.post("/api/reports", json={"point_id": 2, "status": "broken", "note": "handle snapped"})
    assert r.status_code == 201
    assert "job.created" in r.json()["events"]
    assert r.json()["point"]["risk"] == 1.0
    jobs = client.get("/api/jobs").json()
    assert jobs[0]["point_id"] == 2 and jobs[0]["est_cost_usd"] == 150


def test_full_repair_flow_with_verification_and_payout(client):
    mech = signup(client, "Amina", mode="paid")
    helper = signup(client, "Joseph", mode="both")
    vol = signup(client, "Grace", mode="volunteer")
    sponsor = signup(client, "Rotary Club", mode="sponsor")

    job = client.post("/api/jobs", json={"point_id": 1, "parts_needed": "rising main, cup seals"}, headers=mech).json()
    jid = job["id"]
    assert client.post("/api/jobs", json={"point_id": 1}, headers=mech).status_code == 409  # one active job per pump

    assert client.post(f"/api/jobs/{jid}/join", json={"role": "lead mechanic", "paid": True}, headers=mech).status_code == 200
    assert client.post(f"/api/jobs/{jid}/join", json={"role": "helper", "paid": True}, headers=helper).status_code == 200
    # volunteers cannot claim pay; sponsors cannot join as workers
    assert client.post(f"/api/jobs/{jid}/join", json={"paid": True}, headers=vol).status_code == 403
    assert client.post(f"/api/jobs/{jid}/join", json={}, headers=sponsor).status_code == 403
    assert client.post(f"/api/jobs/{jid}/join", json={"role": "driver"}, headers=vol).status_code == 200

    # team members cannot fund (and then be paid by) their own job
    assert client.post(f"/api/jobs/{jid}/pledge", json={"amount_usd": 100}, headers=mech).status_code == 403
    client.post(f"/api/jobs/{jid}/pledge", json={"amount_usd": 100}, headers=sponsor)
    client.post(f"/api/jobs/{jid}/pledge", json={"amount_usd": 50.01, "sponsor": "Diaspora donor"})

    # outsider can't complete; member can
    outsider = signup(client, "Random")
    assert client.post(f"/api/jobs/{jid}/complete", json={}, headers=outsider).status_code == 403
    j = client.post(f"/api/jobs/{jid}/complete", json={"note": "replaced seals"}, headers=mech).json()
    assert j["status"] == "awaiting_verification"

    # team members cannot verify their own work
    assert client.post(f"/api/jobs/{jid}/verify", json={"verdict": "working"}, headers=vol).status_code == 403
    # anonymous verification needs a contact, and each person counts once
    assert client.post(f"/api/jobs/{jid}/verify", json={"verdict": "working"}).status_code == 422
    v1 = client.post(f"/api/jobs/{jid}/verify", json={"verdict": "working", "verifier": "Mama Rose", "contact": "+256700000001"})
    assert v1.json()["status"] == "awaiting_verification"
    dup = client.post(f"/api/jobs/{jid}/verify", json={"verdict": "working", "contact": "+256700000001"})
    assert dup.status_code == 409
    v2 = client.post(f"/api/jobs/{jid}/verify", json={"verdict": "working", "verifier": "Teacher", "contact": "+256700000002"})
    j = v2.json()
    assert j["status"] == "verified"
    assert all(p["status"] == "released" for p in j["pledges"])

    # bounty split exactly between the two paid members; volunteer gets recognition, not money
    me_m = client.get("/api/users/me", headers=mech).json()
    me_h = client.get("/api/users/me", headers=helper).json()
    me_v = client.get("/api/users/me", headers=vol).json()
    assert round(me_m["earned_usd"] + me_h["earned_usd"], 2) == 150.01
    assert {me_m["earned_usd"], me_h["earned_usd"]} == {75.01, 75.0}
    assert me_v["earned_usd"] == 0

    p = client.get("/api/points/1").json()
    assert p["last_status"] == "Yes" and p["risk"] < 0.2
    s = client.get("/api/stats").json()
    assert s["verified_repairs"] == 1 and s["people_restored"] == 300 and s["paid_out_usd"] == 150.01
    lb = client.get("/api/leaderboard").json()
    assert {x["name"] for x in lb} == {"Amina", "Joseph", "Grace"}
    types = [e["type"] for e in client.get("/api/ledger").json()]
    assert "job.verified" in types and types.count("payout.created") == 2


def test_dispute_sends_job_back(client):
    mech = signup(client, "Amina", mode="paid")
    jid = client.post("/api/jobs", json={"point_id": 4}, headers=mech).json()["id"]
    client.post(f"/api/jobs/{jid}/join", json={"role": "mechanic", "paid": True}, headers=mech)
    client.post(f"/api/jobs/{jid}/complete", json={}, headers=mech)
    client.post(f"/api/jobs/{jid}/verify", json={"verdict": "working", "contact": "a@x"})
    j = client.post(f"/api/jobs/{jid}/verify", json={"verdict": "broken", "contact": "b@x", "note": "still dry"}).json()
    assert j["status"] == "in_progress" and j["verifications"] == [
        {**j["verifications"][0], "verdict": "broken"}]


def test_sms_flow_and_sms_verification(client):
    r = client.post("/api/sms/inbound", data={"from": "+256711111111", "text": "broken 3 no water since monday"})
    assert "BROKEN" in r.json()["reply"] and "repair job" in r.json()["reply"]
    r = client.post("/api/sms/inbound", data={"From": "+256711111111", "Body": "STATUS 3"})
    assert "BROKEN" in r.json()["reply"]
    r = client.post("/api/sms/inbound?format=twiml", data={"From": "+1", "Body": "hello"})
    assert r.headers["content-type"].startswith("application/xml") and "WaterPulse" in r.text
    assert "not found" in client.post("/api/sms/inbound", json={"phone": "+1", "message": "WORKING 999"}).json()["reply"]
    # phone numbers are masked in the public ledger
    assert all("711111111" not in str(e) for e in client.get("/api/ledger").json())

    # SMS "working" reports from two different phones verify a completed repair
    mech = signup(client, "Amina", mode="paid")
    jid = client.get("/api/jobs").json()[0]["id"]
    client.post(f"/api/jobs/{jid}/join", json={"role": "mechanic", "paid": True}, headers=mech)
    client.post(f"/api/jobs/{jid}/complete", json={}, headers=mech)
    client.post("/api/sms/inbound", data={"from": "+256722222222", "text": "MARCHE 3"})
    client.post("/api/sms/inbound", data={"from": "+256722222222", "text": "WORKING 3"})  # same phone: ignored
    assert client.get(f"/api/jobs/{jid}").json()["status"] == "awaiting_verification"
    client.post("/api/sms/inbound", data={"from": "+256733333333", "text": "inafanya 3"})
    assert client.get(f"/api/jobs/{jid}").json()["status"] == "verified"


def test_kobo_integration(client, monkeypatch):
    monkeypatch.setenv("WATERPULSE_KOBO_SECRET", "s3cret")
    sub = {"report/pump_id": "2", "report/status": "broken", "_submitted_by": "enumerator1"}
    assert client.post("/api/integrations/kobo?secret=bad", json=sub).status_code == 403
    assert client.post("/api/integrations/kobo?secret=s3cret", json=sub).status_code == 200
    assert client.get("/api/points/2").json()["reports"][0]["channel"] == "kobo"


def test_exports(client):
    client.post("/api/reports", json={"point_id": 3, "status": "broken"})
    assert client.get("/api/export/points.csv").text.startswith("id,wpdx_id,lat")
    gj = client.get("/api/export/points.geojson").json()
    assert gj["type"] == "FeatureCollection" and len(gj["features"]) == 4
    w = client.get("/api/export/wpdx-reports.csv").text.splitlines()
    assert w[0].startswith("#lat_deg") and ",No," in w[1]
    x = client.get("/api/xlsform")
    assert x.status_code == 200 and x.content[:2] == b"PK"


def test_webhooks_ssrf_guard_and_signature(client, monkeypatch):
    u = signup(client, "Dev")
    assert client.post("/api/webhooks", json={"url": "http://127.0.0.1:9/x"}, headers=u).status_code == 422
    assert client.post("/api/webhooks", json={"url": "file:///etc/passwd"}, headers=u).status_code == 422
    assert client.post("/api/webhooks", json={"url": "https://e.org", "events": ["nope"]}, headers=u).status_code == 422
    monkeypatch.setenv("WATERPULSE_ALLOW_PRIVATE_WEBHOOKS", "1")
    delivered = []
    monkeypatch.setattr(main.webhooks, "deliver", lambda hooks, ev: delivered.append(ev["type"]))
    h = client.post("/api/webhooks", json={"url": "http://localhost:9/x", "events": ["report.created"]}, headers=u)
    assert h.status_code == 201
    client.post("/api/reports", json={"point_id": 2, "status": "broken"})
    assert delivered == ["report.created"]
    body = b'{"a":1}'
    assert verify("k", body, sign("k", body)) and not verify("k", body, sign("other", body))
    assert client.delete(f"/api/webhooks/{h.json()['id']}", headers=u).json() == {"ok": True}


def test_auth_required(client):
    assert client.post("/api/jobs", json={"point_id": 1}).status_code == 401
    assert client.post("/api/jobs", json={"point_id": 1}, headers={"Authorization": "Bearer nope"}).status_code == 401
