# Reproduce verification

```sh
uv sync --locked --python 3.12
uv run --locked ruff check src scripts tests
uv run --locked ruff format --check src scripts tests
uv run --locked pytest -q
uv run --locked python -m scripts.measure
npm ci --ignore-scripts
npx playwright install chromium
npm run browser
uv build --no-sources
```

The shipped synthetic office scope includes 17 records over five currencies, one exact 2-to-2 batch, two exact referenced pairs, a fee variance, an ambiguous component, a missing settlement and cross-currency evidence. The independent arithmetic test uses exact decimal major-unit sums and compares against the partitioned minor-unit report. Reordering source records leaves the reconciliation unchanged. Tests also verify conflicting-import rollback, audit mutation detection, compromised frozen provenance detection, duplicated review contention and rollback after process exit between posting and audit append.

The bounded benchmark generates 1,200 synthetic payment labels before reconciliation, spanning exact reference matches, raised fees and deliberately missing settlements across four currencies. It compares each observed group with its generator label. It evaluates this rule set under constructed data, with no claim of real-industry accuracy.

The browser test loads the sample, assigns an analyst, writes a source-linked note, proposes a balancing adjustment, signs in as a separate checker, approves and reverses the adjustment, then verifies report and audit exports. Mobile and desktop captures are stored in the exact verification evidence. Linux and hosted macOS runtime, browser and wheel verification remain pending.
