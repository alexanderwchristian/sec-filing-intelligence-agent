"""One-command offline workspace: real pipeline, fictional filings, no keys."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path

from .intel_digest import prepare_digest
from .intel_monitor import scan_intelligence
from .intel_research import _fallback
from .intel_store import IntelStore
from .offline import FIRST_DEMO_CIK, OfflineSecClient, no_model_calls

ROOT = Path(__file__).resolve().parents[2]
DEMO_DATA = ROOT / "examples" / "demo_workspace.json"
DEMO_DB = ".filing-intel/demo.sqlite3"


def _load() -> dict:
    data = json.loads(DEMO_DATA.read_text(encoding="utf-8"))
    for i, entity in enumerate(data["entities"]):
        entity["cik"] = FIRST_DEMO_CIK + 10 + i
    return data


def demo_client() -> OfflineSecClient:
    return OfflineSecClient({e["cik"]: e["filings"] for e in _load()["entities"]})


def seed_demo(path: str | Path = DEMO_DB, *, reset: bool = False) -> dict:
    """Build the demo database, or reuse it. Refuses to touch a live database."""
    path = Path(path)
    if path.exists():
        with IntelStore(path) as store:
            demo, used = store.is_demo(), bool(store.watches() or store.runs())
        if used and not demo:
            raise ValueError(f"{path} holds live data; choose another file for the demo")
        if reset:
            for suffix in ("", "-wal", "-shm"):
                Path(str(path) + suffix).unlink(missing_ok=True)
    data = _load()
    today = date.today().isoformat()
    with IntelStore(path) as store:
        if not store.runs():
            with store.conn:
                store.conn.execute(
                    "INSERT OR IGNORE INTO intel_meta(key,value) VALUES('demo_data','fictional')")
            for e in data["entities"]:
                store.add_watch(e["kind"], e["cik"], e["name"], ticker=e.get("ticker"),
                                series_id=e.get("series_id"), class_id=e.get("class_id"),
                                identity_source="fictional demo data")
            with no_model_calls():
                scan_intelligence(store, demo_client(), since=data["since"], until=today)
            for event in store.events():
                if event["priority"] == "high":
                    # The checklist path, so seeding never spends API credits.
                    store.put_investigation(event["event_id"], _fallback(event))
            prepare_digest(store, today)
        events = store.events()
        return {"db": str(path), "status": store.runs()[-1]["status"],
                "entities": len(store.watches()), "findings": len(events),
                "stock_findings": sum(e["kind"] == "stock" for e in events),
                "fund_findings": sum(e["kind"] == "fund" for e in events),
                "note": "Fictional data. The scan, detection, storage and briefing code is the live code."}
