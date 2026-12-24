"""Decide what a fund analyst needs to see today, and what can wait.

Plain date rules, no model. Each change has a published date (the filing date)
and, when stated, an effective date.
"""
from __future__ import annotations

from datetime import date
import re

from .categories import comparison_key

NEW_DAYS = 30        # How long a newly published change counts as new.
SOON_DAYS = 30       # How far ahead an effective date becomes urgent.
GRACE_DAYS = 7       # How long a change stays after it takes effect.
SECTIONS = ("now", "new", "later", "noted", "archive")
OUT_OF_SCOPE = ("risk",)  # Counted in the brief, never listed.

_WORD = re.compile(r"[a-z0-9.%$]+")
_COMMON = frozenset("the a an of to in and or for on by with from its is are was will be has as at that this it "
                    "fund funds effective about date".split())


def _words(change: dict) -> set[str]:
    text = " ".join(str(change.get(k) or "") for k in ("old_value", "new_value", "description")).lower()
    return {w.strip(".") for w in _WORD.findall(text)} - _COMMON - {""}


def _figures(change: dict) -> set[str]:
    text = " ".join(str(change.get(k) or "") for k in ("old_value", "new_value"))
    return set(re.findall(r"\d[\d,]*(?:\.\d+)?\s?%|\$\s?\d[\d,.]*", text))


def same_change(a: dict, b: dict) -> bool:
    """Cautious on purpose: a repeat on screen is harmless, a wrong merge hides a change."""
    if a["ticker"] != b["ticker"]:
        return False
    if a["accession"] == b["accession"]:
        return a["category"] == b["category"] and comparison_key(a["evidence_quote"]) == comparison_key(b["evidence_quote"]) and _words(a) == _words(b)
    if _figures(a) != _figures(b):
        return False
    first, second = _words(a), _words(b)
    overlap = len(first & second) / max(1, min(len(first), len(second)))
    same_date = a["effective_date"] == b["effective_date"] and a["category"] == b["category"]
    return overlap >= (0.5 if same_date else 0.75)


def merge(changes: list[dict]) -> list[dict]:
    """One alert per change, with every filing that reports it, oldest first."""
    groups: list[list[dict]] = []
    for change in sorted(changes, key=lambda c: (c["filed"], c["accession"])):
        group = next((g for g in groups if any(same_change(change, other) for other in g)), None)
        if group is None:
            groups.append([change])
        else:
            group.append(change)
    alerts = []
    for group in groups:
        newest = group[-1]
        dated = [c for c in group if c["effective_date"]]
        effective = dated[-1]["effective_date"] if dated else None
        earlier = [c["effective_date"] for c in dated if c["effective_date"] != effective]
        moved = next((c["filed"] for c in dated if c["effective_date"] == effective), None) if earlier else None
        filings = {c["accession"]: {k: c[k] for k in ("accession", "form", "filed", "source_url", "evidence_quote")}
                   for c in group}
        alerts.append({**newest, "effective_date": effective,
                       "significance": "material" if any(c["significance"] == "material" for c in group) else "worth_noting",
                       # A moved date is news again. A plain repeat is not.
                       "published": moved or group[0]["filed"], "first_published": group[0]["filed"],
                       "previous_date": earlier[-1] if earlier else None,
                       "filings": list(filings.values())})
    return alerts


def place(alert: dict, today: date) -> tuple[str, str]:
    """Section and a short plain-language timing note."""
    age = (today - date.fromisoformat(alert["published"])).days
    recent = 0 <= age <= NEW_DAYS
    material = alert["significance"] == "material"
    if alert["effective_date"]:
        days = (date.fromisoformat(alert["effective_date"]) - today).days
        if days > 0:
            note = f"Takes effect in {days} day{'s' * (days != 1)}"
            soon = days <= SOON_DAYS
            if material:
                return ("now" if soon else "new" if recent else "later"), note
            return ("noted" if soon or recent else "archive"), note
        note = "Takes effect today" if days == 0 else f"Took effect {-days} day{'s' * (days != -1)} ago"
        if -days <= GRACE_DAYS:
            return ("now" if material else "noted"), note
        note = f"Already in effect since {alert['effective_date']}"
    elif alert["timing"] == "upcoming":
        note = "Announced, no date stated"
        if material:
            return ("new" if recent else "later"), note
    else:
        note = "In effect, no date stated"
    if recent:
        return ("new" if material else "noted"), note
    return "archive", note


def in_current_prospectus(change: dict) -> dict:
    """A new prospectus describes the fund as it is, so an undated change in it has happened.

    Lifecycle events are left alone: a pending merger may have no date yet.
    """
    if change.get("compared_with") and not change["effective_date"] and change["category"] != "fund_lifecycle":
        return {**change, "timing": "in_effect"}
    return change


def share_family_notices(items: list[dict]) -> list[dict]:
    """Show one notice once when a single filing makes it for several watched funds."""
    shown: list[dict] = []
    for item in items:
        twin = next((s for s in shown if item["ticker"] not in s["tickers"]
                     and s["accession"] == item["accession"] and s["effective_date"] == item["effective_date"]
                     and s["category"] == item["category"]
                     and comparison_key(s["evidence_quote"]) == comparison_key(item["evidence_quote"])
                     and len(_words(s) & _words(item)) >= 0.5 * min(len(_words(s)), len(_words(item)))), None)
        if twin:
            twin["tickers"].append(item["ticker"])
        else:
            shown.append({**item, "tickers": [item["ticker"]]})
    return shown


def build(changes: list[dict], today: str) -> dict[str, list[dict]]:
    now = date.fromisoformat(today)
    sections: dict[str, list[dict]] = {s: [] for s in SECTIONS}
    for alert in merge([in_current_prospectus(c) for c in changes if c["category"] not in OUT_OF_SCOPE]):
        section, note = place(alert, now)
        sections[section].append({**alert, "note": note})
    for name, items in sections.items():
        if name in ("now", "later"):
            items.sort(key=lambda a: (a["effective_date"] or "9999", a["ticker"]))
        else:
            items.sort(key=lambda a: (a["published"], a["ticker"]), reverse=True)
        sections[name] = share_family_notices(items)
    return sections
