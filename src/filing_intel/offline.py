"""Offline stand-in for SecClient, fed by fictional filings.

It exercises the same discovery, baseline, detection and storage code as a live
scan. Source links use a synthetic:// scheme so they can never pass for SEC URLs.
"""
from __future__ import annotations

from contextlib import contextmanager
import os

from .sec import FilingRecord

FIRST_DEMO_CIK = 9_900_000_001  # Ten digits, far above any assigned SEC CIK.


def to_html(paragraphs: list[str]) -> str:
    body = "".join(p if p.startswith("<table") else f"<p>{p}</p>" for p in paragraphs)
    return f"<html><body>{body}</body></html>"


@contextmanager
def no_model_calls():
    """Keep fictional runs free even when a live setup has paid features enabled."""
    names = ("USE_SEMANTIC_DETECTORS", "ENABLE_OPENAI_TRACING")
    saved = {n: os.environ.get(n) for n in names}
    os.environ.update({n: "0" for n in names})
    try:
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


class OfflineSecClient:
    """Serves filings from {cik: [filing, ...]}, keyed the way SecClient is used."""

    def __init__(self, filings: dict[int, list[dict]]):
        self.records: dict[int, list[FilingRecord]] = {}
        self.documents: dict[tuple[int, str], dict] = {}
        self.fetch_count = 0
        for cik, items in filings.items():
            self.records[cik] = sorted(
                (FilingRecord(f["accession"], f["filed"], f["accession"] + ".htm",
                              f["form"], f.get("period_end")) for f in items),
                key=lambda r: (r.filed, r.accession))
            for f in items:
                self.documents[(cik, f["accession"])] = f

    def discover_filings(self, cik: int) -> list[FilingRecord]:
        if cik not in self.records:
            raise ValueError("Entity is not part of the offline data set")
        return list(self.records[cik])

    def fetch_document(self, cik: int, record: FilingRecord) -> tuple[bytes, str]:
        self.fetch_count += 1
        item = self.documents[(cik, record.accession)]
        if item.get("fetch_error"):
            raise RuntimeError("Simulated SEC outage")
        html = to_html(item["paragraphs"])
        return html.encode("utf-8"), html

    def source_url(self, cik: int, record: FilingRecord) -> str:
        return f"synthetic://{cik}/{record.accession}"
