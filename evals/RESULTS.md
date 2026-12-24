# Evaluation results

> Fictional filings with hand-written labels; not an estimate of accuracy on real SEC filings.

| Set | Cases passed | Precision | Recall | F1 |
|---|---|---|---|---|
| adversarial | 10/10 | 1.00 | 1.00 | 1.00 |
| core | 22/22 | 1.00 | 1.00 | 1.00 |
| stretch | 0/3 | 0.00 | 0.00 | 0.00 |
| holdout | 10/14 | 0.91 | 0.77 | 0.83 |

The detector was tuned against core and adversarial, so holdout is the fairer number.

| Other checks | Result |
|---|---|
| Benchmark: evidence quotes found verbatim in the stored filing | 79/79 |
| Benchmark: effective dates correct | 4/4 |
| Benchmark: pipeline checks (baseline, replay, failure handling) | 206/206 |
| Holdout: evidence quotes found verbatim in the stored filing | 17/17 |
| Holdout: effective dates correct | 3/3 |
| Holdout: pipeline checks (baseline, replay, failure handling) | 81/81 |
| Agent guardrails (scripted model) | 13/13 |

## Cases that fail

- `stretch-paraphrase`: Reworded risk with the same meaning should not be flagged. Result: false risk_disclosure removed; false risk_disclosure added.
- `stretch-year-roll`: Routine fiscal-year roll-forward should not be flagged. Result: false management_governance revised.
- `stretch-guidance-no-keyword`: Outlook raised without using the usual keywords. Result: missed guidance ($2.1 billion).
- `h-fund-manager-retires-no-title`: Retirement described without the words portfolio manager. Result: missed portfolio_manager (Okafor).
- `h-stock-customer-loss`: Loss of a major customer, with no category keyword. Result: missed risk_disclosure (largest customer).
- `h-stock-8k-auditor`: Auditor dismissed, a common 8-K item. Result: missed management_governance (Pell & Marsh).
- `h-stock-share-count-boilerplate`: Routine cover-page style update that is not a finding. Result: false management_governance revised.

**Regression gate:** passed
