# Fund brief: what changed in SEC filings, and what needs attention now

Funds announce manager departures, fee changes and strategy shifts inside long SEC filings.
This tool reads those filings, finds what changed, and shows a fund analyst only what matters today.
Every change comes with a quote from the filing.

**[Open the demo](https://alexanderwchristian.github.io/sec-filing-intelligence-agent/)** ·
**[See how I tested it](https://alexanderwchristian.github.io/sec-filing-intelligence-agent/evals.html)**

<a href="https://alexanderwchristian.github.io/sec-filing-intelligence-agent/"><img src="docs/fund-brief.png" alt="Fund brief listing changes that need attention now, with days until each takes effect" width="760"></a>

The demo is a saved run on real filings for 20 funds from December 23, 2026. It read 122 filings and found
312 changes. Four needed attention that day.

## How it works

1. **Pull** each fund's summary prospectuses and supplements from SEC EDGAR.
2. **Compare** each prospectus with the previous year's, using an OpenAI or Claude model.
3. **Check** in code that every quote is really in the filing. Findings that fail are dropped and counted.
4. **Merge** the same change reported in several filings into one line.
5. **Prioritize** by date. A change stays visible until a week after it takes effect, then moves to the past year.

The model reads. Plain code handles evidence, dates and priority, so those rules can be tested.

## How I tested it

Missing a real change is the costliest error for an analyst, so recall comes first.

| Model | Recall | Precision | Cost |
|---|---|---|---|
| Claude Haiku 5.5 | 100% | 100% | $0.03 |
| Claude Sonnet 5.6 | 100% | 100% | $0.44 |
| GPT-6.2 Sol | 100% | 95% | $0.26 |
| GPT-6 Luna | 96% | 100% | $0.01 |
| Keyword rules (no AI) | 33% | 47% | $0.00 |

These are 24 fictional practice cases, and the prompt was written with their rules in mind. They show the approach
works. They do not predict accuracy on real filings.

On real filings, I agreed that **23 of 29** changes flagged by two models were material (79%), but only 3 of 34
flagged by just one. Those 29 were picked for variety, not at random. Recall on real filings is not measured yet, and **[the evals page](https://alexanderwchristian.github.io/sec-filing-intelligence-agent/evals.html)**
covers what testing changed and what I have not proven.

## Choices I made

- **Focused scope:** one user, a fund analyst. Risk wording is left out, and the brief says how many such changes it skipped.
- **Gaps are visible:** the brief lists filings it could not read, so silence is never mistaken for no change.
- **Low-cost models:** a full run over 20 funds costs about $0.15.

## Run it

```bash
pip install -e '.[dev]'
pytest
python -m filing_intel.site                              # rebuild the demo pages, no keys needed

export SEC_USER_AGENT="Your Name you@example.org"        # the SEC asks for a real contact
export OPENAI_API_KEY=...                                # or ANTHROPIC_API_KEY
python -m filing_intel.fund_brief --models gpt-6-luna    # a fresh brief from live filings
python -m filing_intel.model_eval --max-cost 2           # compare models (needs both keys)
```

The **Fund pull and model comparison** workflow under GitHub Actions runs the same steps.

## Where things are

| Path | What it is |
|---|---|
| `src/filing_intel/fund_pull.py` | Finds and downloads filings |
| `src/filing_intel/model_eval.py` | The prompt, model calls and scoring |
| `src/filing_intel/fund_brief.py` | Checks findings and writes the brief |
| `src/filing_intel/alerts.py` | Date and priority rules |
| `evals/fund/` | Cases, labels and results |
| `docs/FUND_EVALS.md` | Labeling rules in detail |

An earlier version compared 10-K filings and tracked stocks. Its code still works and is described in the
[earlier README](docs/archive/EARLIER_README.md).

Independent personal project using public SEC filings. Not affiliated with the SEC or any fund company.
Not investment advice.
