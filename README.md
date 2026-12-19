# 💧 WaterPulse

**Project website:** https://deephduc.github.io/CFH/ · **Demo video (2 min):** https://youtu.be/XPyIan02COQ · [![CI](https://github.com/DeePhDUC/CFH/actions/workflows/ci.yml/badge.svg)](https://github.com/DeePhDUC/CFH/actions/workflows/ci.yml)

**Find, fix and verify broken rural water points, using open government data, machine learning, and a community repair network anyone can join.**

> Built for the *Code for Humanity* hackathon. 100% open source (MIT). No API keys, no paid services.

![Map of 440k water points coloured by breakdown risk](docs/screenshots/1-map.png)

---

## The problem nobody has solved

Governments and NGOs across Africa and South Asia have mapped hundreds of thousands of rural hand pumps, wells and taps. That data is public, through the [Water Point Data Exchange (WPdx)](https://www.waterpointdata.org). Using the live WPdx+ API, we found:

| | |
|---|---|
| Water points mapped | **440,266** in **19 countries** (Nigeria, Uganda, Sierra Leone, Liberia, Ghana, Ethiopia, Kenya, Tanzania, Bangladesh, …) |
| Recorded as broken | **92,529** |
| **Not checked in over 5 years** | **≈ 410,000 (93%)** |

The third row is the real problem. **Nobody knows which pumps work today.** A district water officer may have a budget for a few repairs a month, one or two mechanics and a motorbike, and a spreadsheet that is years out of date. So repairs happen by guesswork, broken pumps stay broken for months, and families (usually women and girls) walk hours to fetch unsafe water.

## What WaterPulse does

1. **🔮 Predicts which pumps are broken *today*.** A gradient-boosted model trained on 411,348 real inspections estimates each point's breakdown risk. It uses pump age, technology, management, payment model, past breakdowns, remoteness, and how many nearby pumps have failed.
2. **🎯 Ranks where to act first.** Districts and individual pumps are ranked by *people who would regain water*, so limited money goes where it helps most. A **preventive-maintenance list** flags working pumps most likely to fail next, because servicing a pump costs far less than repairing it after a breakdown. A **printable district action sheet** (`/district?country=…&adm1=…`) puts the whole plan on one page for offices that work on paper.
3. **🔍 Cuts wasted field visits.** Re-surveying every water point is how stale data is fixed today, and it's slow and expensive. Targeting visits with the model needs **72% fewer visits** to find the same number of broken points (125 instead of 445 per 100 found, from held-out validation). **Smart inspection** (`/api/inspect`, and the "Smart inspection" goal in the trip planner) sends people to the pumps where the model is least sure. Their value is scored as people served × 4·p·(1−p), so each visit teaches the most.
4. **🛵 Plans the mechanic's day.** Choose a base and a driving budget, and WaterPulse solves an orienteering problem (greedy insertion plus 2-opt) to choose and order the repairs that restore water to the most people.
5. **📱 Lets anyone update the data.** Reports come in from the web app (which works offline and syncs later), from **plain SMS on a $10 phone** (`BROKEN 12345`, in English, French or Swahili), from a **USSD menu** (`*384*…#`: works on every phone, no credit or data needed), or from **KoboToolbox/ODK** field forms. Each report refreshes the map.
6. **🤝 Turns every broken pump into a repair job anyone can join.**
   - **Volunteers** donate time: transport, organising, helping the mechanic.
   - **Local mechanics and pump minders** can **earn** a share of the bounty.
   - **Sponsors** (diaspora, churches, Rotary clubs, companies, NGOs) pledge money to a specific pump.
   - **Money is only released after 2 community members outside the repair team confirm water is flowing.** Team members can't verify their own work or fund their own job, each person verifies only once, and a "still broken" report sends the job back.
   - **Evidence:** teams and neighbours attach before/after **photos**. The server checks the file type from its bytes and strips JPEG metadata (EXIF, GPS, camera serial) before storing it. Verifiers can attach their **GPS position**, which is rejected if it's more than 2 km from the pump. `WATERPULSE_REQUIRE_GPS=1` makes it mandatory.
   - Every report, pledge, verification and payout is written to a **public ledger**.
7. **🔌 Plugs into the tools governments and NGOs already use.** It has a full REST API (OpenAPI docs), signed webhooks, CSV and GeoJSON exports, a KoboToolbox receiver, an SMS gateway endpoint, and an export in the **WPdx standard** so community reports can go back to the global dataset. That closes the loop on stale data.

## How well does the prediction work?

We validated honestly. **Whole districts are held out** (5-fold GroupKFold by `adm2`), so the model is scored on places it has never seen:

| Metric | Value |
|---|---|
| ROC AUC | **0.843** (baseline using each country's breakdown rate: 0.673) |
| Precision in top-10% riskiest | **80%** of flagged points really were broken |
| Lift vs. random inspection | **3.55×** |

**Strongest predictors:** how many nearby points are broken, the country, whether users pay fees, who manages the point, the pump technology, local population, and years since installation or last repair.

**Avoiding leakage:** some WPdx columns (`served_population`, `pressure`, `crucialness`, `rehab_priority`, `cluster_size`) are calculated *after* functionality is known. For example, for broken points `served_population` equals the people who would regain access. We exclude them from the model and use them only to estimate impact. The full model card is served at `/api/model`.

**Impact numbers are conservative:** the people restored by one repair are capped at the pump's design capacity (for example about 300 people for a hand pump). WPdx population figures overlap between nearby points.

## Screenshots

| Repair trip planner | Fix-It Board job |
|---|---|
| ![trip](docs/screenshots/3-plan.png) | ![job](docs/screenshots/6-job.png) |

| Photo evidence on a repair | Preventive maintenance list |
|---|---|
| ![evidence](docs/screenshots/14-evidence.png) | ![maintenance](docs/screenshots/12-maintenance.png) |

| Printable district action sheet | Mobile, in French |
|---|---|
| ![sheet](docs/screenshots/13-district-sheet.png) | ![mobile](docs/screenshots/9-mobile-fr.png) |

| Where to act first (district view) | Impact & public ledger |
|---|---|
| ![district](docs/screenshots/2-district.png) | ![impact](docs/screenshots/8-impact.png) |

## Quick start

```bash
git clone https://github.com/DeePhDUC/CFH.git && cd CFH
make setup        # venv + deps + builds the SQLite DB from the committed scored data (~1 min)
make run          # http://localhost:8000   (API docs: http://localhost:8000/docs)
make test         # 30 unit + API tests (+1 browser test when Playwright is installed)
make e2e          # optional: full browser test of the repair loop (installs Playwright)
make demo         # optional: re-record the captioned demo video (needs ffmpeg)
```

Or with Docker: `docker build -t waterpulse . && docker run -p 8000:8000 waterpulse`. A `render.yaml` is included for one-click hosting on Render's free tier. *(The Docker and Render configs haven't been tested by the authors yet.)*

To rebuild everything from scratch with fresh WPdx data:
```bash
make data         # downloads all 440k points from the open WPdx API (no key)
make train        # retrains the model, rescores every point, reloads the DB
```

## Try the API

```bash
# Where should Uganda send mechanics first?
curl "localhost:8000/api/regions?country=Uganda"

# Plan a one-day repair trip from Arua, 150 km budget, 6 repairs
curl -X POST localhost:8000/api/route -H 'content-type: application/json' \
     -d '{"start_lat":3.02,"start_lon":30.91,"max_km":150,"max_stops":6}'

# A villager texts from a basic phone (any SMS gateway can forward this)
curl -X POST localhost:8000/api/sms/inbound -d 'from=+256700000000' -d 'text=BROKEN 162042 handle snapped'

# ...or dials the USSD menu (this is what the gateway sends after: 1 = broken, pump 162042, 2 = no water)
curl -X POST localhost:8000/api/ussd -d 'sessionId=abc' -d 'phoneNumber=+256700000000' -d 'text=1*162042*2'

# Working pumps to service before they fail, in Arua district
curl "localhost:8000/api/maintenance?country=Uganda&adm2=Arua&limit=10"

# Printable district action sheet (open in a browser and print to PDF)
open "http://localhost:8000/district?country=Uganda&adm1=Northern&adm2=Arua"
```

## Architecture

```
WPdx open API ──► pipeline/fetch_data.py ──► data/raw/wpdx.parquet (440k rows)
                                                 │
                     waterpulse_core/features.py │  feature engineering, kNN spatial features
                         pipeline/train.py       ▼  HistGradientBoosting + spatial CV
                                         data/processed/points.parquet + model_card.json
                                                 │ pipeline/load_db.py
                                                 ▼
  SMS gateway ─┐                         SQLite (single file, self-hostable)
  USSD gateway ┤                         points · reports · jobs · users · pledges · evidence
  KoboToolbox ─┼──► FastAPI server/ ◄──► payouts · verifications · webhooks · events (ledger)
  Web app ─────┘        │
  (offline PWA,         └──► signed webhooks ──► Slack / n8n / dashboards / mobile-money gateway
   Leaflet + OSM)
```

| Layer | Tech (all open source) |
|---|---|
| Data | WPdx+ open API, pandas, pyarrow |
| Model | scikit-learn HistGradientBoostingClassifier, BallTree kNN |
| API | FastAPI, SQLite (WAL), OpenAPI docs |
| Web | Vanilla JS, Leaflet, OpenStreetMap, service worker (offline), EN/FR/SW |
| Field | SMS and USSD (any gateway), ODK/KoboToolbox XLSForm, printable district sheets |
| Routing | Built-in orienteering heuristic; optional self-hosted OSRM for road distances |
| Quality | pytest (API, model features, routing, security checks), Playwright browser test, GitHub Actions CI |

## Payments: open and pluggable

WaterPulse never holds money. Sponsors *pledge*; verified repairs *release* pledges into *payouts*. A `PayoutProvider` (`server/payments.py`) then moves the money:
- `manual` (default): a partner NGO or district office pays in cash or mobile money and the ledger records it.
- `webhook`: emits a signed `payout.created` event so an external system (an M-Pesa / MTN MoMo gateway, Mojaloop, Open Collective) can pay automatically.

Set it with `WATERPULSE_PAYOUT_PROVIDER=webhook`.

## Configuration

| Env var | Default | Purpose |
|---|---|---|
| `WATERPULSE_DB` | `data/waterpulse.db` | SQLite path |
| `WATERPULSE_VERIFICATIONS_REQUIRED` | `2` | community confirmations needed to release money |
| `WATERPULSE_PAYOUT_PROVIDER` | `manual` | `manual` or `webhook` |
| `WATERPULSE_KOBO_SECRET` | – | shared secret for the KoboToolbox receiver |
| `WATERPULSE_ALLOW_PRIVATE_WEBHOOKS` | – | allow localhost webhooks (development only) |
| `WATERPULSE_REQUIRE_GPS` | – | require on-site GPS to verify a repair |
| `WATERPULSE_MAX_VERIFY_KM` | `2` | how close (km) a verifier's GPS must be to the pump |
| `WATERPULSE_UPLOADS` | `data/uploads` | where repair photos are stored |
| `WATERPULSE_OSRM_URL` | – | OSRM server for real road distances in trip plans (falls back to straight-line) |

## Honest limitations and roadmap

- **The model's prediction for today is an extrapolation.** It learned P(broken | features) at inspection time, and we age each pump to today. Every new community report improves the picture. Planned: retrain on the community reports and calibrate per country.
- **Verification can still be gamed** by someone inventing contacts on the web form, and phone GPS can be spoofed. SMS/USSD verification (one phone, one vote), GPS proximity checks and photo evidence make fraud harder, not impossible. Planned: OTP phone confirmation and reputation scores for verifiers.
- **Route distances** are straight-line × 1.35 unless you point `WATERPULSE_OSRM_URL` at an OSRM server. OSRM support is tested with a mocked server only.
- **USSD** needs a gateway account and a short code from a local provider. The menu is stateless (it rebuilds from the `text` field), so it works with any standard gateway.
- **Accounts** use simple bearer tokens. Planned: phone-number login with OTP.
- **Planned:** spare-parts supplier inventory, SMS alerts to pump minders for the preventive-maintenance list, and more languages (Hausa, Luganda, Amharic, Krio, Bangla).

## Why this can last

- **Costs almost nothing to run:** one small server or a free tier, SQLite, and no paid APIs.
- **Self-hostable by any ministry or NGO**, and data stays in-country.
- **The data gets better with use:** every report feeds back to WPdx and improves the next model.
- **The repair economy pays for itself:** sponsors fund verified outcomes rather than activities, and local mechanics earn income.

## Data and attribution

Water point data: **Water Point Data Exchange (WPdx+)**, https://www.waterpointdata.org, compiled from government ministries and NGOs (Federal Ministry of Water Resources Nigeria, Ministry of Water and Environment Uganda, WaterAid, UNHCR and many others). WPdx publishes this data as free and open; please credit WPdx and the original sources. Map tiles © OpenStreetMap contributors. Leaflet (BSD-2).

## Demo video

`make demo` records a captioned walkthrough of the real app (about 2:10) to `docs/demo/waterpulse-demo.mp4`. Add `PIPER=<piper binary> VOICE=<voice.onnx>` to narrate it with [Piper](https://github.com/rhasspy/piper), an open-source, offline text-to-speech engine. Each voice clip is synced to its scene using colour markers found in the recording (script: [docs/record_demo.py](docs/record_demo.py), narration: [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md)).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Translators, water engineers, district officers and data scientists are as welcome as developers. Please read the [Code of Conduct](CODE_OF_CONDUCT.md), and report security issues privately ([SECURITY.md](SECURITY.md)).

## License

MIT. See [LICENSE](LICENSE).
