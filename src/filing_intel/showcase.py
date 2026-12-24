"""Write a self-contained HTML page from actual pipeline output and eval results."""
from __future__ import annotations

from difflib import SequenceMatcher
from html import escape
from pathlib import Path
import re

from .benchmark import run_all
from .intel_evaluation import verify_grounding
from .intel_store import IntelStore

CSS = """
:root{--bg:#f3f5f5;--paper:#fff;--ink:#162b31;--muted:#54676c;--line:#dce3e3;--green:#066c5b;--navy:#102b32;--add:#cdebd8;--del:#f8d9d3;--warn:#fff4df;--warnink:#74500f}
@media(prefers-color-scheme:dark){:root{--bg:#0e1a1e;--paper:#15252a;--ink:#e6eeee;--muted:#a0b3b6;--line:#2a3f45;--green:#6fd0b4;--navy:#0a1417;--add:#1d4f3a;--del:#5e2c26;--warn:#3a2f17;--warnink:#f0cf94}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
header{background:var(--navy);color:#fff;padding:16px 20px;font-weight:700}main{max-width:1080px;margin:auto;padding:28px 20px 60px}
h1{font-size:clamp(26px,4vw,38px);line-height:1.15;letter-spacing:-1px;margin:0 0 10px}h2{font-size:22px;margin:44px 0 6px}h3{font-size:16px;margin:0}
.muted{color:var(--muted);font-size:13.5px}.notice{background:var(--warn);color:var(--warnink);border-radius:7px;padding:12px 16px;margin:18px 0;font-size:14px}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:18px 0}.stat{background:var(--paper);border:1px solid var(--line);border-radius:8px;padding:14px 16px}.stat b{display:block;font-size:26px;line-height:1.25}
.filters{display:flex;gap:8px;flex-wrap:wrap;margin:14px 0}button{font:inherit;font-size:13.5px;border:1px solid var(--line);background:var(--paper);color:var(--ink);border-radius:6px;padding:8px 13px;cursor:pointer}button[aria-pressed=true]{background:var(--green);color:var(--paper);border-color:var(--green)}button:focus-visible,summary:focus-visible{outline:3px solid #cc8d23;outline-offset:2px}
.card{background:var(--paper);border:1px solid var(--line);border-radius:9px;padding:18px 20px;margin:12px 0}.tags{display:flex;gap:8px;flex-wrap:wrap;font-size:12.5px;color:var(--muted);margin:4px 0 12px}
.figure{font-size:20px;font-weight:700;margin:6px 0 12px}.figure span{color:var(--muted);font-weight:500;font-size:14px}
.two{display:grid;grid-template-columns:repeat(auto-fit,minmax(270px,1fr));gap:12px}.quote{border:1px solid var(--line);border-radius:7px;padding:12px 14px;overflow-wrap:anywhere}.quote small{display:block;color:var(--muted);font-weight:650;margin-bottom:5px}
ins{background:var(--add);text-decoration:none;border-radius:3px}del{background:var(--del);border-radius:3px}details{margin-top:12px}summary{cursor:pointer;color:var(--green);font-weight:600;font-size:14px}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:14px;background:var(--paper)}th,td{text-align:left;padding:9px 12px;border-bottom:1px solid var(--line);vertical-align:top}td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
pre{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--paper);border:1px solid var(--line);border-radius:8px;padding:16px;font-size:13px}[hidden]{display:none!important}
"""
JS = """
const buttons=[...document.querySelectorAll('[data-filter]')],cards=[...document.querySelectorAll('[data-entity]')];
buttons.forEach(b=>b.addEventListener('click',()=>{buttons.forEach(x=>x.setAttribute('aria-pressed',x===b));
cards.forEach(c=>c.hidden=b.dataset.filter!=='all'&&c.dataset.entity!==b.dataset.filter)}));
"""
CHANGE = {"added": "Added", "revised": "Revised", "removed": "Removed", "first_observed": "New filing"}


def word_diff(old: str, new: str) -> tuple[str, str]:
    a, b = re.findall(r"\s+|\S+", old), re.findall(r"\s+|\S+", new)
    left, right = [], []
    for op, i, j, k, m in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        x, y = escape("".join(a[i:j])), escape("".join(b[k:m]))
        left.append(x if op == "equal" or not x else f"<del>{x}</del>")
        right.append(y if op == "equal" or not y else f"<ins>{y}</ins>")
    return "".join(left), "".join(right)


def _card(event: dict, investigation: dict | None) -> str:
    old, new = event.get("old_evidence"), event.get("new_evidence")
    if old and new:
        before, after = word_diff(old["quote"], new["quote"])
    else:
        before = escape(old["quote"]) if old else ""
        after = escape(new["quote"]) if new else ""
    boxes = "".join(
        f'<div class="quote"><small>{label} · {escape(side["accession"])}</small>{text}</div>'
        for label, side, text in (("Before", old, before), ("After", new, after)) if side)
    figures = "".join(f'<div class="figure">{escape(c["old"])} → {escape(c["new"])} '
                      f'<span>{escape(c["change"])}</span></div>' for c in event["value_changes"])
    steps = ""
    if investigation:
        steps = ("<details><summary>Review checklist</summary><ul>" +
                 "".join(f"<li>{escape(s)}</li>" for s in investigation["follow_ups"]) + "</ul></details>")
    tags = [CHANGE[event["change_type"]], event["form"], "filed " + event["filing_date"],
            "effective " + event["effective_date"] if event["effective_date"] else "effective date not stated",
            "needs identity review" if event["status"] == "needs_review" else ""]
    return (f'<article class="card" data-entity="{escape(event["name"])}">'
            f'<h3>{escape(event["name"])}: {escape(event["category"].replace("_", " "))}</h3>'
            f'<div class="tags">{"".join(f"<span>{escape(t)}</span>" for t in tags if t)}</div>'
            f'{figures}<div class="two">{boxes}</div>{steps}</article>')


def _score_rows(report: dict) -> str:
    rows = [(name.capitalize(), t["passed"], t["cases"], t)
            for name, t in report["benchmark"]["tiers"].items()]
    hold = report["holdout"]
    rows.append(("Holdout (not tuned on)", hold["passed"], hold["cases"], hold["events"]))
    return "".join(
        f'<tr><td>{escape(n)}</td><td class="n">{p}/{c}</td>' +
        "".join(f'<td class="n">{"n/a" if s[k] is None else format(s[k], ".2f")}</td>'
                for k in ("precision", "recall", "f1")) + "</tr>" for n, p, c, s in rows)


def build_showcase(store: IntelStore, report: dict) -> str:
    if not store.is_demo():
        raise ValueError("The demo page is only built from the fictional demo database")
    events = sorted(store.events(), key=lambda e: (e["name"], e["priority"] != "high",
                                                   e["category"], e["event_id"]))
    grounding = verify_grounding(store, events)
    run, names = store.runs()[0], sorted({e["name"] for e in events})
    hold = report["holdout"]["events"]
    failing = [r for part in ("benchmark", "holdout") for r in report[part]["results"] if not r["passed"]]
    filters = '<button data-filter="all" aria-pressed="true">All</button>' + "".join(
        f'<button data-filter="{escape(n)}" aria-pressed="false">{escape(n)}</button>' for n in names)
    cards = "".join(_card(e, store.investigation(e["event_id"])) for e in events)
    fails = "".join(f"<tr><td><code>{escape(r['id'])}</code></td><td>{escape(r['why'])}</td></tr>" for r in failing)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>SEC Filing Intelligence: pipeline demo</title><style>{CSS}</style></head><body>
<header>SEC Filing Intelligence</header><main>
<h1>What changed in each filing, with the evidence</h1>
<p class="muted">Compares each new filing with the right earlier one and quotes both sides.</p>
<div class="notice"><strong>Fictional data.</strong> These companies, funds and filings are invented. The findings were produced by the project's own scan, detection and evidence-checking code, not written by hand.</div>
<div class="stats"><div class="stat">Filings scanned<b>{run['stats']['eligible_filings']}</b><span class="muted">{len(store.watches())} companies and funds</span></div>
<div class="stat">Findings<b>{len(events)}</b><span class="muted">candidates for review</span></div>
<div class="stat">Quotes verified<b>{grounding['verified']}/{grounding['checked']}</b><span class="muted">exact match in the filing</span></div>
<div class="stat">Holdout recall<b>{hold['recall']:.0%}</b><span class="muted">precision {hold['precision']:.0%}, fictional cases</span></div></div>
<h2>Findings</h2><div class="filters" role="group" aria-label="Filter by company or fund">{filters}</div>{cards}
<h2>Evaluation</h2><p class="muted">Fictional filings with hand-written labels, so this is not accuracy on real SEC filings. The detector was tuned on the core and adversarial cases, not the holdout.</p>
<div class="scroll"><table><thead><tr><th>Case group</th><th class="n">Passed</th><th class="n">Precision</th><th class="n">Recall</th><th class="n">F1</th></tr></thead><tbody>{_score_rows(report)}
<tr><td>Agent guardrails (scripted model)</td><td class="n">{report['agent']['passed']}/{report['agent']['cases']}</td><td></td><td></td><td></td></tr></tbody></table></div>
<h2>Known gaps</h2><p class="muted">These cases fail today. The detector relies on keywords, so it misses changes described in other words and flags some routine edits.</p>
<div class="scroll"><table><thead><tr><th>Case</th><th>What it tests</th></tr></thead><tbody>{fails}</tbody></table></div>
<h2>Daily briefing</h2><details><summary>Show the generated briefing</summary><pre>{escape(store.digests(1)[0]['markdown'])}</pre></details>
</main><script>{JS}</script></body></html>
"""


def write_showcase(db: str | Path, out: str | Path) -> Path:
    out = Path(out)
    with IntelStore(db) as store:
        page = build_showcase(store, run_all())
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    return out
