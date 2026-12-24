"""Same inputs for every provider, strict scoring, and a spending limit."""
import json
from types import SimpleNamespace

import pytest

from filing_intel import model_eval as me

CASES = json.loads(me.CASES.read_text(encoding="utf-8"))["cases"]


def perfect(case):
    source = case["after"] + " " + (case["before"] or "")
    return [{"category": x["categories"][0], "description": " ".join(x["key"]), "old_value": x["old_value"],
             "new_value": x["new_value"], "significance": x["significance"], "timing": x["timing"],
             "effective_date": x["effective_date"], "evidence_quote": source[:40]} for x in case["labels"]]


def test_labels_are_consistent_and_a_perfect_answer_scores_perfectly():
    assert len({c["id"] for c in CASES}) == len(CASES)
    for case in CASES:
        source = me.comparison_key(case["after"] + " " + (case["before"] or ""))
        for label in case["labels"]:
            assert set(label["categories"]) <= set(me.CATEGORIES)
            assert all(me.comparison_key(k) in source for k in label["key"]), case["id"]
            if label["effective_date"]:
                assert (label["effective_date"] > case["filed"]) == (label["timing"] == "upcoming"), case["id"]
        s = me.score_case(case, perfect(case))
        assert s["caught"] == s["real"] and s["false_alarms"] == 0, case["id"]
        assert s["dates_ok"] == s["dates"] and s["upcoming_caught"] == s["upcoming"]
        assert s["quotes_ok"] == s["quotes"]


def test_scoring_punishes_silence_downgrades_noise_and_invented_quotes():
    case = next(c for c in CASES if c["id"] == "fee-up")
    good = perfect(case)[0]
    assert me.score_case(case, [])["missed"][0]["why"] == "not reported"
    assert me.score_case(case, [{**good, "significance": "worth_noting"}])["missed"][0]["why"] == "marked worth noting only"
    assert me.score_case(case, [{**good, "evidence_quote": "never written"}])["quotes_ok"] == 0
    twice = me.score_case(case, [good, good])
    assert (twice["caught"], twice["false_alarms"]) == (1, 0)
    total = {**good, "description": "Total expenses rose to 0.60%", "old_value": None, "new_value": None,
             "evidence_quote": "Total Annual Fund Operating Expenses 0.60%"}
    assert me.score_case(case, [good, total])["false_alarms"] == 0
    assert me.score_case(case, [total])["caught"] == 0
    noise = {**good, "category": "other", "description": "x", "old_value": None, "new_value": None,
             "evidence_quote": "Other Expenses 0.08%"}
    assert me.score_case(case, [good, noise])["false_alarms"] == 1
    assert me.score_case(case, [good, {**noise, "category": "risk"}])["false_alarms"] == 0
    routine = next(c for c in CASES if c["id"] == "waiver-extended")
    assert me.score_case(routine, [{**perfect(routine)[0], "significance": "material"}])["false_alarms"] == 1


def test_both_providers_get_the_same_prompt_schema_and_effort():
    _, h1, a = me.build_request("claude-sonnet-5-6", "case", "medium", "k")
    _, h2, o = me.build_request("gpt-6.2-sol", "case", "medium", "k")
    assert a["system"] == o["instructions"] and a["messages"][0]["content"] == o["input"]
    assert a["output_config"]["format"]["schema"] is o["text"]["format"]["schema"]
    assert a["output_config"]["effort"] == o["reasoning"]["effort"] == "medium"
    assert h1["x-api-key"] == "k" and h2["Authorization"] == "Bearer k"


def test_responses_are_parsed_and_early_stops_are_errors():
    claude = {"stop_reason": "end_turn", "content": [{"type": "thinking", "thinking": "x"}, {"type": "text", "text": "{}"}]}
    gpt = {"status": "completed", "output": [{"type": "reasoning"}, {"type": "message", "content": [{"type": "output_text", "text": "{}"}]}]}
    assert me.parse_response("claude-haiku-5-5", claude) == me.parse_response("gpt-6-luna", gpt) == "{}"
    for model, body in (("claude-haiku-5-5", {**claude, "stop_reason": "max_tokens"}),
                        ("gpt-6-luna", {**gpt, "status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}}),
                        ("gpt-6-luna", {**gpt, "output": [{"type": "message", "content": [{"type": "refusal"}]}]})):
        with pytest.raises(me.ModelError):
            me.parse_response(model, body)


def test_call_retries_outages_keeps_billing_and_raises_on_bad_requests(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "secret-key")
    def reply(code, body):
        return SimpleNamespace(status_code=code, json=lambda: body)
    def session(*replies):
        queue = list(replies)
        return SimpleNamespace(post=lambda *a, **k: queue.pop(0))
    ok = {"status": "completed", "usage": {"input_tokens": 5, "output_tokens": 7},
          "output": [{"type": "message", "content": [{"type": "output_text", "text": '{"changes": []}'}]}]}
    waits = []
    assert me.call_model("gpt-6-luna", CASES[0], "low", session=session(reply(429, {}), reply(200, ok)), sleep=waits.append)["error"] is None
    assert len(waits) == 1
    cut = me.call_model("gpt-6-luna", CASES[0], "low", session=session(reply(200, {**ok, "status": "incomplete"})))
    assert cut["error"] and cut["output_tokens"] == 7 and cut["changes"] == []
    with pytest.raises(me.ModelError) as error:
        me.call_model("gpt-6-luna", CASES[0], "low", session=session(reply(401, {"error": {"message": "bad key"}})))
    assert "secret-key" not in str(error.value)


def test_comparison_ranks_by_recall_and_stops_at_the_cost_limit():
    def caller(model, case, effort):
        return {"changes": perfect(case) if model.startswith("claude") else [], "seconds": 1.0,
                "input_tokens": 1000, "output_tokens": 1000, "error": None}
    models = ["gpt-6-luna", "claude-haiku-5-5"]
    report = me.run_models(models, repeats=2, caller=caller)
    scores = {m["model"]: m for m in report["models"]}
    assert scores["claude-haiku-5-5"]["recall"] == 1 and scores["gpt-6-luna"]["recall"] == 0
    assert scores["gpt-6-luna"]["cost_usd"] == round(24 * 2 * 0.0006, 4)
    assert 0 < scores[me.KEYWORD]["recall"] < 1
    text = me.report_markdown(report)
    assert text.index("| claude-haiku") < text.index("| keyword") < text.index("| gpt-6-luna")
    limited = me.run_models(models, repeats=2, caller=caller, max_cost=0.01)
    assert limited["stopped"] and "Stopped early" in me.report_markdown(limited)
    assert len(limited["runs"][models[0]]) == len(limited["runs"][models[1]]) < 48


def test_cli_checks_prices_and_keys(monkeypatch, capsys, tmp_path):
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert me.main([]) == 1
    assert "ANTHROPIC_API_KEY and OPENAI_API_KEY" in capsys.readouterr().err
    assert me.main(["--models", "gpt-unknown"]) == 1
    assert me.main(["--models", "none", "--out", str(tmp_path)]) == 0
