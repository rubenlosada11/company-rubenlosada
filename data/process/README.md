# `data/process` folder

This folder contains **processed/intermediate data** and/or artifacts produced by pipelines (for example: clean datasets, features, aggregates, intermediate tables, or transformation outputs).

- **Main purpose**: clearly separate “raw” data from data ready for analysis, modeling, or app consumption.
- **Recommendation**: document which pipeline produces each artifact, its schema, refresh cadence, and how quality is validated (checks, constraints, data tests).

> _Spanish version: [README.es.md](./README.es.md)._

## Current contents

- [`weekly_performance/`](./weekly_performance/) — reusable, pure transformations (code, not data) of the weekly
  performance report: data quality rules, KPI aggregation and consistency checks. Used by
  [`data/pipelines/pipeline.py`](../pipelines/pipeline.py).
- [`rag.py`](./rag.py) — RAG knowledge base (Milestone 7): loading the four source documents of
  `docs/company-knowledge-base/`, semantic chunking, `embed()` and an idempotent `setup()` that indexes the
  `trackflow_knowledge` Qdrant collection (`python -m data.process.rag`). [`rag_evaluation.py`](./rag_evaluation.py):
  Recall@k and threshold impact. Design (in Spanish): [`docs/rag/rag-design.md`](../../docs/rag/rag-design.md).
- [`sales_forecast/`](./sales_forecast/) — pure functions of the sales forecasting model (code, not data): CSV
  loading and validation, 8/2-year split, causal features, forecasting with an already trained model and metrics, plus
  temporal cross-validation folds (`cross_validation`) and model evaluation (`evaluation`). Used by
  [`scripts/train_sales_forecast.py`](../../scripts/train_sales_forecast.py) and
  [`scripts/evaluate_sales_forecast.py`](../../scripts/evaluate_sales_forecast.py); see
  [`data/pipelines/sales_forecast/`](../pipelines/sales_forecast/README.md).

## Generated contents (git-ignored)

- `rfps/<ticket_id>/document.md` — a received RFP converted to Markdown by
  [`data/pipelines/rfp_intake/`](../pipelines/rfp_intake/) (Milestone 9). Client document. If deleted, an unfinished analysis
  creates it again from the PDF.
