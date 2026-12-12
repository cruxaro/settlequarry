# Simulated settlement operations engagement

A simulated store's financial analysts compare expected payment activity with received settlements. A case owner consolidates evidence and explains discrepancies. A separate checker decides proposed pairings and balancing changes. The audit owner preserves the report, source statements and independent audit head.

Confirm each source's file cutoff, fee sign, currency exponent and evidence identity before ingest. Ask what batch IDs actually guarantee, how partial settlements are exported, what constitutes a definitive external pairing, and whether one analyst can own a case from evidence through review. Clarify which decisions belong outside the workbook and who will maintain a separate checker identity.

Start with the local synthetic sample. Verify matched references and the two-payment, two-settlement group against raw rows. Assign and explain the fee exception, then approve and reverse one balancing amount. Inspect the ambiguity and confirm that an incomplete suggestion cannot be approved. Reconcile each currency and retain the head outside the workspace. Monitor unresolved age, reopened cases and evidence gaps. For a new period create a separate workbook and verify the previous export before handoff.

## Interview preparation

For a 30-second explanation, describe the invariant that each record belongs to exactly one frozen group and each approved adjustment has immutable provenance. In a two-minute demonstration, show source evidence to an analyst, submit a signed minor-unit balancing proposal, approve it under a separate role, then reverse it and check that the original variance returns.

| Question | Evidence to discuss |
| --- | --- |
| Why use integer minor units? | Exact decompositions and per-currency equality without float rounding. |
| Why freeze the scope? | The same source evidence, cases and financial base remain available throughout review. |
| How do many-to-many matches work? | An explicit scoped batch can reconcile by all-component equality. |
| What creates an ambiguous case? | A candidate component with multiple eligible records, insufficient identity or unsupported complexity. |
| Why require a complete pairing? | It prevents reusing a payment or settlement row and leaves other cases disjoint. |
| How are adjustments constrained? | Each amount must oppose and reduce the current variance. |
| How does a reversal work? | A separately approved compensating entry points to the original. |
| What if a worker exits mid-approval? | Posting, decision and audit share one SQLite transaction. |
| What can the audit hash prove? | It detects modifications relative to a known external head. |
| How is the report validated? | Compare raw values, group coverage, exact totals and the frozen snapshot digest. |

Study `domain.py` for the reference rules, `book.py` for transaction boundaries and `test_investigations.py` for the independent arithmetic, rollback and authority checks.
