"""USSD, preventive maintenance, GPS-checked verification, photo evidence, district sheet, road routing."""
import struct

import pytest

from server import evidence, main, ussd
from tests.test_api import client, signup  # noqa: F401  (pytest fixture)


def _jpeg_with_exif() -> bytes:
    exif = b"Exif\x00\x00" + b"GPS-SECRET-SERIAL-123"
    app1 = b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sos = b"\xff\xda" + struct.pack(">H", 8) + b"\x01\x01\x00\x00\x3f\x00" + b"\x12\x34IMAGEDATA" + b"\xff\xd9"
    return b"\xff\xd8" + app0 + app1 + sos


@pytest.fixture()
def uploads(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "UPLOADS", tmp_path / "uploads")
    return tmp_path / "uploads"


def _job_awaiting_verification(client, point_id=1):  # noqa: F811
    mech = signup(client, "Amina", mode="paid")
    jid = client.post("/api/jobs", json={"point_id": point_id}, headers=mech).json()["id"]
    client.post(f"/api/jobs/{jid}/join", json={"role": "mechanic", "paid": True}, headers=mech)
    return jid, mech


def test_ussd_menu_report_and_status(client):  # noqa: F811
    post = lambda text, phone="+256700000009": client.post(  # noqa: E731
        "/api/ussd", data={"sessionId": "s1", "serviceCode": "*384*1#", "phoneNumber": phone, "text": text}).text
    assert post("").startswith("CON WaterPulse")
    assert post("1").startswith("CON") and "pump number" in post("1")
    assert post("1*3").startswith("CON") and "What is wrong" in post("1*3")
    done = post("1*3*2")
    assert done.startswith("END") and "BROKEN" in done and "repair team" in done
    assert client.get("/api/points/3").json()["reports"][0]["channel"] == "ussd"
    assert client.get("/api/points/3").json()["reports"][0]["note"] == "no water comes out"
    assert "BROKEN" in post("3*3")
    assert post("1*999").startswith("END") and "not found" in post("1*999*1")
    assert post("9").startswith("END")
    # Swahili and French menus
    assert "KIMEHARIBIKA" in post("4") and "KINAFANYA KAZI" in post("4*2*2")
    assert post("5").startswith("CON") and "EN PANNE" in post("5")
    assert all("700000009" not in str(e) for e in client.get("/api/ledger").json())


def test_ussd_step_parser():
    assert ussd.step("1*12*4").note == "other problem"
    assert ussd.step("2*abc").reply.startswith("END")
    assert ussd.step("4*1*5*1").lang == "sw"


def test_maintenance_lists_only_working_points_at_risk(client):  # noqa: F811
    m = client.get("/api/maintenance", params={"country": "Uganda"}).json()
    assert [p["id"] for p in m] == [2]  # point 2: last seen working, 70% risk; 3 is low risk; 1 and 4 broken


def test_verification_gps_must_be_near_the_pump(client):  # noqa: F811
    jid, mech = _job_awaiting_verification(client)
    client.post(f"/api/jobs/{jid}/complete", json={}, headers=mech)
    far = client.post(f"/api/jobs/{jid}/verify", json={"verdict": "working", "contact": "a@x", "lat": 2.5, "lon": 32.4})
    assert far.status_code == 422 and "km from this water point" in far.json()["detail"]
    ok = client.post(f"/api/jobs/{jid}/verify", json={"verdict": "working", "contact": "a@x", "lat": 0.301, "lon": 32.5})
    assert ok.status_code == 200
    v = ok.json()["verifications"][0]
    assert 0 < v["distance_km"] < 0.2


def test_require_gps_mode(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(main, "REQUIRE_GPS", True)
    jid, mech = _job_awaiting_verification(client)
    client.post(f"/api/jobs/{jid}/complete", json={}, headers=mech)
    assert client.post(f"/api/jobs/{jid}/verify", json={"verdict": "working", "contact": "a@x"}).status_code == 422


def test_photo_evidence_upload_strips_exif(client, uploads):  # noqa: F811
    jid, mech = _job_awaiting_verification(client)
    jpg = _jpeg_with_exif()
    r = client.post(f"/api/jobs/{jid}/evidence", headers=mech, data={"note": "new seals", "lat": "0.3", "lon": "32.5"},
                    files={"photo": ("after.jpg", jpg, "image/jpeg")})
    assert r.status_code == 201, r.text
    ev = r.json()["evidence"][0]
    assert ev["by_team"] == 1 and ev["distance_km"] == 0 and ev["name"] == "Amina"
    img = client.get(ev["url"])
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
    assert b"GPS-SECRET" not in img.content and b"IMAGEDATA" in img.content and img.content[:2] == b"\xff\xd8"
    # wrong type (even if it claims to be a JPEG), and anonymous users, are rejected
    bad = client.post(f"/api/jobs/{jid}/evidence", headers=mech, files={"photo": ("x.jpg", b"<script>", "image/jpeg")})
    assert bad.status_code == 415
    assert client.post(f"/api/jobs/{jid}/evidence", files={"photo": ("a.jpg", jpg, "image/jpeg")}).status_code == 401
    assert "job.evidence_added" in [e["type"] for e in client.get("/api/ledger").json()]


def test_strip_jpeg_metadata_is_safe_on_garbage():
    assert evidence.strip_jpeg_metadata(b"\xff\xd8garbage") == b"\xff\xd8garbage"
    assert evidence.sniff_image(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "webp"


def test_district_sheet(client):  # noqa: F811
    client.post("/api/reports", json={"point_id": 2, "status": "broken"})
    r = client.get("/district", params={"country": "Uganda", "adm1": "Central"})
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert "Central, Uganda" in r.text and "Repair first" in r.text and "preventive maintenance" in r.text and "smart inspection" in r.text
    assert client.get("/district", params={"country": "Atlantis"}).status_code == 404
    # user-controlled values are escaped
    assert "<script>" not in client.get("/district", params={"country": "Uganda", "adm2": "<script>"}).text


def test_route_uses_osrm_when_configured(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(main, "OSRM_URL", "http://osrm.local")
    monkeypatch.setattr(main, "osrm_route", lambda pts: {"km": 41.2, "geometry": [[p[0], p[1]] for p in pts]})
    r = client.post("/api/route", json={"start_lat": 0.3, "start_lon": 32.5, "max_km": 30, "max_stops": 5}).json()
    assert r["routing"] == "osrm" and r["road_km"] == 41.2 and len(r["geometry"]) == len(r["stops"]) + 2
    monkeypatch.setattr(main, "osrm_route", lambda pts: None)  # server down -> falls back silently
    r = client.post("/api/route", json={"start_lat": 0.3, "start_lon": 32.5, "max_km": 30, "max_stops": 5}).json()
    assert r["routing"].startswith("straight-line") and r["stops"]


def test_smart_inspection_targets_uncertain_points(client):  # noqa: F811
    ins = client.get("/api/inspect", params={"country": "Uganda"}).json()
    assert [p["id"] for p in ins] == [2]  # risk 0.70 is uncertain; 0.95/0.90 are near-certain, 0.10 too
    assert ins[0]["information_value"] == round(250 * 4 * 0.7 * 0.3)
    r = client.post("/api/route", json={"start_lat": 0.3, "start_lon": 32.5, "max_km": 30, "mode": "inspect"}).json()
    assert r["mode"] == "inspect" and [s["id"] for s in r["stops"]] == [2]
    # once someone reports on it, it is no longer worth inspecting
    client.post("/api/reports", json={"point_id": 2, "status": "working"})
    assert client.get("/api/inspect", params={"country": "Uganda"}).json() == []


def test_inspection_savings(client, tmp_path, monkeypatch):  # noqa: F811
    card = tmp_path / "card.json"
    card.write_text('{"metrics": {"base_rate": 0.2249, "precision_top10pct": 0.7987}}')
    monkeypatch.setattr(main, "MODEL_CARD", card)
    s = client.get("/api/inspection-savings").json()
    assert s["random_visits"] == 445 and s["targeted_visits"] == 125 and s["wasted_visits_avoided_pct"] == 72
