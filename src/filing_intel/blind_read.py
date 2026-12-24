"""List every changed passage between two prospectuses, with no model involved.

An analyst marks what matters without seeing what the tool found. Those marks
are the answer key for recall: anything marked that the tool missed is a miss.
Funds come from the pilot list but not from the 20 used in development.
"""
from __future__ import annotations

import argparse
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
import re
import sys

from .categories import EvidenceSlice, _match_pairs
from .fund_pull import load_coverage, pull
from .sec import SecClient
from .universe import load_snapshots

SHORT = 28


def passages(text: str) -> list[EvidenceSlice]:
    """All text, split at sentences and lines. Short pieces join the next one, so none is lost."""
    ends = [m.end() for m in re.finditer(r"\n|(?<=[.!?])(?<!Mr\.)(?<!Ms\.)(?<!Dr\.)\s+(?=[A-Z(0-9])", text)] + [len(text)]
    result, start = [], 0
    for end in ends:
        quote = text[start:end].strip()
        if len(quote) < SHORT and end != len(text):
            continue
        if quote:
            result.append(EvidenceSlice(quote, text.index(quote, start)))
        start = end
    return result


def changed(before: str, after: str) -> list[dict]:
    old, new = passages(before), passages(after)
    rows = [{"change": kind, "before": o.quote if o else None, "after": n.quote if n else None,
             "position": n.offset if n else o.offset} for kind, o, n in _match_pairs(old, new)]
    # Removed text sits at its place in the old filing, which is close enough to read in order.
    return sorted(rows, key=lambda r: (r["position"], r["change"]))


def candidates() -> list[dict]:
    used = {f["ticker"] for f in load_coverage()}
    return [f for f in load_snapshots()[1] if f["ticker"] not in used]


def choose(results: list[dict], providers: dict[str, str], limit: int) -> list[dict]:
    """One fund per family, by a fixed hash, before anyone sees what a model finds."""
    chosen: dict[str, dict] = {}
    for item in sorted(results, key=lambda r: hashlib.sha256(r["ticker"].encode()).hexdigest()):
        if 0 < len(item["rows"]) <= limit:
            chosen.setdefault(providers[item["ticker"]], item)
    return list(chosen.values())


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Changed passages for a blind recall check")
    p.add_argument("--max-rows", type=int, default=70, help="Skip filings with more changed passages than this")
    p.add_argument("--out", default="artifacts/blind")
    args = p.parse_args(argv)
    today = date.today()
    funds = candidates()
    try:
        data = pull(SecClient(), funds, since=(today - timedelta(days=365)).isoformat(), today=today.isoformat())
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    results = []
    for fund in data["funds"]:
        pair = fund["comparison"]
        if not pair:
            print(f"SKIP {fund['ticker']} {fund['status']} {fund['errors'][:1]}")
            continue
        docs = {d["accession"]: d for d in fund["documents"]}
        new, old = docs[pair["current"]], docs[pair["earlier"]]
        rows = changed(old["normalized_text"], new["normalized_text"])
        print(f"SIZE {fund['ticker']} rows={len(rows)} characters={len(new['normalized_text'])}")
        results.append({"ticker": fund["ticker"], "name": fund["name"], "filed": new["filed"], "compared_with": old["filed"],
                        "accession": new["accession"], "earlier_accession": old["accession"],
                        "source_url": new["source_url"], "earlier_url": old["source_url"], "rows": rows})
    chosen = choose(results, {f["ticker"]: f["provider"] for f in funds}, args.max_rows)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "blind.json").write_text(json.dumps(chosen, indent=1) + "\n", encoding="utf-8")
    for item in chosen:
        print("BLIND " + json.dumps(item))
    return 0


if __name__ == "__main__":
    sys.exit(main())
