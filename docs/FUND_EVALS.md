# Fund model evals

**User:** a fund analyst. **Costliest error:** missing a real change. Recall on substantive
changes is the main number, and precision is the tie-breaker.

## What counts

Set by the fund analyst on 2026-12-23.

| Verdict | Meaning | Examples |
|---|---|---|
| Material | Must be flagged | Any management fee or class expense change, a waiver ending or ending sooner, manager or subadviser changes including a new title, objective, strategy, allocation limits, derivatives, tracked or comparison index, a large turnover jump, minimum investment, fund name, opening, closing, merging, liquidating |
| Worth noting | Show it, at lower priority, as a possible manager question | Very small move in other expenses, waiver extended on the same terms, updated returns or turnover, board changes |
| Leave out | Nothing changed, or not useful to the analyst | Rewording, broker-specific sales charge waivers, frequent-trading rules, index brand renames, titles newly shown but not changed, adviser subsidiaries reorganized, non-diversified status caused only by the index |

**Out of scope:** changes to risk wording. They can matter, but not for this proof of concept. The brief
counts them and does not list them.

- Report every change separately with its own citation, even within one filing.
- *Upcoming* means the change takes effect after the filing date.

- One entry covers one change to one fund. A change to another fund in the same filing is never
  attributed to this fund.

## When a change is shown

Every change has two dates: when it was **published** (the filing date) and when it takes **effect**.

| Section | Rule |
|---|---|
| Needs attention now | Material, and takes effect within 30 days or took effect in the last 7 |
| New in the last 30 days | Material, published in the last 30 days, not already above |
| Coming later | Material, takes effect more than 30 days out, or announced with no date yet |
| Worth noting | Lower priority, published in the last 30 days or taking effect within 30 |
| Past year | Everything else. Material changes are listed by fund, collapsed |

- A dated upcoming change stays visible from publication until 7 days after it takes effect.
- An announcement with no date stays under Coming later, because expiring it could hide a pending merger.
- A recent filing about something already in effect still shows as new, marked "already in effect".
- The same change in several filings is one entry that lists every filing. If a later filing moves
  the date, the newest date wins and the entry says so.

Run it with `python -m filing_intel.fund_brief`. The rules live in `src/filing_intel/alerts.py`.

**Not built yet:** whether a routine notice recurs every year, and suggested manager questions.

## Compare models

    export OPENAI_API_KEY=... ANTHROPIC_API_KEY=...
    python -m filing_intel.model_eval --max-cost 5

All models get the same prompt, cases, schema and effort. Code does the scoring, with no model as
judge. The default models are two pairs with equal list prices. The keyword detector is scored
on the same cases as a no-AI reference. The cost limit is checked before each case, so a run can
end slightly above it.

The cases are fictional text for agreeing on rules and running first baselines. Before quoting
results, build a holdout from real filings and keep it out of prompt changes.

## Pull real funds

    export SEC_USER_AGENT="Your Name you@yourdomain.com"
    python -m filing_intel.fund_pull

This reads summary prospectuses (497K) and supplements (497) from the past year for the 20 funds in
`evals/fund/coverage.json`, and compares each summary with the previous year's. It lists passages
that name a future date. It does not read full prospectuses (485BPOS), and it reads at most eight
supplements per fund and reports how many it skipped.

Both also run from the **Fund pull and model comparison** workflow once it is on `main`.
