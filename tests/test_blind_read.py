"""The blind list must contain every change, or recall measured from it is wrong."""
from filing_intel import blind_read as br

OLD = "Investment Objective\nThe Fund seeks growth.\nFee: 0.10%\nAnn Lee has managed the Fund since 2015.\nThe Fund holds large companies in many sectors."
NEW = "Investment Objective\nThe Fund seeks income.\nFee: 0.20%\nThe Fund holds large companies in many sectors.\nThe Fund may use futures contracts to manage cash."


def test_no_text_is_lost_when_splitting():
    joined = " ".join(p.quote for p in br.passages(OLD))
    assert "".join(joined.split()) == "".join(OLD.split())
    assert all(OLD[p.offset:p.offset + len(p.quote)] == p.quote for p in br.passages(OLD))


def test_every_change_is_listed_even_very_short_ones():
    text = str(br.changed(OLD, NEW))
    for expected in ("seeks income", "0.20%", "Ann Lee", "futures contracts"):
        assert expected in text
    assert br.changed(OLD, OLD) == []


def test_blind_funds_are_new_and_one_is_chosen_per_family():
    funds = br.candidates()
    used = {f["ticker"] for f in br.load_coverage()}
    assert len(funds) == 30 and not used & {f["ticker"] for f in funds}
    rows = [{"ticker": f["ticker"], "rows": [1]} for f in funds]
    chosen = br.choose(rows, {f["ticker"]: f["provider"] for f in funds}, 70)
    assert len(chosen) == len({f["provider"] for f in funds})
    assert br.choose([{"ticker": "X", "rows": [1] * 71}], {"X": "p"}, 70) == []
