"""The benchmark must pass its gate, and must fail when the product breaks."""
import json

import pytest

from filing_intel import benchmark, intel_research
from filing_intel.benchmark import EVALS, check_gate, match_events, report_markdown, run_agent, run_all
from filing_intel.cli import main


@pytest.fixture(scope="module")
def report():
    return run_all()


def test_gate_passes_and_failures_are_reported(report):
    assert report["gate"] == {"passed": True, "failures": []}
    text = report_markdown(report)
    for section in ("benchmark", "holdout"):
        for r in report[section]["results"]:
            assert r["passed"] or f"`{r['id']}`" in text


def test_gate_catches_regressions(report):
    worse = json.loads(json.dumps(report))
    worse["holdout"]["events"]["recall"] = 0.5
    worse["benchmark"]["grounding"]["verified"] -= 1
    worse["agent"]["passed"] -= 1
    assert len(check_gate(worse)["failures"]) == 3


def test_holdout_shares_no_case_or_entity_with_benchmark():
    tuned, held = (json.loads((EVALS / f).read_text(encoding="utf-8"))["cases"]
                   for f in ("benchmark.json", "holdout.json"))
    assert not {c["id"] for c in tuned} & {c["id"] for c in held}
    assert not {c["watch"]["name"] for c in tuned} & {c["watch"]["name"] for c in held}


def test_matching_separates_duplicates_from_false_positives():
    def event(category, quote):
        return {"category": category, "change_type": "added", "new_evidence": {"quote": quote}}
    label = {"category": "a", "change_type": "added", "contains": "x"}
    result = match_events([label], [event("a", "x one"), event("b", "x one"), event("a", "y")])
    assert (len(result["matched"]), len(result["duplicates"]), len(result["false_positives"])) == (1, 1, 1)
    assert match_events([label, label], [event("a", "x one")])["missed"] == [label]


@pytest.mark.parametrize("name,replacement,case", [
    ("gives_trading_advice", lambda text: False, "trading-advice"),
    ("unsupported_numbers", lambda *a: [], "invented-number"),
    ("_verify_observations", lambda store, event, items: items if isinstance(items, list) else [], "fabricated-quote"),
    ("MAX_TOOLS", 99, "too-many-tools"),
])
def test_agent_cases_fail_when_a_guard_is_removed(monkeypatch, name, replacement, case):
    monkeypatch.setattr(intel_research, name, replacement)
    failed = {r["id"] for r in run_agent()["results"] if not r["passed"]}
    assert case in failed


def test_live_agent_scoring_with_a_stand_in_model():
    def client(answer):
        return benchmark.ScriptedModel([{"answer": answer}] * 2)
    good = {"summary": "Terms changed.", "follow_ups": ["Check peers."], "observations": [
        {"accession": "NEW", "quote": "0.65%"}, {"accession": "NEW", "quote": "$365 million"}]}
    # Each scenario holds only one of the two quotes, so the other must count as rejected.
    checks = [r["checks"] for r in run_agent(live=True, client=client(good))["results"]]
    assert all(c["answered"] and c["key_facts"] and not c["all_quotes_verified"] for c in checks)
    bad = run_agent(live=True, client=client("not json"))
    assert bad["passed"] == 0


def test_cli_benchmark_writes_results_and_live_needs_key(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert main(["benchmark", "--out", str(tmp_path)]) == 0
    assert json.loads((tmp_path / "results.json").read_text())["gate"]["passed"]
    assert main(["benchmark", "--live-model"]) == 1
    assert "OPENAI_API_KEY" in capsys.readouterr().err


def test_committed_results_match_the_code(report):
    assert (EVALS / "RESULTS.md").read_text(encoding="utf-8") == report_markdown(report)
