# `data/pipelines` folder

This folder groups **all data pipelines in the monorepo** related to the company: ingestion, ETL/ELT, cleaning, transformation, and loading into analytical or production systems.

Each subfolder or file under `data/pipelines/` should represent **one pipeline or job set** (for example `sales-etl`, `telemetry-stream`, `customer-segmentation`) and include the required configuration (scripts, orchestration, connectors, schemas, etc.).

- **Main purpose**: consolidate in one place the data movement and transformation logic that powers the company’s applications and analytics.
- **Recommendation**: document pipelines as you add them—their goal, data sources and sinks, dependencies, and how to run them in development, testing, and production.

> _Spanish version: [README.es.md](./README.es.md)._

## Current pipelines

### RFP intake and routing (Milestone 9, Part 1)

[`rfp_intake/`](./rfp_intake/): LangGraph graph that turns an RFP PDF into Markdown, decides whether it is a client request,
extracts its metadata, routes it only to the departments it needs and consolidates what Sales must ask each of them. The
`rfp.process_ticket` Celery task runs it when a PDF is uploaded in the backoffice (`/rfps`); results go to the `rfp_*` tables.
Design (in Spanish): [`docs/agentic-workflows/rfp-intake.md`](../../docs/agentic-workflows/rfp-intake.md).

### RAG knowledge base — retrieval and generation (Milestone 7)

[`rag.py`](./rag.py): `retrieve()` (Qdrant search + similarity threshold), `generate_answer()` (sales-voice prompt +
4Geeks generation model) and `query()` = `retrieve()` + `generate_answer()`, used by `POST /knowledge/query`. Corpus
preparation, `embed()` and indexing live in [`../process/rag.py`](../process/rag.py). Design (in Spanish):
[`docs/rag/rag-design.md`](../../docs/rag/rag-design.md).

- **Weekly warehouse/client performance report (Prefect 3)** — entry point [`pipeline.py`](./pipeline.py): a main
  flow that coordinates extraction, transformation (one task per KPI) and load subflows (Milestone 6), I/O stages in [`weekly_performance/`](./weekly_performance/), pure transformations in
  [`../process/weekly_performance/`](../process/weekly_performance/). `telemetry_events` (read only) →
  `reporting.weekly_warehouse_client_performance` + `reporting.pipeline_runs`. Design (in Spanish):
  [`PIPELINE_DESIGN.md`](./PIPELINE_DESIGN.md). Run from the repo root:
  `uv run --project services/api --env-file services/api/.env python data/pipelines/pipeline.py` (or
  `python data/pipelines/pipeline.py` with the `services/api` virtual environment active). Unit tests of the KPI
  tasks: `uv run --project services/api python -m pytest tests/pipelines/test_pipeline.py -v`.
- **Sales forecasting — regression model (Random Forest)** — [`sales_forecast/`](./sales_forecast/): its own uv
  environment (`pyproject.toml` + `uv.lock`) and a [README](./sales_forecast/README.md) (in Spanish) with the full report.
  `data/raw/trackflow_sales.csv` (read only) → `data/eval/sales_forecast/`. Pure functions in
  [`../process/sales_forecast/`](../process/sales_forecast/), script
  [`scripts/train_sales_forecast.py`](../../scripts/train_sales_forecast.py). From the repo root:
  `uv run --project data/pipelines/sales_forecast python scripts/train_sales_forecast.py`; tests:
  `uv run --project data/pipelines/sales_forecast python -m pytest tests/pipelines/test_sales_forecast.py -v`.
  Formal evaluation (temporal cross-validation, learning curve, diagnosis):
  `uv run --project data/pipelines/sales_forecast python scripts/evaluate_sales_forecast.py` → report (in Spanish)
  [`data/eval/evaluation_report.md`](../eval/evaluation_report.md); tests in
  `tests/pipelines/test_sales_forecast_evaluation.py`.
