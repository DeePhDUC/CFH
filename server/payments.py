"""Pluggable payout providers.

WaterPulse never holds money itself. Sponsors *pledge*; when the community verifies a
repair, pledges are released and payouts are created. A provider then moves the money.

- `manual`  (default): payout recorded as `pending`; a partner NGO / district office pays
             in cash or mobile money and marks it paid. Fully transparent in the ledger.
- `webhook`: same as manual, but a `payout.created` event is also sent to subscribed
             webhooks, so an external system (e.g. an M-Pesa / MTN MoMo gateway, Open
             Collective, Mojaloop) can execute it automatically.

Add a provider by subclassing PayoutProvider and registering it in PROVIDERS.
"""
from __future__ import annotations

import os


class PayoutProvider:
    name = "base"
    emits_event = False

    def create_payout(self, *, job_id: int, user: dict, amount_usd: float) -> dict:
        return {"status": "pending", "provider": self.name}


class ManualProvider(PayoutProvider):
    name = "manual"


class WebhookProvider(PayoutProvider):
    name = "webhook"
    emits_event = True


PROVIDERS = {p.name: p for p in (ManualProvider(), WebhookProvider())}


def get_provider() -> PayoutProvider:
    return PROVIDERS.get(os.environ.get("WATERPULSE_PAYOUT_PROVIDER", "manual"), PROVIDERS["manual"])


def split_evenly(total: float, n: int) -> list[float]:
    """Split money into n shares that sum exactly to total (to the cent)."""
    if n <= 0:
        return []
    cents = round(total * 100)
    base, rem = divmod(cents, n)
    return [(base + (1 if i < rem else 0)) / 100 for i in range(n)]


# Rough repair-cost guide (USD) by technology; shown as an *estimate* to sponsors.
COST_GUIDE = [
    ("motor", 600), ("solar", 500), ("tap", 100), ("hand pump", 150), ("afridev", 150),
    ("india mark", 150), ("rope", 60), ("bush", 150),
]


def estimate_cost(tech: str | None) -> float:
    t = (tech or "").lower()
    for key, cost in COST_GUIDE:
        if key in t:
            return float(cost)
    return 200.0
