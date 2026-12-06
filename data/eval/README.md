# `data/eval` folder

This folder is for **evaluation and validation**: evaluation datasets, golden sets, experiment results, metrics, and artifacts used to measure quality for models, RAG, agents, or pipelines.

- **Main purpose**: centralize evaluation inputs and outputs so improvements stay measurable across project milestones.
- **Recommendation**: document each evaluation set (what it measures, how it was built, success criteria) and avoid sensitive data; use synthetic or anonymized data when needed.

> _Spanish version: [README.es.md](./README.es.md)._

## Generated contents (git-ignored)

- `weekly_performance/` — one JSON snapshot per weekly pipeline run (quality counts, warnings, changes and published
  rows), written by the optional `write-eval-snapshot` task. Configurable with `PIPELINE_EVAL_DIR`.

## Versioned results

- `sales_forecast/` — sales forecasting model results (`scripts/train_sales_forecast.py`): `metrics.json`,
  `predictions.csv`, `cv_results.csv` and `figures/`. Committed on purpose: they are the experiment's deliverable, small
  and deterministic (a new run produces the same bytes). Report (in Spanish):
  [`data/pipelines/sales_forecast/README.md`](../pipelines/sales_forecast/README.md).
- `evaluation_report.md`, `learning_curve.png` and `sales_forecast/evaluation/` — formal evaluation of that model
  (`scripts/evaluate_sales_forecast.py`): temporal cross-validation over the 8 training years (5 yearly folds), MAE and
  RMSE for training and validation, learning curve and diagnosis. Versioned and deterministic as well. Report (in
  Spanish): [`evaluation_report.md`](./evaluation_report.md).
