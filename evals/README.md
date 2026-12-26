# M6 Evaluation Report — Twiggy Genie

## Overview

This directory contains the consolidated evaluation results for Twiggy Genie's M6 sample-intent evaluation.

The report combines successful results from historical evaluation batches covering all 25 unique sample intent IDs (1–25) from `data/intents.json`.

**Important:** These results are consolidated from multiple evaluation runs. They do not represent one uninterrupted 25-intent execution.

## Results

| Metric | Result |
|---|---:|
| Unique intents evaluated | 25 |
| Successful tasks | 25/25 |
| Task success rate | 100% |
| Constraint violations | 0 |
| Average tool calls | 2.76 |
| Average latency | 14,225.11 ms |
| Estimated cost | Not configured |

Cost is unavailable because provider pricing was not configured during these historical runs. It must not be interpreted as $0.

## Methodology

- Dataset: `data/intents.json`
- Selected intent IDs: 1–25
- Database mode: Isolated SQLite
- Evaluation model: Primarily `nvidia/nemotron-3.5-lightning:free`; the initial batch also used `nvidia/nemotron-3.5-super-vl:free`.
- One successful record was selected for each unique intent ID.
- Duplicate IDs across reports were deduplicated.
- Each selected record retains its source report reference.

The consolidated results were validated for:
- Exactly 25 unique intent IDs.
- No missing IDs in the 1–25 range.
- Successful task scoring for every selected record.
- Zero recorded constraint violations.

## Reproducing the Evaluation

The evaluation runner supports selecting all 25 sample intents, saving a JSON report, and resuming interrupted runs.

From the project root:

```powershell
uv run python scripts/run_eval.py --ids 1-25 --delay-seconds 5 --output evals/fresh-run.json
```

For an interrupted run:

```powershell
uv run python scripts/run_eval.py --ids 1-25 --delay-seconds 5 --output evals/fresh-run.json --resume
```

A fresh execution makes live provider API calls. Results may vary with model availability, provider rate limits, and response variability.

## Files

- `m6-results.json` — consolidated historical results, including per-intent responses, scoring, traces, and source report references.
- `README.md` — evaluation methodology, metrics, and reproduction instructions.

## Limitations

- Historical results combine multiple evaluation batches and model configurations.
- The consolidated success rate is based on one successful record per unique intent ID, not the success rate of all attempts.
- Provider/request failures from earlier attempts are not erased; original reports remain available locally.
- Cost estimation was unavailable because pricing was not configured.
- A fresh run is required to claim a new single-run result.
