"""Daily fund brief: real filings in, a short prioritized list out.

Uses the same prompt and schema that model_eval scores, so the evals measure
what this produces. Quotes and dates are checked against the filing in code.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from html import escape
import json
import os
from pathlib import Path
import sys

from .alerts import GRACE_DAYS, NEW_DAYS, OUT_OF_SCOPE, SOON_DAYS, build
from .categories import comparison_key
from .fund_pull import COVERAGE, load_coverage, pull
from .model_eval import PRICES, ModelError, call_model, cost, key_name
from .sec import SecClient

MAX_CHARS = 60_000   # Longer supplements usually cover a whole fund family.
WINDOW = 1_500


def focus(text: str, fund: dict) -> tuple[str | None, bool]:
    """Whole text when short. Otherwise only the parts that name this fund."""
    if len(text) <= MAX_CHARS:
        return text, False
    lower, spans = text.lower(), []
    for name in {fund["ticker"].lower(), fund["name"].lower()}:
        at = lower.find(name)
        while at >= 0:
            spans.append((max(0, at - WINDOW), min(len(text), at + WINDOW)))
            at = lower.find(name, at + 1)
    parts, end = [], -1
    for a, b in sorted(spans):
        if a <= end:
            a = end
        if b > a:
            parts.append(text[a:b])
            end = b
    joined = "\n".join(parts)
    return (joined[:MAX_CHARS] or None), True


def locate(text: str, quote: str) -> tuple[int, int] | None:
    """Where a quote sits in the filing, ignoring spacing, case and quote styling."""
    positions, letters = [], []
    for i, char in enumerate(text):
        for c in comparison_key(char):
            letters.append(c)
            positions.append(i)
    key = comparison_key(quote)
    at = "".join(letters).find(key)
    return (positions[at], positions[at + len(key) - 1] + 1) if key and at >= 0 else None


def in_context(text: str, span: tuple[int, int], around: int = 260) -> dict:
    """The quote as the filing prints it, with the words on either side."""
    start, end = span
    left, right = max(0, start - around), min(len(text), end + around)
    before, after = text[left:start], text[end:right]
    if left:
        before = "… " + before.partition(" ")[2]
    if right < len(text):
        after = after.rpartition(" ")[0] + " …"
    return {"before": before, "quote": text[start:end], "after": after}


def date_in_text(iso: str, text: str) -> bool:
    try:
        d = date.fromisoformat(iso)
    except ValueError:
        return False
    return comparison_key(f"{d:%B} {d.day}, {d.year}") in comparison_key(text) or iso in text


def tasks(result: dict) -> list[tuple[dict, dict | None]]:
    """(document, earlier document or None) pairs to analyze for one fund."""
    documents = {d["accession"]: d for d in result["documents"]}
    pairs = []
    if result["comparison"]:
        pairs.append((documents[result["comparison"]["current"]], documents[result["comparison"]["earlier"]]))
    return pairs + [(d, None) for d in result["documents"] if d.get("kind") == "supplement"]


def analyze(result: dict, fund: dict, model: str, budget: dict, caller=call_model) -> dict:
    out = {"changes": [], "problems": list(result["errors"]), "rejected": 0, "partly_read": 0, "out_of_scope": 0, "filings_read": 0}
    if result["supplements_not_read"]:
        out["problems"].append(f"{result['supplements_not_read']} older supplement(s) not read")
    if not result["comparison"]:
        out["problems"].append("No year-over-year comparison was possible")
    for doc, earlier in tasks(result):
        text, partial = (doc["normalized_text"], False) if earlier else focus(doc["normalized_text"], fund)
        out["partly_read"] += partial
        if text is None:
            out["problems"].append(f"{doc['form']} filed {doc['filed']} is long and never names this fund, so it was not analyzed")
            continue
        if budget["spent"] >= budget["limit"]:
            out["problems"].append(f"Cost limit reached before the {doc['form']} filed {doc['filed']}")
            continue
        case = {"fund": f"{fund['name']} (ticker {fund['ticker']}, class {fund['class_id']})", "form": doc["form"],
                "filed": doc["filed"], "before": earlier["normalized_text"] if earlier else None, "after": text}
        try:
            answer = caller(model, case, "medium")
        except ModelError as exc:
            answer = {"error": str(exc), "changes": [], "input_tokens": 0, "output_tokens": 0}
        budget["spent"] += cost(model, answer["input_tokens"], answer["output_tokens"])
        if answer["error"]:
            out["problems"].append(f"{doc['form']} filed {doc['filed']} was not analyzed: {answer['error']}")
        else:
            out["filings_read"] += 1 + bool(earlier)
        for change in answer["changes"]:
            # Removed text is quoted from the earlier filing, so remember which one holds it.
            origin, span = doc, locate(doc["normalized_text"], change["evidence_quote"])
            if span is None and earlier:
                origin, span = earlier, locate(earlier["normalized_text"], change["evidence_quote"])
            if span is None:
                out["rejected"] += 1
                continue
            out["out_of_scope"] += change["category"] in OUT_OF_SCOPE
            when = change["effective_date"]
            if when and not date_in_text(when, doc["normalized_text"]):
                change = {**change, "effective_date": None}
            out["changes"].append({**change, "ticker": fund["ticker"], "fund": fund["name"], "form": doc["form"],
                                   "filed": doc["filed"], "accession": doc["accession"],
                                   "source_url": doc["source_url"], "compared_with": earlier["filed"] if earlier else None,
                                   "quote_source": {"form": origin["form"], "filed": origin["filed"], "url": origin["source_url"],
                                                    "earlier": origin is not doc},
                                   "context": in_context(origin["normalized_text"], span)})
    return out


def run(data: dict, funds: list[dict], model: str, *, max_cost: float, caller=call_model) -> dict:
    budget = {"spent": 0.0, "limit": max_cost}
    # A few funds at once. The cost limit can be passed by at most the calls in flight.
    with ThreadPoolExecutor(max_workers=4) as pool:
        done = list(pool.map(lambda pair: analyze(pair[1], pair[0], model, budget, caller),
                             zip(funds, data["funds"], strict=True)))
    results = {f["ticker"]: d for f, d in zip(funds, done)}
    changes = [c for r in results.values() for c in r["changes"]]
    return {"model": model, "today": data["today"], "since": data["since"], "cost_usd": round(budget["spent"], 4),
            "sections": build(changes, data["today"]), "funds": results}


CSS = """:root{--bg:#f5f6f5;--card:#fff;--ink:#17292e;--muted:#56686d;--line:#dde3e2;--accent:#066c5b;--hot:#a33a1d;--hotbg:#fdeee8}
@media(prefers-color-scheme:dark){:root{--bg:#10191c;--card:#182428;--ink:#e6edec;--muted:#a2b2b4;--line:#2c3c40;--accent:#74cfb5;--hot:#ffb199;--hotbg:#3d231b}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}main{max-width:780px;margin:auto;padding:32px 20px 60px}
h1{font-size:28px;line-height:1.2;margin:0 0 6px}h2{font-size:19px;margin:36px 0 2px}p{margin:4px 0}.muted{color:var(--muted);font-size:14px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px 18px;margin:12px 0}.top{display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap}
.when{font-size:14px;font-weight:600;color:var(--accent)}.now .when{color:var(--hot);background:var(--hotbg);border-radius:6px;padding:2px 9px}.what{margin:6px 0}.values{font-weight:600}
blockquote{margin:8px 0;padding-left:12px;border-left:2px solid var(--line);color:var(--muted);font-size:14.5px;overflow-wrap:anywhere}a{color:var(--accent)}summary{cursor:pointer;color:var(--accent);font-size:14.5px;font-weight:600}"""
TITLES = {"now": ("Needs attention now", f"Takes effect within {SOON_DAYS} days, or took effect in the last {GRACE_DAYS}"),
          "new": ("New", f"Published in the last {NEW_DAYS} days"),
          "later": ("Coming later", "Stays here until it takes effect")}


def _card(a: dict, section: str, names: dict | None = None) -> str:
    names = names or {}
    title = "; ".join(f"{names[t]} ({t})" if t in names else t for t in a["tickers"])
    values = ""
    if a["old_value"] and a["new_value"]:
        values = f'<p class="values">{escape(a["old_value"])} → {escape(a["new_value"])}</p>'
    moved = f' Date changed from {escape(a["previous_date"])}.' if a["previous_date"] else ""
    effective = a["effective_date"] or "not stated"
    seen = f" · Identified in {len(a['filings'])} filings" if len(a["filings"]) > 1 else ""
    links = ", ".join(f'<a href="{escape(f["source_url"])}">{escape(f["form"])} filed {escape(f["filed"])}</a>' for f in a["filings"])
    confirmed = f'Identified in {len(a["filings"])} filings: ' if len(a["filings"]) > 1 else "Source: "
    return (f'<article class="card {section}"><div class="top"><strong>{escape(title)} · {escape(a["category"].replace("_", " ").capitalize())}</strong>'
            f'<span class="when">{escape(a["note"])}</span></div><p class="what">{escape(a["description"])}</p>{values}'
            f'<p class="muted">Published {escape(a["first_published"])} · Effective {escape(effective)}{seen}.{moved}</p>'
            f'<details><summary>Evidence</summary><blockquote>{escape(a["evidence_quote"])}</blockquote><p class="muted">{confirmed}{links}</p></details></article>')


def sections_html(report: dict, names: dict | None = None) -> str:
    """The prioritized sections, shared by the daily page and the public demo."""
    names = names or {}
    s = report["sections"]
    body = ""
    for name, (title, hint) in TITLES.items():
        cards = "".join(_card(a, name, names) for a in s[name]) or '<p class="muted">Nothing right now.</p>'
        body += f'<h2>{title} ({len(s[name])})</h2><p class="muted">{hint}</p>{cards}'
    if s["noted"]:
        body += (f'<h2>Worth noting ({len(s["noted"])})</h2><details><summary>Show lower-priority changes</summary>'
                 + "".join(_card(a, "noted", names) for a in s["noted"]) + "</details>")
    past = [a for a in s["archive"] if a["significance"] == "material"]
    if past:
        body += f'<h2>Past year ({len(past)})</h2><p class="muted">Material changes that no longer need attention</p>'
        for ticker in report["funds"]:
            mine = [a for a in past if ticker in a["tickers"]]
            if mine:
                body += f"<details><summary>{escape(names.get(ticker, ticker))} ({len(mine)})</summary>{''.join(_card(a, 'archive', names) for a in mine)}</details>"
    problems = [(t, p) for t, f in report["funds"].items() for p in f["problems"]]
    rejected = sum(f["rejected"] for f in report["funds"].values())
    partial = sum(f["partly_read"] for f in report["funds"].values())
    gaps = "".join(f"<li>{escape(names.get(t, t))}: {escape(p)}</li>" for t, p in problems)
    scoped_out = sum(f["out_of_scope"] for f in report["funds"].values())
    if scoped_out:
        gaps += f"<li>{scoped_out} change(s) to risk wording were found and left out, because risk is out of scope</li>"
    if partial:
        gaps += f"<li>{partial} long filing(s) were read only where they name the fund</li>"
    if rejected:
        gaps += f"<li>{rejected} finding(s) dropped because the quote was not in the filing</li>"
    if gaps:
        body += f"<h2>What this may have missed</h2><details><summary>Show gaps in coverage</summary><ul>{gaps}</ul></details>"
    return body


def page(report: dict) -> str:
    body = sections_html(report)
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>Fund brief {report['today']}</title><style>{CSS}</style></head><body><main><h1>Fund brief</h1>"
            f'<p class="muted">{report["today"]} · {len(report["funds"])} funds</p>'
            f'<p class="muted">Found by {escape(report["model"])} in SEC filings. Quotes are checked against the filing, but the reading needs your review.</p>{body}</main></body></html>\n')


def main(argv=None) -> int:
    today = date.today()
    p = argparse.ArgumentParser(description="Prioritized brief of fund filing changes")
    p.add_argument("--models", default="claude-sonnet-5-6", help="Comma-separated. Each writes its own brief")
    p.add_argument("--limit", type=int)
    p.add_argument("--max-cost", type=float, default=3.0, help="US dollars across all models")
    p.add_argument("--out", default="artifacts/brief")
    p.add_argument("--print-changes", action="store_true", help="Print every change as one JSON line")
    args = p.parse_args(argv)
    models = [m.strip() for m in args.models.split(",") if m.strip()]
    try:
        if any(m not in PRICES for m in models) or not models:
            raise ValueError("Unknown model")
        missing = {key_name(m) for m in models if not os.getenv(key_name(m))}
        if missing:
            raise ValueError(f"Missing {', '.join(sorted(missing))}")
        funds = load_coverage(COVERAGE)[:args.limit]
        data = pull(SecClient(), funds, since=(today - timedelta(days=365)).isoformat(), today=today.isoformat())
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for model in models:
        report = run(data, funds, model, max_cost=args.max_cost / len(models))
        (out / f"{model}.json").write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
        (out / f"{model}.html").write_text(page(report), encoding="utf-8")
        print(f"SUMMARY {model} cost ${report['cost_usd']:.2f} " + json.dumps({k: len(v) for k, v in report["sections"].items()}))
        if args.print_changes:
            for ticker, fund in report["funds"].items():
                print("FUND " + json.dumps({"model": model, "ticker": ticker, **{k: v for k, v in fund.items() if k != "changes"}}))
                for change in fund["changes"]:
                    print("CHANGE " + json.dumps({"model": model, **change}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
