"""Outgoing webhooks so any tool (Slack, a government dashboard, Zapier/n8n, an NGO's
CRM, a mobile-money payout service) can react to WaterPulse events in real time.

Each delivery is signed: header `X-WaterPulse-Signature: sha256=<hex hmac of body>`
using the per-webhook secret, so receivers can verify authenticity.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging

import httpx

log = logging.getLogger("waterpulse.webhooks")

EVENT_TYPES = [
    "report.created", "job.created", "job.member_joined", "job.pledged", "job.completed",
    "job.verification_added", "job.evidence_added", "job.verified", "job.disputed", "payout.created", "*",
]


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def verify(secret: str, body: bytes, signature: str) -> bool:
    return hmac.compare_digest(sign(secret, body), signature or "")


def matching(hooks: list[dict], event_type: str) -> list[dict]:
    out = []
    for h in hooks:
        evs = set(h["events"].split(","))
        if "*" in evs or event_type in evs:
            out.append(h)
    return out


def deliver(hooks: list[dict], event: dict, timeout: float = 5.0) -> list[tuple[int, int | str]]:
    """Synchronous delivery (run from a background task). Returns [(hook_id, status)]."""
    body = json.dumps(event, separators=(",", ":")).encode()
    results = []
    for h in matching(hooks, event["type"]):
        try:
            r = httpx.post(h["url"], content=body, timeout=timeout, headers={
                "Content-Type": "application/json",
                "User-Agent": "WaterPulse-Webhooks/1.0",
                "X-WaterPulse-Event": event["type"],
                "X-WaterPulse-Signature": sign(h["secret"], body),
            })
            results.append((h["id"], r.status_code))
        except httpx.HTTPError as e:
            log.warning("webhook %s failed: %s", h["id"], e)
            results.append((h["id"], str(e)))
    return results
