"""Offline demo, generated page, labeling tool and dashboard."""
import csv
import json
from pathlib import Path

import pytest

from filing_intel.cli import main
from filing_intel.demo import seed_demo
from filing_intel.intel_evaluation import verify_grounding
from filing_intel.intel_store import IntelStore
from filing_intel.labels import export_labels, score_labels, wilson
from filing_intel.showcase import build_showcase, word_diff

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def demo_db(tmp_path):
    path = tmp_path / "demo.sqlite3"
    seed_demo(path)
    return path


def test_demo_covers_both_tracks_and_is_marked_fictional(demo_db):
    with IntelStore(demo_db) as store:
        events = store.events()
        assert {e["kind"] for e in events} == {"fund", "stock"}
        assert store.runs()[0]["status"] == "completed"
        assert all(e["source_url"].startswith("synthetic://") for e in events)
        grounding = verify_grounding(store, events)
        assert grounding["checked"] == grounding["verified"] > 0
        assert "FICTIONAL DEMO DATA" in store.digests()[0]["markdown"]
        assert "sec.gov" not in store.digests()[0]["markdown"]
        quarter = next(e for e in events if e["form"] == "10-Q")
        assert quarter["baseline_accession"] == "DEMO-FTEN-10Q-Q1-2025"


def test_demo_reuse_reset_and_live_database_protection(demo_db, tmp_path):
    first = seed_demo(demo_db)
    assert seed_demo(demo_db, reset=True) == first
    live = tmp_path / "live.sqlite3"
    with IntelStore(live) as store:
        store.add_watch("stock", 320193, "Apple")
    with pytest.raises(ValueError, match="live data"):
        seed_demo(live, reset=True)
    assert live.exists()


def test_demo_never_calls_a_model(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "unused")
    monkeypatch.setenv("USE_SEMANTIC_DETECTORS", "1")
    monkeypatch.setattr("filing_intel.intel_monitor.review_candidates",
                        lambda events: pytest.fail("model review ran"))
    assert seed_demo(tmp_path / "d.sqlite3")["status"] == "completed"


def test_page_is_escaped_offline_and_refuses_live_data(demo_db, tmp_path):
    out = tmp_path / "page.html"
    assert main(["demo-workspace", "--db", str(demo_db), "--html", str(out)]) == 0
    page = out.read_text(encoding="utf-8")
    assert "Fictional data" in page and "http" not in page
    assert word_diff("<b>1</b> x", "<b>2</b> x")[1] == "<ins>&lt;b&gt;2&lt;/b&gt;</ins> x"
    with IntelStore(tmp_path / "live.sqlite3") as store:
        with pytest.raises(ValueError, match="fictional"):
            build_showcase(store, {})


def test_label_round_trip(demo_db, tmp_path):
    path = tmp_path / "labels.csv"
    with IntelStore(demo_db) as store:
        assert export_labels(store, path, sample=6)["exported"] == 6
        with pytest.raises(ValueError, match="never overwritten"):
            export_labels(store, path)
    assert score_labels(path)["unlabeled"] == 6
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    for row, verdict in zip(rows, ["real_change"] * 3 + ["noise", "unsure", ""]):
        row["verdict"] = verdict
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, rows[0])
        writer.writeheader()
        writer.writerows(rows)
    result = score_labels(path)
    assert result["overall"]["precision"] == 0.75 and result["status"] == "partly_labeled"
    assert wilson(3, 4) == [0.301, 0.954]


def test_dashboard_runs_in_demo_mode(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("INTEL_DEMO", "1")
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()
    assert not app.exception
    assert any("Fictional demo data" in w.value for w in app.warning)
    assert next(m.value for m in app.metric if m.label == "Detected candidates") == "13"
    next(b for b in app.button if b.label == "Run benchmark").click().run()
    assert not app.exception
    assert any(m.label == "Holdout recall" for m in app.metric)
    next(b for b in app.button if b.label == "Scan watchlist now").click().run()
    assert not app.exception and not app.error
