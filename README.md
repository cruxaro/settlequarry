# SettleQuarry

Investigate synthetic payment and settlement discrepancies from their underlying statement rows. Assign an analyst, collect evidence, resolve ambiguous pairings and submit balancing decisions to an independent checker. Reports separate source variance from approved internal entries for each currency.

## Start a local investigation

Use Python 3.12 and uv. From source, run `uv sync --locked --no-dev --python 3.12` and prefix these commands with `uv run --locked`. See [installation and workflow](docs/operator.md) for the release wheel.

In a new private directory:

```sh
settlequarry init
settlequarry user alex analyst analyst.token
settlequarry user casey checker checker.token
SETTLEQUARRY_SESSION_KEY="$(openssl rand -hex 32)" settlequarry serve
```

Open [the investigation desk](http://127.0.0.1:8058). As Alex, use **Statements** to load the synthetic sample. Assign yourself the fee variance case and inspect both source rows before proposing an adjustment. Sign in separately as Casey to approve it and verify the report. A subsequently approved reversal reopens the variance and preserves the approved history.

The workspace works with synthetic files and internal records only. There are no bank connectors or payment execution paths. [Security and limitations](SECURITY.md) · [Verification](docs/verification.md)
