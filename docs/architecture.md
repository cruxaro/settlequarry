# Architecture

SettleQuarry is an analyst investigation desk for one frozen, synthetic settlement scope. It gives each discrepancy an owner, source timeline, candidate matches, maker-checker decisions and reversible resolution. It complements processor-control and period-close systems. The existing Payment Reconciliation Workbench handles multi-stage source and accounting controls. Ordergauge is a concurrent-history checker. SettleQuarry uses neither implementation.

Each workspace stores canonical source rows and an atomic, frozen reconciliation. Record values use signed integers in the declared currency's minor unit. The source identity, statement hash and row offsets remain available to analysts. Rules first use explicit batch and reference identifiers within a currency and stream. Reference-free rows form a bounded graph based on amount and date. A connected ambiguity remains a case until an analyst proposes a complete non-overlapping assignment and a checker independently approves it.

Case assignment, notes, reviews and simulated balancing entries commit with an append-only event. A reversal records the opposite amount in a distinct reviewed entry and references the original. An out-of-band audit head anchors exports. A report derives totals from raw rows and cross-checks the frozen partition. Internal adjustments affect unresolved variance only. No route submits a payment, posts to a general ledger or connects to an external financial service.

- [ISO 4217 currency data](https://www.six-group.com/en/products-services/financial-information/market-reference-data/data-standards.html)
- [Payout reconciliation and itemized settlement evidence](https://docs.stripe.com/reports/payout-reconciliation)
- [GAO segregation of duties](https://www.gao.gov/assets/gao-25-107721.pdf)
