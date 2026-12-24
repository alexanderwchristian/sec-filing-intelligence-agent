"""Dates, figures and passage boundaries."""
import pytest

from filing_intel.categories import (canonical_text, comparison_key, effective_date,
                                     relevant_slices, value_changes)


@pytest.mark.parametrize("text,expected", [
    ("Effective May 1, 2026, the fee rises.", ("2026-05-01", "explicit_source_text")),
    ("effective as of Sept. 3, 2026", ("2026-09-03", "explicit_source_text")),
    ("effective on or about June 30, 2026", ("2026-06-30", "approximate_source_text")),
    ("Effective 2026-01-02 the name changes.", ("2026-01-02", "explicit_iso_source_text")),
    ("As of 2025-12-31, assets were $4 million.", (None, "not_determined")),
    ("for the fiscal year beginning January 1, 2026", (None, "not_determined")),
    ("effective February 31, 2026", (None, "not_determined")),
    ("effective May 1, 2026 for Class A and effective June 1, 2026 for Class C",
     (None, "ambiguous_multiple_dates")),
])
def test_effective_date(text, expected):
    assert effective_date(text) == expected


def test_value_changes_only_when_figures_line_up():
    assert value_changes("fee of 0.50%", "fee of 0.65 %") == [
        {"unit": "percent", "old": "0.50%", "new": "0.65%", "change": "+0.15 pts"}]
    assert value_changes("$900 million", "$1.8 billion")[0]["change"] == "+100.0%"
    assert value_changes("$5 and 3%", "3% and $5") == []
    assert value_changes("fee of 0.50%", None) == []
    assert value_changes("$0", "$5")[0]["change"] == "n/a"


def test_comparison_key_ignores_styling_but_not_figures():
    assert comparison_key("The Fund\u2019s fee is 0.50 %") == comparison_key("The fund's fee is 0.50%")
    assert comparison_key("fee of 1.05%") != comparison_key("fee of 10.5%")


def test_blocks_stay_apart_and_table_rows_stay_whole():
    text = canonical_text("<html><body><h2>Fees</h2><table><tr><td><div>Management Fees</div></td>"
                          "<td><p>0.48%</p></td></tr></table><p>Ann Lee is the portfolio manager.</p></body></html>")
    assert text.split("\n") == ["Fees", "Management Fees 0.48%", "Ann Lee is the portfolio manager."]


def test_slices_quote_the_document_exactly():
    text = canonical_text("<html><body><p>Fee: 1%</p><p>The management fee is 0.50% of assets each year.</p></body></html>")
    found = relevant_slices(text, "fees_expenses", "fund")
    assert found and all(text[s.offset:s.offset + len(s.quote)] == s.quote for s in found)
