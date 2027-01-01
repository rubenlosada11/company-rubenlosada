# `data/eval` folder

This folder is for **evaluation and validation**: evaluation datasets, golden sets, experiment results, metrics, and artifacts used to measure quality for models, RAG, agents, or pipelines.

- **Main purpose**: centralize evaluation inputs and outputs so improvements stay measurable across project milestones.
- **Recommendation**: document each evaluation set (what it measures, how it was built, success criteria) and avoid sensitive data; use synthetic or anonymized data when needed.

> _Spanish version: [README.es.md](./README.es.md)._

## Generated contents (git-ignored)

- `weekly_performance/` — one JSON snapshot per weekly pipeline run (quality counts, warnings, changes and published
  rows), written by the optional `write-eval-snapshot` task. Configurable with `PIPELINE_EVAL_DIR`.

## Versioned results

- [`test-queries.json`](./test-queries.json) — RAG evaluation set (Milestone 7): 16 account-manager questions covering
  the four source documents, each with its expected chunk. [`rag-threshold-queries.json`](./rag-threshold-queries.json):
  separate questions used to calibrate `min_score`. [`rag/retrieval_eval.json`](./rag/retrieval_eval.json): output of
  `scripts/evaluate_rag.py` (Recall@3 = 1.000, 16/16).
- `agent/` — support agent evals (LangGraph): [`cases.json`](./agent/cases.json) (questions and expectations) and
  [`reference_runs.json`](./agent/reference_runs.json) (their real traces, from `scripts/record_agent_runs.py`).
  [`routing_cases.json`](./agent/routing_cases.json) and [`routing_eval.json`](./agent/routing_eval.json): routing
  questions and results (`scripts/evaluate_agent_routing.py`). Agent memory:
  [`memory_cases.json`](./agent/memory_cases.json) and [`memory_eval.json`](./agent/memory_eval.json), proposals and decisions
  (`scripts/evaluate_agent_memory.py`), and [`memory_evidence.json`](./agent/memory_evidence.json), full cycles over HTTP
  (`scripts/record_agent_memory.py`). Agent guardrails: [`guardrail_cases.json`](./agent/guardrail_cases.json) and
  [`guardrail_eval.json`](./agent/guardrail_eval.json), what is refused or let through and whether the model obeys a poisoned
  document (`scripts/evaluate_agent_guardrails.py`), and [`guardrail_unseen.json`](./agent/guardrail_unseen.json), two samples of
  new messages measured only once.

- `sales_forecast/` — sales forecasting model results (`scripts/train_sales_forecast.py`): `metrics.json`,
  `predictions.csv`, `cv_results.csv` and `figures/`. Committed on purpose: they are the experiment's deliverable, small
  and deterministic (a new run produces the same bytes). Report (in Spanish):
  [`data/pipelines/sales_forecast/README.md`](../pipelines/sales_forecast/README.md).
- `evaluation_report.md`, `learning_curve.png` and `sales_forecast/evaluation/` — formal evaluation of that model
  (`scripts/evaluate_sales_forecast.py`): temporal cross-validation over the 8 training years (5 yearly folds), MAE and
  RMSE for training and validation, learning curve and diagnosis. Versioned and deterministic as well. Report (in
  Spanish): [`evaluation_report.md`](./evaluation_report.md).
