"""USSD menu: works on every mobile phone, no data plan, and is usually free for the user.

Implements the de-facto gateway contract used by Africa's Talking, Hubtel, Arkesel and
others: the gateway POSTs `sessionId`, `phoneNumber`, `serviceCode` and `text` (all
answers so far joined by '*'); we reply with plain text starting with "CON " (ask more)
or "END " (finish).

    root  -> 1 broken / 2 working / 3 status / 4 Kiswahili / 5 Français
    1     -> pump id -> problem (1-4) -> END
    2, 3  -> pump id -> END
"""
from __future__ import annotations

from dataclasses import dataclass

T = {
    "en": {
        "menu": "WaterPulse\n1. Pump is BROKEN\n2. Pump is WORKING\n3. Check a pump\n4. Kiswahili\n5. Français",
        "id": "Enter the pump number (on the plate or map):",
        "problem": "What is wrong?\n1. Handle/pump broken\n2. No water comes out\n3. Water is dirty/salty\n4. Other",
        "problems": ["handle or pump broken", "no water comes out", "water dirty or salty", "other problem"],
        "bad_id": "That pump number was not found. Please check and dial again.",
        "invalid": "Invalid choice. Please dial again.",
        "thanks": "Thank you! Pump {id} recorded as {status}.",
        "job": " A repair team is being organised.",
        "status_broken": "reported BROKEN", "status_ok": "last seen working",
        "status": "Pump {id} ({place}): {state} on {date}. Breakdown risk {risk}%.",
        "BROKEN": "BROKEN", "WORKING": "WORKING",
    },
    "sw": {
        "menu": "WaterPulse\n1. Kisima KIMEHARIBIKA\n2. Kisima KINAFANYA KAZI\n3. Angalia kisima",
        "id": "Weka namba ya kisima (kwenye kibao au ramani):",
        "problem": "Tatizo ni nini?\n1. Mkono/pampu imevunjika\n2. Maji hayatoki\n3. Maji machafu/chumvi\n4. Lingine",
        "problems": ["mkono au pampu imevunjika", "maji hayatoki", "maji machafu au chumvi", "tatizo lingine"],
        "bad_id": "Namba ya kisima haikupatikana. Tafadhali angalia na upige tena.",
        "invalid": "Chaguo si sahihi. Tafadhali piga tena.",
        "thanks": "Asante! Kisima {id} kimerekodiwa: {status}.",
        "job": " Timu ya ukarabati inaandaliwa.",
        "status_broken": "kiliripotiwa KIMEHARIBIKA", "status_ok": "kilionekana kikifanya kazi",
        "status": "Kisima {id} ({place}): {state} tarehe {date}. Hatari ya kuharibika {risk}%.",
        "BROKEN": "KIMEHARIBIKA", "WORKING": "KINAFANYA KAZI",
    },
    "fr": {
        "menu": "WaterPulse\n1. Pompe EN PANNE\n2. Pompe FONCTIONNE\n3. Vérifier une pompe",
        "id": "Entrez le numéro de la pompe (plaque ou carte) :",
        "problem": "Quel est le problème ?\n1. Bras/pompe cassé\n2. Pas d'eau\n3. Eau sale/salée\n4. Autre",
        "problems": ["bras ou pompe cassé", "pas d'eau", "eau sale ou salée", "autre problème"],
        "bad_id": "Numéro de pompe introuvable. Vérifiez et recomposez.",
        "invalid": "Choix invalide. Veuillez recomposer.",
        "thanks": "Merci ! Pompe {id} enregistrée : {status}.",
        "job": " Une équipe de réparation s'organise.",
        "status_broken": "signalée EN PANNE", "status_ok": "vue en marche",
        "status": "Pompe {id} ({place}) : {state} le {date}. Risque de panne {risk}%.",
        "BROKEN": "EN PANNE", "WORKING": "FONCTIONNE",
    },
}


@dataclass
class Step:
    """What the menu wants next. `action` set means: perform it, then `end` with a message."""
    reply: str = ""
    lang: str = "en"
    action: str | None = None        # broken | working | status
    point_id: int | None = None
    note: str = ""


def step(text: str) -> Step:
    parts = [p.strip() for p in (text or "").split("*")] if text else []
    lang = "en"
    if parts and parts[0] in ("4", "5"):
        lang = "sw" if parts[0] == "4" else "fr"
        parts = parts[1:]
    t = T[lang]
    if not parts:
        return Step("CON " + t["menu"], lang)
    choice = parts[0]
    if choice not in ("1", "2", "3"):
        return Step("END " + t["invalid"], lang)
    if len(parts) == 1:
        return Step("CON " + t["id"], lang)
    if not parts[1].isdigit() or int(parts[1]) <= 0:
        return Step("END " + t["bad_id"], lang)
    pid = int(parts[1])
    if choice == "3":
        return Step(lang=lang, action="status", point_id=pid)
    if choice == "2":
        return Step(lang=lang, action="working", point_id=pid)
    if len(parts) == 2:
        return Step("CON " + t["problem"], lang, point_id=pid)  # caller checks the pump exists first
    if parts[2] not in ("1", "2", "3", "4"):
        return Step("END " + t["invalid"], lang)
    return Step(lang=lang, action="broken", point_id=pid, note=t["problems"][int(parts[2]) - 1])
