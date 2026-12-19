"""SMS / USSD command parser — lets anyone with a $10 feature phone report a water point.

Works with any SMS gateway that can forward messages over HTTP (e.g. open-source
RapidPro / TextIt, FrontlineSMS, SMSSync, or Twilio/Africa's Talking).

Commands (case-insensitive, English / French / Swahili keywords):
  BROKEN 12345 [note]     | CASSE 12345 | IMEHARIBIKA 12345   -> report broken
  WORKING 12345 [note]    | MARCHE 12345 | INAFANYA 12345     -> report working
  STATUS 12345            | ETAT 12345 | HALI 12345           -> get status
  HELP                    | AIDE | MSAADA
"""
from __future__ import annotations

import re
from dataclasses import dataclass

KEYWORDS = {
    "broken": {"BROKEN", "BROKE", "CASSE", "PANNE", "IMEHARIBIKA", "MBOVU"},
    "working": {"WORKING", "OK", "FIXED", "MARCHE", "REPARE", "INAFANYA", "NZURI"},
    "status": {"STATUS", "ETAT", "HALI"},
    "help": {"HELP", "AIDE", "MSAADA", "?"},
}

HELP_TEXT = ("WaterPulse: text BROKEN <pump id> or WORKING <pump id> to report a water point. "
             "STATUS <pump id> to check it. The pump ID is on the sign/plate or the WaterPulse map.")


@dataclass
class SmsCommand:
    action: str            # broken | working | status | help | unknown
    point_id: int | None = None
    note: str = ""


def parse_sms(text: str) -> SmsCommand:
    t = (text or "").strip()
    if not t:
        return SmsCommand("help")
    m = re.match(r"^\s*([A-Za-z?]+)\s*#?\s*(\d+)?\s*(.*)$", t, re.S)
    if not m:
        return SmsCommand("unknown")
    word, num, rest = m.group(1).upper(), m.group(2), (m.group(3) or "").strip()
    for action, words in KEYWORDS.items():
        if word in words:
            if action in ("broken", "working", "status") and not num:
                return SmsCommand("unknown")
            return SmsCommand(action, int(num) if num else None, rest[:500])
    return SmsCommand("unknown")


def mask_phone(phone: str) -> str:
    """Never publish full phone numbers in the public ledger."""
    digits = re.sub(r"\D", "", phone or "")
    return f"sms:***{digits[-3:]}" if digits else "sms:anonymous"
