# Install and investigate

Verify checksums and install the release in a new private environment.

For a source checkout, run `uv sync --locked --python 3.12` and prefix the
commands below with `uv run --locked`. This path lets you open a local workspace and reproduce a synthetic statement reconciliation.

Use the following commands if you already have the archived candidate files.

```sh
shasum -a 256 -c SHA256SUMS
uv venv --python 3.12
uv pip sync --require-hashes settlequarry-runtime.txt
uv pip install --no-deps settlequarry-0.1.0rc1-py3-none-any.whl
source .venv/bin/activate
```

Set `--db PATH` before a command to select a workbook. Use separate users and token files for analysts, checkers and the optional auditor. Users provisioned by the local owner receive a single role. Keep tokens private. The command-line account reads `SETTLEQUARRY_ACTOR` and `SETTLEQUARRY_TOKEN`. The web process separately reads a random `SETTLEQUARRY_SESSION_KEY`.

## Index synthetic statements

Import UTF-8 JSON in the Statements screen or with `settlequarry import FILE`. Every document has `dataset: "synthetic"`, a short source identifier and a `rows` array. Each row has:

- `id`, `kind` (payment or settlement), `stream`, `currency` and ISO `date`
- Optional `batch` and `reference`, using short stable identifiers
- Integer `gross`, `fee`, `adjustment` and `net`, expressed in the currency's minor unit

Positive fee reduces the net amount. Source adjustment adds to net and can be negative. The app requires `gross - fee + adjustment = net` exactly, including for signed refund rows. Reference and batch identifiers match only within the same stream and currency. USD, EUR, GBP and CAD use two digits, JPY zero and KWD three. The report keeps currencies separate.

An identical statement digest returns duplicate counts. Identical rows across files also deduplicate by scoped kind and ID, provided their canonical values agree. A conflicting ID or invalid row rejects the whole import. The app pins the first source digest and row number for every accepted record. Keep source files independently for the audit. Each statement accepts up to 5,000 rows, 4 MiB, and the total workbook up to 16,000 records.

## Freeze, investigate and review

Use Reconcile statements when both sides are present. This freezes one scope and produces exact groups and cases. A later statement belongs in a separate workbook. Start with Cases, choose a currency or assignment, and inspect a fee, dates or ambiguous evidence before editing. An unassigned case can be routed to a provisioned analyst. Only its assignee can propose resolutions, write evidence notes, or reassign it.

An ambiguous case permits a complete set of exact, non-overlapping eligible pairings. Large or incomplete ambiguity remains unresolved. Cases with explicit currency conflicts remain separate. Signed balancing entries can reduce the existing case variance without crossing zero. Checkers may approve or reject a pending request once. To reverse an approved entry, the analyst proposes a separate reversal on that same case and a checker decides it. The resulting opposite entry preserves the original.

Use the report to tie expected, observed, source variance and internal balancing totals per currency. A case can count as unresolved even when net variance is zero, for example when two identical amounts could correspond to multiple transactions. Reconciliation verifies its source partition and frozen content digest before exporting. Use the audit download as a checker or auditor. Retain the head independently and check it with `settlequarry verify-audit FILE --head SHA256`. Verification requires the version 1 event array, complete journal fields, integer sequence numbers and object payloads. Keep the export unmodified. An independently retained head lets the verifier detect a shortened journal.

Use SQLite's backup command for a live workbook or stop the service before taking a filesystem backup. Verify a restored report and retained audit head on an isolated copy. Internal balancing records are simulation evidence. Keep external posting, payment initiation and live account access outside the workflow.
