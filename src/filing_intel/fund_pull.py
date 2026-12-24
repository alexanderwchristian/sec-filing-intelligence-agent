"""Pull a small, bounded set of recent fund filings from SEC EDGAR.

Looks filings up by fund series, because one registrant can file for hundreds of
funds. Compares each summary prospectus (497K) with the fund's previous one, and
reads supplements (497) for changes announced ahead of time. No model calls.
"""
from __future__ import annotations

import argparse
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

from .categories import _MONTHS, _match_score, _sentences, canonical_text, comparison_key, detect_events
from .sec import SecClient, archive_url
from .universe import load_snapshots

ROOT = Path(__file__).resolve().parents[2]
COVERAGE = ROOT / "evals" / "fund" / "coverage.json"
FORMS = ("497K", "497")
MAX_SUPPLEMENTS = 8
FEED = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={series}"
        "&type={form}&dateb=&owner=include&start={start}&count=100&output=atom")

_DATE = re.compile(r"\b(January|February|March|April|May|June|July|August|September|October|November|December)"
                   r"\s+(\d{1,2}),?\s+(20\d{2})\b")
_AHEAD = re.compile(r"\b(?:will|effective|expected|anticipated?s?|proposed|scheduled|on or about|through|until|"
                    r"approved|intends?)\b", re.I)


def load_coverage(path: str | Path = COVERAGE) -> list[dict]:
    wanted = json.loads(Path(path).read_text(encoding="utf-8"))["tickers"]
    known = {f["ticker"]: f for f in load_snapshots()[1]}
    unknown = [t for t in wanted if t not in known]
    if unknown or len(set(wanted)) != len(wanted):
        raise ValueError(f"Unknown or repeated fund tickers: {unknown or wanted}")
    return [known[t] for t in wanted]


def series_accessions(client, series: str, form: str, since: str) -> dict[str, str]:
    """Accession -> filing date for one fund series. Raises if the feed is not usable."""
    found: dict[str, str] = {}
    for start in range(0, 1000, 100):
        root = ET.fromstring(client._get(FEED.format(series=series, form=form, start=start)).content)
        if not root.tag.endswith("feed"):
            raise ValueError("SEC series feed has an unexpected format")
        entries = [e for e in root if e.tag.rsplit("}", 1)[-1] == "entry"]
        oldest = None
        for entry in entries:
            values = {n.tag.rsplit("}", 1)[-1]: (n.text or "").strip() for n in entry.iter()}
            accession, filed = values.get("accession-number", ""), values.get("filing-date", "")
            if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession) or not re.fullmatch(r"\d{4}-\d\d-\d\d", filed):
                raise ValueError("SEC series feed entry lacks an accession or date")
            oldest = min(oldest or filed, filed)
            # The type filter matches prefixes, so 497 also returns 497K and 497J.
            if values.get("filing-type") == form and filed >= since:
                found[accession] = filed
        if len(entries) < 100 or oldest < since:
            return found
    raise ValueError("SEC series feed is longer than expected")


def is_full_summary(text: str) -> bool:
    """A 497K can be a whole summary prospectus or only a short supplement to one."""
    lower = text.lower()
    # Fidelity, for one, writes "Annual operating expenses" without the word fund.
    return "objective" in lower and re.search(r"annual\s+(?:fund\s+|class\s+)?operating\s+expenses", lower) is not None


def find_upcoming(text: str, today: str) -> list[dict]:
    """Passages that state a date after today together with forward-looking wording."""
    result = []
    for passage in _sentences(text):
        dates = set()
        for month, day, year in _DATE.findall(passage.quote):
            try:
                dates.add(date(int(year), _MONTHS[month[:3].lower()], int(day)).isoformat())
            except ValueError:
                continue
        ahead = sorted(d for d in dates if d > today)
        if ahead and _AHEAD.search(passage.quote):
            result.append({"dates": ahead, "quote": passage.quote, "offset": passage.offset})
    return result


def pull_fund(client, fund: dict, records: dict, since: str, today: str) -> dict:
    cik, series = int(fund["cik"]), fund["series_id"]
    lookback = (date.fromisoformat(since) - timedelta(days=430)).isoformat()
    result = {"ticker": fund["ticker"], "name": fund["name"], "series_id": series, "status": "completed",
              "errors": [], "documents": [], "changes": [], "upcoming": [], "comparison": None,
              "supplements_not_read": 0}
    documents: list[dict] = []

    def load(accession):
        record = records.get(accession)
        if record is None:
            raise ValueError(f"{accession} is missing from the SEC filing inventory")
        raw, html = client.fetch_document(cik, record)
        text = canonical_text(html)
        if len(text) < 60:
            raise ValueError(f"{accession} has no readable text")
        doc = {"accession": accession, "form": record.form, "filed": record.filed,
               "source_url": archive_url(cik, record), "content_hash": sha256(raw).hexdigest(),
               "normalized_text": text}
        documents.append(doc)
        return doc

    def attempt(step, *args):
        try:
            return step(*args)
        except Exception as exc:
            result["status"] = "partial"
            result["errors"].append(f"{type(exc).__name__}: {exc}"[:300])
            return None

    summaries = attempt(series_accessions, client, series, "497K", lookback) or {}
    supplements = attempt(series_accessions, client, series, "497", since) or {}
    current, earlier = None, []
    for accession, filed in sorted(summaries.items(), key=lambda x: (x[1], x[0]), reverse=True):
        # Newest first, until there is a current document and an older one of the same kind.
        if current and earlier and filed < earlier[0]["filed"]:
            break
        doc = attempt(load, accession)
        if not doc:
            continue
        if not is_full_summary(doc["normalized_text"]):
            doc["kind"] = "supplement"
        elif current is None:
            if fund["class_id"] in doc["normalized_text"] or fund["ticker"] in doc["normalized_text"]:
                current = doc
                doc["kind"] = "summary"
            else:
                doc["kind"] = "summary for another share class"
        elif filed <= (date.fromisoformat(current["filed"]) - timedelta(days=180)).isoformat():
            doc["kind"] = "earlier summary"
            earlier.append(doc)
        else:
            doc["kind"] = "summary, same year"
    newest = sorted(supplements.items(), key=lambda x: (x[1], x[0]), reverse=True)
    result["supplements_not_read"] = max(0, len(newest) - MAX_SUPPLEMENTS)
    for accession, _ in newest[:MAX_SUPPLEMENTS]:
        doc = attempt(load, accession)
        if doc:
            doc["kind"] = "supplement"
    if current and earlier:
        same_class = [d for d in earlier if fund["ticker"] in d["normalized_text"]] or earlier
        baseline = max(same_class, key=lambda d: _match_score(d["normalized_text"], current["normalized_text"]))
        watch = {"watch_id": series, "kind": "fund", "cik": cik, "name": fund["name"],
                 "series_id": series, "class_id": fund["class_id"]}
        events = attempt(detect_events, watch, current, baseline)
        if events is not None:
            result["comparison"] = {"current": current["accession"], "current_filed": current["filed"],
                                    "earlier": baseline["accession"], "earlier_filed": baseline["filed"]}
            result["changes"] = events
    elif result["status"] == "completed":
        result["status"] = "no_comparison"
    for doc in documents:
        if doc["filed"] >= since and doc["kind"] in ("supplement", "summary"):
            result["upcoming"] += [{**u, "form": doc["form"], "filed": doc["filed"], "accession": doc["accession"],
                                    "source_url": doc["source_url"]} for u in find_upcoming(doc["normalized_text"], today)]
    # Fund families repeat one notice across several filings. Keep the newest copy.
    unique: dict[str, dict] = {}
    for item in sorted(result["upcoming"], key=lambda u: u["filed"], reverse=True):
        kept = unique.setdefault(comparison_key(item["quote"]), {**item, "filings": set()})
        kept["filings"].add(item["accession"])
    result["upcoming"] = sorted(({**u, "filings": len(u["filings"])} for u in unique.values()),
                                key=lambda u: (u["dates"][0], u["quote"]))
    result["documents"] = documents
    return result


def pull(client, funds: list[dict], *, since: str, today: str) -> dict:
    inventory: dict[int, dict] = {}
    results = []
    for fund in funds:
        cik = int(fund["cik"])
        try:
            if cik not in inventory:
                inventory[cik] = {r.accession: r for r in client.discover_filings(cik) if r.form in FORMS}
            results.append(pull_fund(client, fund, inventory[cik], since, today))
        except Exception as exc:
            results.append({"ticker": fund["ticker"], "name": fund["name"], "status": "failed",
                            "errors": [f"{type(exc).__name__}: {exc}"[:300]], "documents": [],
                            "changes": [], "upcoming": [], "comparison": None, "supplements_not_read": 0})
    return {"since": since, "today": today, "funds": results}


def report_markdown(data: dict) -> str:
    lines = [f"# Fund filings since {data['since']}", "",
             "Source: SEC EDGAR. Changes are keyword candidates, not confirmed findings. "
             "The upcoming list includes any passage that names a date after "
             f"{data['today']}, including fee waiver end dates.", "",
             "| Fund | Status | Filings read | Compared | Changes | Upcoming |", "|---|---|---|---|---|---|"]
    for f in data["funds"]:
        c = f["comparison"]
        lines.append(f"| {f['ticker']} | {f['status']} | {len(f['documents'])} | "
                     f"{c['earlier_filed'] + ' to ' + c['current_filed'] if c else 'none'} | "
                     f"{len(f['changes'])} | {len(f['upcoming'])} |")
    for f in data["funds"]:
        lines += ["", f"## {f['ticker']}: {f['name']}", ""]
        lines += [f"- Problem: {e}" for e in f["errors"]]
        if f["documents"] and not f["comparison"]:
            lines.append("- No year-over-year comparison. Filings read: " + "; ".join(
                f"{d['form']} {d['filed']} ({d.get('kind', 'unclassified')}, {len(d['normalized_text']):,} characters)" for d in f["documents"]))
        if f["supplements_not_read"]:
            lines.append(f"- {f['supplements_not_read']} older supplement(s) were not read")
        for u in f["upcoming"]:
            lines.append(f"- UPCOMING {', '.join(u['dates'])} ({u['form']}, filed {u['filed']}, in {u['filings']} filing(s)): {u['quote'][:300]} [{u['accession']}]({u['source_url']})")
        for e in f["changes"]:
            old, new = ((e[k] or {}).get("quote", "")[:300] for k in ("old_evidence", "new_evidence"))
            lines.append(f"- {e['change_type'].upper()} {e['category']}: {old or '(none)'} => {new or '(none)'}")
        if len(lines) and lines[-1] == "":
            lines.append("- Nothing found")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    today = date.today()
    p = argparse.ArgumentParser(description="Pull recent filings for the fund coverage list")
    p.add_argument("--since", default=(today - timedelta(days=365)).isoformat())
    p.add_argument("--coverage", default=str(COVERAGE))
    p.add_argument("--limit", type=int, help="Only the first N funds")
    p.add_argument("--out", default="artifacts/funds")
    args = p.parse_args(argv)
    try:
        date.fromisoformat(args.since)
        data = pull(SecClient(), load_coverage(args.coverage)[:args.limit], since=args.since, today=today.isoformat())
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "funds.json").write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    (out / "FUNDS.md").write_text(report_markdown(data), encoding="utf-8")
    print(report_markdown(data))
    return 0 if all(f["status"] in ("completed", "no_comparison") for f in data["funds"]) else 2


if __name__ == "__main__":
    sys.exit(main())
