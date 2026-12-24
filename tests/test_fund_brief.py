"""Timing rules, merging across filings, and the brief itself."""
from datetime import date, timedelta

import pytest

from filing_intel import fund_brief as fb
from filing_intel.alerts import build, merge

TODAY = date(2026, 12, 23)


def day(offset):
    return (TODAY + timedelta(days=offset)).isoformat()


def change(filed=0, effective=None, accession="A1", **extra):
    return {"ticker": "TESTX", "fund": "Test Fund", "category": "portfolio_manager",
            "description": "Helen Marsh retires and Daniel Osei takes over", "old_value": "Helen Marsh",
            "new_value": "Daniel Osei", "significance": "material",
            "timing": "upcoming" if effective is None or effective > filed else "in_effect",
            "effective_date": None if effective is None else day(effective), "evidence_quote": "Helen Marsh will retire",
            "form": "497", "filed": day(filed), "accession": accession, "source_url": "https://www.sec.gov/x",
            "compared_with": None, **extra}


def section(item):
    return next(k for k, v in build([item], TODAY.isoformat()).items() if v)


@pytest.mark.parametrize("filed,effective,extra,expected", [
    (-300, 1, {}, "now"), (-300, 30, {}, "now"), (-300, 31, {}, "later"),   # stays flagged however old the filing is
    (-300, 0, {}, "now"), (-300, -7, {}, "now"), (-300, -8, {}, "archive"),  # expires a week after it takes effect
    (-30, 200, {}, "new"), (-31, 200, {}, "later"),
    (-5, -60, {}, "new"),                                                    # published late, still news
    (-200, None, {}, "later"),                                               # pending merger with no date never expires
    (-200, None, {"timing": "in_effect"}, "archive"), (-10, None, {"timing": "in_effect"}, "new"),
    (-10, None, {"significance": "worth_noting", "timing": "in_effect"}, "noted"),
    (-200, 90, {"significance": "worth_noting"}, "archive"), (-200, 10, {"significance": "worth_noting"}, "noted"),
])
def test_when_a_change_is_shown(filed, effective, extra, expected):
    assert section(change(filed, effective, **extra)) == expected


def test_waiver_that_already_ended_says_so():
    old = build([change(-10, -114, category="fees_expenses", old_value="2027-04-30", new_value="2026-08-31")], TODAY.isoformat())
    assert old["new"][0]["note"] == "Already in effect since 2026-08-31"


def test_same_change_in_two_filings_becomes_one_entry():
    alerts = merge([change(-100, 8), change(-40, 8, "A2", description="Daniel Osei replaces Helen Marsh, who retires")])
    assert len(alerts) == 1 and len(alerts[0]["filings"]) == 2
    assert alerts[0]["first_published"] == day(-100)


def test_a_moved_date_uses_the_newest_and_counts_as_new():
    alert = build([change(-100, 40), change(-5, 90, "A2")], TODAY.isoformat())["new"][0]
    assert (alert["effective_date"], alert["previous_date"], alert["first_published"]) == (day(90), day(40), day(-100))


def test_different_changes_are_never_merged():
    fee = {"category": "fees_expenses", "description": "Class expense rises", "timing": "in_effect"}
    a = change(-5, None, **fee, old_value="Class A 0.80%", new_value="Class A 0.85%")
    c = change(-5, None, **fee, old_value="Class C 1.60%", new_value="Class C 1.72%")
    assert len(merge([a, c])) == len(merge([a, {**c, "accession": "A2"}])) == 2
    assert len(merge([a, {**a, "ticker": "OTHER"}])) == 2


FUND = {"ticker": "TESTX", "name": "Test Fund", "class_id": "C1"}


def result(text="Effective December 31, 2026, Helen Marsh will retire.", **extra):
    return {"errors": [], "supplements_not_read": 0, "comparison": None, "documents": [
        {"accession": "A1", "form": "497", "filed": day(-60), "source_url": "https://www.sec.gov/<x>",
         "normalized_text": text, "kind": "supplement"}], **extra}


def answer(*changes, error=None):
    return lambda model, case, effort: {"changes": [dict(c) for c in changes], "error": error,
                                        "input_tokens": 1000, "output_tokens": 1000}


def run(caller, res=None, limit=1.0):
    return fb.run({"funds": [res or result()], "today": TODAY.isoformat(), "since": day(-365)}, [FUND],
                  "claude-haiku-5-5", max_cost=limit, caller=caller)


def test_brief_checks_quotes_and_dates_and_shows_gaps():
    good = change(effective=8)
    report = run(answer(good, {**good, "evidence_quote": "not in the filing"},
                        {**good, "effective_date": "2027-02-02", "category": "other"}))
    assert report["funds"]["TESTX"]["rejected"] == 1
    assert report["sections"]["now"][0]["note"] == "Takes effect in 8 days"
    assert report["sections"]["later"][0]["effective_date"] is None
    html = fb.page(report)
    assert "Needs attention now (1)" in html and "No year-over-year comparison" in html
    assert "&lt;x&gt;" in html and "<x>" not in html


def test_failures_and_cost_limit_are_visible():
    failed = run(answer(error="stopped early"))
    assert any("was not analyzed" in p for p in failed["funds"]["TESTX"]["problems"])
    assert any("Cost limit" in p for p in run(answer(), limit=0)["funds"]["TESTX"]["problems"])


def test_long_filings_are_cut_to_the_parts_that_name_the_fund():
    text = "x " * 40_000 + "Test Fund will close. " + "y " * 40_000
    part, partial = fb.focus(text, FUND)
    assert partial and "Test Fund will close." in part and len(part) < 4_000
    assert fb.focus("z " * 40_000, FUND) == (None, True)
    assert "never names this fund" in " ".join(run(answer(), result("z " * 40_000))["funds"]["TESTX"]["problems"])


def test_older_changes_stay_browsable():
    old = result()
    old["documents"][0]["filed"] = day(-200)
    html = fb.page(run(answer(change(effective=-150)), old))
    assert "Past year (1)" in html and "Nothing right now." in html


def test_one_notice_for_several_funds_is_shown_once():
    items = [change(-2, 8, ticker=t) for t in ("AAA", "BBB", "CCC")] + [change(-2, 8, ticker="DDD", evidence_quote="Other notice")]
    now = build(items, TODAY.isoformat())["now"]
    assert sorted(a["tickers"] for a in now) == [["AAA", "BBB", "CCC"], ["DDD"]]


def test_undated_prospectus_change_is_not_called_upcoming():
    assert section(change(-60, None, compared_with=day(-420))) == "archive"
    assert section(change(-60, None, compared_with=day(-420), category="fund_lifecycle")) == "later"


def test_repeat_filed_under_another_category_is_one_line_with_a_count():
    text = dict(description="Derivatives added to the 80% equity policy", old_value=None, new_value="Derivatives count toward the 80% policy",
                timing="in_effect")
    items = [change(-9, None, category="other", **text), change(-3, None, "A2", category="investment_strategy", **text)]
    new = build(items, TODAY.isoformat())["new"]
    assert len(new) == 1 and "Identified in 2 filings" in fb._card(new[0], "new")


def test_risk_wording_is_counted_but_not_listed():
    risk = change(effective=8, category="risk")
    report = run(answer(risk))
    assert not any(report["sections"].values())
    assert "1 change(s) to risk wording" in fb.page(report)


def test_quote_is_shown_in_place_and_removed_text_points_to_the_earlier_filing():
    text = "Intro words here. The  Fund\u2019s fee is 0.50 % of assets. More words follow."
    start, end = fb.locate(text, "the fund's fee is 0.50%")
    shown = fb.in_context(text, (start, end))
    assert shown == {"before": "Intro words here. ", "quote": "The  Fund\u2019s fee is 0.50 %", "after": " of assets. More words follow."}
    assert fb.locate(text, "not there") is None and fb.locate(text, "") is None
    docs = [{"accession": n, "form": "497K", "filed": day(f), "source_url": f"https://www.sec.gov/{n}", "normalized_text": t, "kind": k}
            for n, f, t, k in (("NEW", -5, "Ann Lee manages the Fund.", "summary"), ("OLD", -370, "Ann Lee and Tom Fox manage the Fund.", "earlier summary"))]
    res = result(documents=docs, comparison={"current": "NEW", "earlier": "OLD"})
    found = run(answer(change(effective=None, evidence_quote="Ann Lee and Tom Fox"), change(effective=None, evidence_quote="Ann Lee manages")), res)
    sources = [a["quote_source"] for a in found["sections"]["new"]]
    assert sorted((x["earlier"], x["url"][-3:]) for x in sources) == [(False, "NEW"), (True, "OLD")]
