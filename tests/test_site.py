"""The public pages must match the saved results they are built from."""
import json
import re

from filing_intel.site import ROOT, SNAPSHOT, VALUE, build, evals_page, marked, quote_link, yearly_value

FUND = ROOT / "evals" / "fund"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_published_pages_are_up_to_date(tmp_path):
    build(tmp_path)
    for name in ("index.html", "evals.html"):
        assert (tmp_path / name).read_text(encoding="utf-8") == (ROOT / "docs" / name).read_text(encoding="utf-8")


def test_every_finding_in_the_demo_links_to_an_sec_filing():
    snapshot = load(SNAPSHOT)
    alerts = [a for items in snapshot["sections"].values() for a in items]
    assert len(snapshot["funds"]) == 20 and alerts
    for alert in alerts:
        assert alert["evidence_quote"].strip()
        assert all(f["source_url"].startswith("https://www.sec.gov/Archives/") for f in alert["filings"])


def test_readme_numbers_match_the_results():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "@@" not in readme
    for m in load(FUND / "results.json")["models"]:
        assert re.search(rf"\| {m['recall']:.0%} \| {m['precision']:.0%} \|", readme)


def test_readme_review_counts_match_the_verdicts():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    both = load(FUND / "real_agreed.json")["items"]
    single = [i for i in load(FUND / "real_disagreements.json")["items"] if not i["risk_text"]]
    for items in (both, single):
        assert f"{sum(i['verdict'] == 'material' for i in items)} of {len(items)}" in readme


def test_analyst_agreement_appears_once_labeled():
    results, single, both = (load(FUND / f) for f in ("results.json", "real_disagreements.json", "real_agreed.json"))
    items = both["items"]
    waiting = evals_page(results, single["items"], [{**i, "verdict": None} for i in items])
    assert "still reviewing" in waiting
    done = evals_page(results, single["items"], [{**i, "verdict": "material"} for i in items])
    assert f"material {len(items)} of {len(items)} times" in done


def test_value_estimate_arithmetic():
    saved, worth = yearly_value(**VALUE)
    assert saved == 156 and round(worth) == 11250
    assert yearly_value(1, 2, 150_000) == (0, 0)


def test_dashboard_holds_every_listed_change_and_cannot_break_out_of_its_script():
    page = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    raw = page.split('<script id="data" type="application/json">')[1].split("</script>")[0]
    items, sections = json.loads(raw)["items"], load(SNAPSHOT)["sections"]
    assert {k: len(v) for k, v in items.items()} == {
        k: sum(k != "archive" or a["significance"] == "material" for a in sections[k]) for k in items}


def test_link_jumps_to_the_quote():
    assert quote_link("https://x/a.htm", "Fee is 0.50%") == "https://x/a.htm#:~:text=Fee%20is%200.50%25"
    assert quote_link("u", "Ann Lee Senior Manager October 2020") == (
        "u#:~:text=Ann%20Lee%20Senior%20Manager,Senior%20Manager%20October%202020&text=Ann%20Lee,October%202020&text=Ann%20Lee")
    long = quote_link("https://x/a.htm", "On or about June 1, the co-manager will leave the Fund, as announced.")
    assert long.endswith("#:~:text=On%20or%20about%20June,the%20Fund%2C%20as%20announced.")


def test_before_and_after_mark_only_what_changed():
    assert marked("at least 65% of assets", "at least 80% of assets") == (
        [["at least ", False], ["65%", True], [" of assets", False]], [["at least ", False], ["80%", True], [" of assets", False]])
    assert marked(None, "new") == ([["", False]], [["new", False]])
    assert marked("Ann Lee", "a totally different sentence here") == ([["Ann Lee", False]], [["a totally different sentence here", False]])
