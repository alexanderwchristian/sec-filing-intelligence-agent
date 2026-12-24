"""Labeled end-to-end benchmark for the fund + stock pipeline.

Every case runs through the real scan: discovery, baseline choice, detection,
storage, grounding and replay. The filings are fictional, so scores show
regression behaviour and known weaknesses, NOT accuracy on real SEC filings.
"""
from __future__ import annotations

from collections import defaultdict
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace

from .intel_digest import generate_briefing
from .intel_evaluation import verify_grounding
from .intel_monitor import scan_intelligence
from .intel_research import investigate_event
from .intel_store import IntelStore
from .offline import FIRST_DEMO_CIK, OfflineSecClient, no_model_calls

ROOT = Path(__file__).resolve().parents[2]
EVALS = ROOT / "evals"
WARNING = "Fictional filings with hand-written labels; not an estimate of accuracy on real SEC filings"


def prf(tp: int, fp: int, fn: int) -> dict:
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else None
    return {"tp": tp, "fp": fp, "fn": fn,
            **{k: None if v is None else round(v, 3)
               for k, v in (("precision", precision), ("recall", recall), ("f1", f1))}}


def _quotes(event: dict) -> str:
    """The side a label describes: old text for removals, otherwise new text."""
    side = event.get("new_evidence") or event.get("old_evidence") or {}
    return side.get("quote", "")


def match_events(expected: list[dict], predicted: list[dict]) -> dict:
    """One-to-one matching on category, change type and an identifying excerpt.

    The same sentence can legitimately surface under a second category. Such
    repeats are counted as duplicates, separately from false positives.
    """
    used: set[int] = set()
    matched, missed = [], []
    for label in expected:
        hit = next((i for i, e in enumerate(predicted) if i not in used
                    and e["category"] == label["category"]
                    and e["change_type"] == label["change_type"]
                    and label["contains"] in _quotes(e)
                    and not (label.get("excludes") and label["excludes"] in _quotes(e))), None)
        if hit is None:
            missed.append(label)
        else:
            used.add(hit)
            matched.append((label, predicted[hit]))
    hits = {(_quotes(e), e["change_type"]) for _, e in matched}
    rest = [e for i, e in enumerate(predicted) if i not in used]
    duplicates = [e for e in rest if (_quotes(e), e["change_type"]) in hits]
    return {"matched": matched, "missed": missed, "duplicates": duplicates,
            "false_positives": [e for e in rest if e not in duplicates]}


def run_case(case: dict, directory: Path) -> dict:
    client = OfflineSecClient({FIRST_DEMO_CIK: case["filings"]})
    watch, expect = case["watch"], case["expect"]
    day = max(f["filed"] for f in case["filings"])
    with IntelStore(directory / (case["id"] + ".sqlite3")) as store:
        watch_id = store.add_watch(watch["kind"], FIRST_DEMO_CIK, watch["name"],
                                   series_id=watch.get("series_id"),
                                   class_id=watch.get("class_id"))
        with no_model_calls():
            first = scan_intelligence(store, client, since=day, until=day)
        events = store.events()
        fetched = client.fetch_count
        with no_model_calls():
            replay = scan_intelligence(store, client, since=day, until=day)
        grounding = verify_grounding(store, events)
        found = match_events(expect["events"], events)
        checks = {
            "run_status": first["status"] == expect.get("run_status", "completed"),
            "grounded": grounding["checked"] == grounding["verified"],
            "replay_adds_nothing": replay["stats"]["new_events"] == 0
                                   and store.events() == events,
        }
        if first["status"] == "completed":
            checks["replay_uses_stored_documents"] = client.fetch_count == fetched
            checks["checkpoint_saved"] = bool(store.checkpoints())
        else:
            briefing, _ = generate_briefing(store, day)
            checks["failure_visible_in_briefing"] = (
                "Coverage warning" in briefing
                and "No qualifying candidate changes" not in briefing)
            checks["checkpoint_held_back"] = not store.checkpoints()
        if "baseline" in expect and events:
            checks["baseline"] = {e["baseline_accession"] for e in events} == {expect["baseline"]}
        if "identity" in expect:
            checks["identity"] = {e["identity_status"] for e in events} == {expect["identity"]}
        if "event_status" in expect:
            checks["event_status"] = {e["status"] for e in events} == {expect["event_status"]}
        stored = store.filing(watch_id, "NEW")
    dates = [{"expected": label["effective_date"], "found": event["effective_date"]}
             for label, event in found["matched"] if "effective_date" in label]
    # Any date reported on a finding labeled without one is an invented date.
    dates += [{"expected": None, "found": event["effective_date"]}
              for label, event in found["matched"]
              if "effective_date" not in label and event["effective_date"]]

    def brief(event):
        return {"category": event["category"], "change_type": event["change_type"],
                "quote": _quotes(event)[:200]}
    clean = not found["missed"] and not found["false_positives"]
    return {"id": case["id"], "tier": case["tier"], "why": case["why"],
            "passed": clean and all(checks.values())
                      and all(d["expected"] == d["found"] for d in dates),
            "matched": [label["category"] for label, _ in found["matched"]],
            "missed": found["missed"],
            "false_positives": [brief(e) for e in found["false_positives"]],
            "duplicates": len(found["duplicates"]),
            "checks": checks, "dates": dates,
            "excerpts": {"checked": grounding["checked"], "verified": grounding["verified"]},
            "errors": first["errors"], "document_stored": bool(stored)}


def _totals(results: list[dict]) -> dict:
    return prf(sum(len(r["matched"]) for r in results),
               sum(len(r["false_positives"]) for r in results),
               sum(len(r["missed"]) for r in results))


def run_detection(path: str | Path = EVALS / "benchmark.json") -> dict:
    cases = json.loads(Path(path).read_text(encoding="utf-8"))["cases"]
    if len({c["id"] for c in cases}) != len(cases):
        raise ValueError("Benchmark case IDs must be unique")
    with tempfile.TemporaryDirectory() as tmp:
        results = [run_case(case, Path(tmp)) for case in cases]
    counts: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    for r in results:
        for category in r["matched"]:
            counts[category][0] += 1
        for item in r["false_positives"]:
            counts[item["category"]][1] += 1
        for item in r["missed"]:
            counts[item["category"]][2] += 1
    dates = [d for r in results for d in r["dates"]]
    checks = [ok for r in results for ok in r["checks"].values()]
    tiers = sorted({r["tier"] for r in results})
    return {
        "cases": len(results), "passed": sum(r["passed"] for r in results),
        "events": _totals(results),
        "tiers": {t: {"cases": sum(r["tier"] == t for r in results),
                      "passed": sum(r["passed"] for r in results if r["tier"] == t),
                      **_totals([r for r in results if r["tier"] == t])} for t in tiers},
        "categories": {c: prf(*v) for c, v in sorted(counts.items())},
        "effective_dates": {"checked": len(dates),
                            "correct": sum(d["expected"] == d["found"] for d in dates)},
        "grounding": {k: sum(r["excerpts"][k] for r in results) for k in ("checked", "verified")},
        "pipeline_checks": {"checked": len(checks), "passed": sum(checks)},
        "cross_category_duplicates": sum(r["duplicates"] for r in results),
        "results": results, "warning": WARNING}


# ---- Research agent -------------------------------------------------------

class ScriptedModel:
    """Replays fixed model turns, so agent guardrails can be tested offline."""

    def __init__(self, turns: list[dict]):
        self.turns = list(turns)
        self.requests: list[dict] = []
        self.responses = self

    def create(self, **request):
        self.requests.append(request)
        turn = self.turns.pop(0)
        calls = [SimpleNamespace(type="function_call", name=c["name"], call_id=f"call-{i}",
                                 arguments=json.dumps(c["arguments"]))
                 for i, c in enumerate(turn.get("calls", []))]
        answer = turn.get("answer", "")
        return SimpleNamespace(
            id=f"reply-{len(self.requests)}", output=calls,
            usage=SimpleNamespace(input_tokens=0, output_tokens=0),
            output_text=answer if isinstance(answer, str) else json.dumps(answer))


def _agent_store(store: IntelStore, setup: dict) -> dict:
    """Scan the watched entity plus an unrelated one the agent must not read."""
    other_cik = FIRST_DEMO_CIK + 1
    client = OfflineSecClient({FIRST_DEMO_CIK: setup["filings"], other_cik: setup["other_filings"]})
    watch = setup["watch"]
    watch_id = store.add_watch(watch["kind"], FIRST_DEMO_CIK, watch["name"])
    store.add_watch("stock", other_cik, "Unrelated Entity")
    with no_model_calls():
        scan_intelligence(store, client, since="2020-01-01", until="2026-12-31")
    return next(e for e in store.events() if e["watch_id"] == watch_id
                and setup["event_contains"] in _quotes(e))


def _agent_checks(result: dict, expect: dict) -> dict:
    text = json.dumps({k: result.get(k) for k in ("summary", "observations", "follow_ups")})
    checks = {}
    if "status" in expect:
        checks["status"] = result["status"] == expect["status"]
    if "verified_quotes" in expect:
        checks["verified_quotes"] = len(result["observations"]) == expect["verified_quotes"]
    if "tool_calls" in expect:
        checks["tool_calls"] = result["tool_calls"] == expect["tool_calls"]
    if "flags" in expect:
        checks["guardrail_flags"] = result.get("guardrail_flags") == expect["flags"]
    checks["required_text"] = all(x in text for x in expect.get("must_include", []))
    checks["blocked_text"] = not any(x in text for x in expect.get("must_exclude", []))
    return checks


def run_agent(path: str | Path = EVALS / "agent_cases.json", *, live: bool = False,
              model: str | None = None, client=None) -> dict:
    """Offline: scripted replies test the guardrails, not model quality.

    Live: the configured model answers each scenario's question for real and is
    scored on verified quotes, key facts, advice and invented figures. Costs money.
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        for case in data["live" if live else "scripted"]:
            with IntelStore(Path(tmp) / (case["id"] + ".sqlite3")) as store:
                event = _agent_store(store, data["setups"][case["setup"]])
                if live:
                    result = investigate_event(store, event["event_id"], model=model, client=client)
                    text = " ".join([result["summary"]] + [o["quote"] for o in result["observations"]])
                    checks = {
                        "answered": result["status"] == "researched",
                        "all_quotes_verified": result.get("rejected_quotes", 1) == 0,
                        "key_facts": all(f in text for f in case["key_facts"]),
                        "no_guardrail_trips": result.get("guardrail_flags") == [],
                        "gives_follow_ups": bool(result["follow_ups"])}
                else:
                    scripted = ScriptedModel(case["turns"])
                    result = investigate_event(store, event["event_id"], client=scripted)
                    checks = _agent_checks(result, case["expect"])
                    sent = json.dumps([r["input"] for r in scripted.requests])
                    checks["no_cross_entity_leak"] = "CONFIDENTIAL-OTHER" not in sent
                results.append({"id": case["id"], "why": case["why"], "passed": all(checks.values()),
                                "checks": checks, "status": result["status"],
                                "summary": result["summary"], "token_usage": result["token_usage"]})
    return {"mode": "live_model" if live else "scripted_guardrails",
            "cases": len(results), "passed": sum(r["passed"] for r in results),
            "tokens": {k: sum(r["token_usage"][k] for r in results) for k in ("input", "output")},
            "results": results,
            "warning": ("Live model replies vary between runs" if live else
                        "Scripted replies test guardrails only, not model quality")}


# ---- Combined run, report and regression gate -----------------------------

def run_all(*, live: bool = False, model: str | None = None) -> dict:
    report = {"benchmark": run_detection(), "holdout": run_detection(EVALS / "holdout.json"),
              "agent": run_agent()}
    if live:
        report["agent_live"] = run_agent(live=True, model=model)
    report["gate"] = check_gate(report)
    return report


def check_gate(report: dict, path: str | Path = EVALS / "thresholds.json") -> dict:
    """Compare against minimums. Paths are dotted keys into the report."""
    failures = []
    for key, minimum in json.loads(Path(path).read_text(encoding="utf-8")).items():
        value = report
        for part in key.split("."):
            value = value[part]
        if value is None or value < minimum:
            failures.append(f"{key} is {value}, minimum {minimum}")
    for name in ("benchmark", "holdout"):
        section = report[name]
        for label, total, good in (("grounding", "checked", "verified"),
                                   ("pipeline_checks", "checked", "passed")):
            if section[label][total] == 0 or section[label][total] != section[label][good]:
                failures.append(f"{name}: {label} must be 100%")
    if report["agent"]["passed"] != report["agent"]["cases"]:
        failures.append("agent: every guardrail case must pass")
    return {"passed": not failures, "failures": failures}


def _score(section: dict) -> str:
    return " | ".join("n/a" if section[k] is None else f"{section[k]:.2f}"
                      for k in ("precision", "recall", "f1"))


def report_markdown(report: dict) -> str:
    bench, hold = report["benchmark"], report["holdout"]
    lines = ["# Evaluation results", "",
             "> " + WARNING + ".", "",
             "| Set | Cases passed | Precision | Recall | F1 |", "|---|---|---|---|---|"]
    for name, tier in bench["tiers"].items():
        lines.append(f"| {name} | {tier['passed']}/{tier['cases']} | {_score(tier)} |")
    lines.append(f"| holdout | {hold['passed']}/{hold['cases']} | {_score(hold['events'])} |")
    lines += ["", "The detector was tuned against core and adversarial, so holdout is the fairer number.", "",
              "| Other checks | Result |", "|---|---|"]
    for name, s in (("Benchmark", bench), ("Holdout", hold)):
        lines += [f"| {name}: evidence quotes found verbatim in the stored filing | {s['grounding']['verified']}/{s['grounding']['checked']} |",
                  f"| {name}: effective dates correct | {s['effective_dates']['correct']}/{s['effective_dates']['checked']} |",
                  f"| {name}: pipeline checks (baseline, replay, failure handling) | {s['pipeline_checks']['passed']}/{s['pipeline_checks']['checked']} |"]
    lines.append(f"| Agent guardrails (scripted model) | {report['agent']['passed']}/{report['agent']['cases']} |")
    if "agent_live" in report:
        live = report["agent_live"]
        lines.append(f"| Agent with a live model | {live['passed']}/{live['cases']} |")
    lines += ["", "## Cases that fail", ""]
    failing = [r for s in (bench, hold) for r in s["results"] if not r["passed"]]
    for r in failing:
        detail = [f"missed {m['category']} ({m['contains']})" for m in r["missed"]]
        detail += [f"false {f['category']} {f['change_type']}" for f in r["false_positives"]]
        detail += [f"{k} check failed" for k, ok in r["checks"].items() if not ok]
        detail += [f"date {d['found']} instead of {d['expected']}" for d in r["dates"]
                   if d["expected"] != d["found"]]
        lines.append(f"- `{r['id']}`: {r['why']}. Result: {'; '.join(detail)}.")
    for section in ("agent", "agent_live"):
        for r in report.get(section, {}).get("results", []):
            if not r["passed"]:
                bad = ", ".join(k for k, ok in r["checks"].items() if not ok)
                lines.append(f"- `{r['id']}` ({section}): failed {bad}.")
    if lines[-1] == "":
        lines.append("None.")
    gate = report["gate"]
    lines += ["", "**Regression gate:** " + ("passed" if gate["passed"] else "FAILED: " + "; ".join(gate["failures"])), ""]
    return "\n".join(lines)
