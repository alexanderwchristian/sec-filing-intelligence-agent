"""EDGAR fund pull, against recorded-shape feeds and invented filing text."""
from types import SimpleNamespace

import pytest

from filing_intel import fund_pull as fp
from filing_intel.sec import FilingRecord

FUND = {"ticker": "TESTX", "name": "Alder Point Core Fund", "cik": "0000000009",
        "series_id": "S000000009", "class_id": "C000000009"}
SUMMARY = ("<html><body><p>Alder Point Core Fund TESTX summary prospectus.</p><h2>Investment Objective</h2>"
           "<p>The Fund seeks long-term growth of capital for its shareholders.</p><h2>Annual Fund Operating Expenses</h2>"
           "<table><tr><td>Management Fees</td><td>{}</td></tr><tr><td>Other Expenses</td><td>0.05%</td></tr></table></body></html>")
DOCS = {
    "0000000009-26-000003": ("497", "2026-06-01", "<html><body><p>The Board approved the liquidation of the Fund, expected on or about March 15, 2027.</p><p>The Fund paid a dividend on May 1, 2026 to its holders.</p></body></html>"),
    "0000000009-26-000002": ("497K", "2026-04-28", SUMMARY.format("0.55%")),
    "0000000009-25-000001": ("497K", "2025-04-28", SUMMARY.format("0.45%")),
}


class Client:
    def __init__(self, broken=()):
        self.broken = broken

    def discover_filings(self, cik):
        return [FilingRecord(a, filed, "doc.htm", form) for a, (form, filed, _) in DOCS.items()]

    def _get(self, url):
        entries = "".join(
            f"<entry><content type='text/xml'><accession-number>{a}</accession-number>"
            f"<filing-date>{filed}</filing-date><filing-type>{form}</filing-type></content></entry>"
            for a, (form, filed, _) in DOCS.items())
        return SimpleNamespace(content=f"<feed xmlns='http://www.w3.org/2005/Atom'>{entries}</feed>".encode())

    def fetch_document(self, cik, record):
        if record.accession in self.broken:
            raise RuntimeError("SEC outage")
        html = DOCS[record.accession][2]
        return html.encode(), html


def run(client):
    return fp.pull(client, [FUND], since="2025-12-23", today="2026-12-23")["funds"][0]


def test_compares_with_last_year_and_finds_what_is_coming():
    fund = run(Client())
    assert fund["status"] == "completed"
    assert fund["comparison"]["earlier"] == "0000000009-25-000001"
    fee = [e for e in fund["changes"] if e["category"] == "fees_expenses"]
    assert fee[0]["value_changes"][0]["change"] == "+0.1 pts"
    assert [u["dates"] for u in fund["upcoming"]] == [["2027-03-15"]]
    text = fp.report_markdown({"since": "2025-12-23", "today": "2026-12-23", "funds": [fund]})
    assert "UPCOMING 2027-03-15" in text


def test_failures_are_reported_never_shown_as_no_change():
    fund = run(Client(broken=("0000000009-25-000001",)))
    assert fund["status"] == "partial" and "SEC outage" in fund["errors"][0]
    assert fund["comparison"] is None
    class NoFeed(Client):
        def _get(self, url):
            return SimpleNamespace(content=b"<html></html>")
    assert run(NoFeed())["status"] == "partial"


def test_repeated_notices_are_listed_once_with_the_full_name(monkeypatch):
    notice = "<html><body><p>Mr. Lee will retire from the Fund effective on or about March 15, 2027.</p><p>" + "Text for length. " * 5 + "</p></body></html>"
    monkeypatch.setitem(DOCS, "0000000009-26-000003", ("497", "2026-06-01", notice))
    monkeypatch.setitem(DOCS, "0000000009-26-000004", ("497", "2026-06-02", notice))
    fund = run(Client())
    assert [(u["filings"], u["filed"]) for u in fund["upcoming"]] == [(2, "2026-06-02")]
    assert fund["upcoming"][0]["quote"].startswith("Mr. Lee will retire")


def test_recognizes_a_summary_without_the_word_fund():
    assert fp.is_full_summary("Investment Objective: growth. Annual operating expenses (expenses you pay each year)")
    assert not fp.is_full_summary("Supplement: the investment objective is unchanged.")


def test_coverage_list_is_valid():
    funds = fp.load_coverage()
    assert len(funds) == 20 and len({f["provider"] for f in funds}) >= 10


def test_unknown_ticker_is_rejected(tmp_path):
    path = tmp_path / "c.json"
    path.write_text('{"tickers": ["NOPE"]}')
    with pytest.raises(ValueError, match="NOPE"):
        fp.load_coverage(path)
