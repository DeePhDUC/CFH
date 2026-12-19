# Security policy

WaterPulse handles community reports, contact details of volunteers, and records of money pledged for repairs. Please help keep it safe.

## Reporting a vulnerability

Please **don't open a public issue**. Use GitHub's private vulnerability reporting ("Security" tab, then "Report a vulnerability"). We aim to reply within 7 days.

## What's already in place

- Contact details are never shown publicly. Phone numbers are masked or hashed in the ledger. Verifier phone numbers and emails are stored only as SHA-256 hash prefixes, used to stop duplicate votes.
- Webhook URLs are checked against private, loopback and link-local addresses (SSRF guard). Deliveries are HMAC-SHA256 signed.
- Uploaded photos are type-checked from their bytes, limited to 5 MB, renamed to random IDs, and JPEG metadata (EXIF/GPS/camera serial) is stripped.
- Write endpoints are rate-limited. All SQL uses bound parameters. HTML output is escaped.

## Known limitations (see README)

- Accounts are bearer tokens with no OTP phone check yet. Someone determined can create fake verifier identities on the web form. Requiring GPS (`WATERPULSE_REQUIRE_GPS=1`) and SMS/USSD verification makes this harder.
- The rate limiter is in-memory. Use a reverse proxy limiter in production.
