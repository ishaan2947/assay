# ASSAY's record

Written by the nightly run, and only ever added to. The code is on the `main` branch.

- `ledger.jsonl` holds every strike and its results. Each line carries the hash of the line before.
- `runs/` has one file for each session, including the attempts that failed.
- `specimens/` has one file for each finalist, with the evidence and why it was turned down.
- `outbox.jsonl` shows which alerts were sent, so that none is ever sent twice.
- `mode.json` says when the trial began and when alerts went live.
