"""Measure precision on REAL filings: export findings, label by hand, score.

This gives precision only. Recall needs someone to read whole filings and list
every change, which a sample of the tool's own findings cannot reveal.
"""
from __future__ import annotations

from collections import defaultdict
import csv
from math import sqrt
from pathlib import Path

from .intel_store import IntelStore, stable_id

VERDICTS = ("real_change", "noise", "unsure")
FIELDS = ("event_id", "name", "form", "filing_date", "category", "change_type",
          "old_quote", "new_quote", "source_url", "verdict", "notes")


def _cell(value: object) -> str:
    text = str(value or "")
    # Keep spreadsheet apps from running filing text as a formula.
    return "'" + text if text[:1] in "=+-@" else text


def export_labels(store: IntelStore, out: str | Path, *, sample: int = 50) -> dict:
    """Write a repeatable pseudo-random sample with an empty verdict column."""
    out = Path(out)
    if out.exists():
        raise ValueError(f"{out} already exists; labels are never overwritten")
    if sample < 1:
        raise ValueError("Sample size must be at least 1")
    events = store.events()
    if not events:
        raise ValueError("No findings to label. Run a scan first")
    chosen = sorted(events, key=lambda e: stable_id("label-sample", e["event_id"]))[:sample]
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, FIELDS)
        writer.writeheader()
        for e in chosen:
            writer.writerow({k: _cell(v) for k, v in {
                **{f: e.get(f) for f in FIELDS[:6]},
                "old_quote": (e.get("old_evidence") or {}).get("quote"),
                "new_quote": (e.get("new_evidence") or {}).get("quote"),
                "source_url": e["source_url"]}.items()})
    return {"file": str(out), "exported": len(chosen), "total_findings": len(events),
            "verdicts": list(VERDICTS), "fictional_data": store.is_demo()}


def wilson(good: int, total: int) -> list[float]:
    """95% interval that stays sensible for small samples."""
    z, p = 1.96, good / total
    centre = p + z * z / (2 * total)
    spread = z * sqrt(p * (1 - p) / total + z * z / (4 * total * total))
    scale = 1 + z * z / total
    return [round(max(0, (centre - spread) / scale), 3), round(min(1, (centre + spread) / scale), 3)]


def score_labels(path: str | Path) -> dict:
    with Path(path).open(newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    counts: dict[str, dict[str, int]] = defaultdict(lambda: dict.fromkeys(VERDICTS, 0))
    unlabeled = 0
    for number, row in enumerate(rows, 2):
        verdict = (row.get("verdict") or "").strip().lower()
        if not verdict:
            unlabeled += 1
        elif verdict not in VERDICTS:
            raise ValueError(f"Row {number}: verdict must be one of {', '.join(VERDICTS)}")
        else:
            counts[row["category"]][verdict] += 1

    def summary(c):
        judged = c["real_change"] + c["noise"]
        return {**c, "precision": round(c["real_change"] / judged, 3) if judged else None,
                "interval_95": wilson(c["real_change"], judged) if judged else None}
    total = {v: sum(c[v] for c in counts.values()) for v in VERDICTS}
    return {"status": "partly_labeled" if unlabeled else "labeled", "rows": len(rows),
            "unlabeled": unlabeled, "overall": summary(total),
            "categories": {k: summary(v) for k, v in sorted(counts.items())},
            "recall": "not measured: a sample of findings cannot show what was missed"}
