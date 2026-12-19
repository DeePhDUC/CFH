"""Browser end-to-end test: the whole repair loop through the real web UI.

Optional: needs `pip install -r requirements-dev.txt && playwright install chromium`.
Skipped automatically when Playwright or its browser is not available.
Runs its own server on a small temporary database, so it never touches real data.
"""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")
from server.db import Database  # noqa: E402
from tests.test_api import POINTS  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def base_url(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("e2e")
    d = Database(tmp / "e2e.db")
    with d.tx() as c:
        for p in POINTS:
            c.execute("""INSERT INTO points(id,lat,lon,country,adm1,adm2,adm3,tech,last_status,risk,model_p,
                         served_population,expected_people_affected,source_type,last_report,years_since_report)
                         VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?, 'Borehole', '2015-01-01', 9.9)""", (*p, round(p[9] * p[11])))
    port = _free_port()
    env = {**os.environ, "WATERPULSE_DB": str(tmp / "e2e.db"), "WATERPULSE_UPLOADS": str(tmp / "uploads"),
           "WATERPULSE_DISABLE_RATE_LIMIT": "1"}
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "server.main:app", "--port", str(port)],
                            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    yield url
    proc.terminate()
    proc.wait(timeout=10)


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # browser binary not installed
            pytest.skip(f"Chromium not available: {e}")
        yield b
        b.close()


def test_report_join_fix_verify_pay(base_url, browser):
    errors = []
    mech = browser.new_page()
    mech.on("pageerror", lambda e: errors.append(str(e)))
    mech.goto(base_url)
    mech.wait_for_function("document.querySelector('#s-points').textContent === '4'")

    # a villager reports point 2 broken -> a job opens automatically
    mech.click("[data-view=report]")
    mech.fill("#r-id", "2")
    mech.check("input[value=broken]")
    mech.click("#report-form button[type=submit]")
    mech.wait_for_function("document.querySelector('#toast').textContent.includes('repair job')")

    # a local mechanic joins the network and the job (paid)
    mech.click("[data-view=join]")
    mech.fill("#j-name", "Amina")
    mech.check("input[name=j-mode][value=paid]")
    mech.click("#join-form button[type=submit]")
    mech.wait_for_selector("#profile h2")
    mech.click("[data-view=jobs]")
    mech.click("#jobs [data-open]")
    mech.check("#jm-paid")
    mech.click("#jm-go")
    mech.wait_for_selector("#jm-done")
    assert mech.locator("#pl-amt").count() == 0  # team members cannot fund their own job

    # a sponsor pledges from another browser
    sponsor = browser.new_context().new_page()
    sponsor.goto(base_url + "/#jobs")
    sponsor.click("#jobs [data-open]")
    sponsor.fill("#pl-amt", "120")
    sponsor.fill("#pl-name", "Rotary Club")
    sponsor.click("#pl-go")
    sponsor.wait_for_function("document.querySelector('#modal-body').textContent.includes('Rotary Club')")

    mech.click("#modal .close")
    mech.click("#jobs [data-open]")
    mech.click("#jm-done")
    mech.wait_for_function("document.querySelector('#modal-body h2').textContent.includes('Needs verification')")

    # two community members outside the team confirm water flows -> money released
    for name, phone in [("Grace", "+256700000001"), ("John", "+256700000002")]:
        v = browser.new_context().new_page()
        v.goto(base_url + "/#jobs")
        v.select_option("#job-filter", "awaiting_verification")
        v.click("#jobs [data-open]")
        v.fill("#v-name", name)
        v.fill("#v-contact", phone)
        v.click("[data-v=working]")
        v.wait_for_function(f"document.querySelector('#modal-body').textContent.includes('{name}: working')")
    mech.click("#modal .close")
    mech.click("[data-view=join]")
    mech.wait_for_function("document.querySelector('#profile .kv').textContent.includes('$120')")
    assert not errors, errors
