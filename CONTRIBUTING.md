# Contributing to WaterPulse

Thank you for helping more people get safe water. You don't need to be a programmer to help.

## Ways to help

| You are… | You can… |
|---|---|
| A speaker of Hausa, Luganda, Amharic, Krio, Bangla, Yoruba, Twi… | Add a language to `static/i18n.js`, `server/sms.py` (SMS keywords) and `server/ussd.py` (USSD menu) |
| A water engineer, pump mechanic or district water officer | Correct the repair cost guide in `server/payments.py`, tell us what the district sheet is missing, open an issue about how repairs really work where you live |
| A data scientist | Improve the model (`waterpulse_core/features.py`, `pipeline/train.py`): calibration per country, better spatial features, retraining on community reports. Keep validation **spatial** (hold out whole districts) and never use leaked columns (see the README) |
| A developer | Pick an issue labelled `good first issue`, or something from the roadmap in the README: OTP phone login, mobile-money payout providers, USSD session storage, OSRM routing improvements |
| An NGO or government office | Pilot it. Open an issue and we'll help you self-host it |

## Development setup

```bash
make setup                                  # venv, dependencies, database (about a minute)
make run                                    # http://localhost:8000, API docs at /docs
make test                                   # unit and API tests
pip install -r requirements-dev.txt && .venv/bin/playwright install chromium
.venv/bin/pytest tests/e2e                  # optional browser test
```

No API keys or paid services are needed for anything.

## Pull requests

- Keep each pull request focused on one change, and add or update tests. `pytest` must pass.
- No new dependency unless it is open source and genuinely needed. The app has to keep running on a cheap server with an unreliable connection.
- UI changes must work on a 360px-wide phone, be usable by keyboard, and keep every user-visible string translatable.
- Never put personal data (phone numbers, names of people reporting) in the public ledger, logs or exports.
- By contributing you agree that your contribution is licensed under the MIT License.

## Data

Water point data comes from the Water Point Data Exchange (WPdx+) and its government and NGO sources. Please keep the attribution intact.
