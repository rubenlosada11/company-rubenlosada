# `data/raw` folder

This folder is intended for **raw data** related to the company: dumps, exports, sample files, event samples, or untransformed datasets.

- **Main purpose**: serve as a landing zone or reference for original data before pipelines process it.
- **Recommendation**: document each dataset’s origin, format, expected size, privacy/PII considerations, and how it is versioned (ideally avoiding sensitive data in the repository).

> _Spanish version: [README.es.md](./README.es.md)._

## Generated contents (git-ignored)

- `prefect-results/` — cached results of the weekly pipeline's `transform-weekly-kpis` task (1-day expiration; safe
  to delete).
- `telemetry_YYYY-MM-DD.csv` — daily copy of `telemetry_events` (that UTC day's events) written by the nightly process
  [`scripts/nightly_export.py`](../../scripts/nightly_export.py). Audit/recovery backup only: no pipeline reads it.
  Never overwritten; contains user and session pseudonyms (not committed).

- `rfps/<ticket_id>.pdf` — requests for proposal (RFPs) uploaded from the backoffice, exactly as received (Milestone 9). **Client
  documents.** Never overwritten; deleting one makes it impossible to retry its analysis. Design (in Spanish):
  [`docs/agentic-workflows/rfp-intake.md`](../../docs/agentic-workflows/rfp-intake.md).

## Versioned datasets

- `trackflow_sales.csv` — TrackFlow monthly consolidated revenue, 2016-01 to 2025-12 (120 rows). Origin: the official
  4Geeks AI Engineering syllabus CSV (`content/contexts/sales-forecasting/trackflow/`), copied unchanged; described in
  [`CONTEXT-sales-forecasting.es.md`](../../CONTEXT-sales-forecasting.es.md). Fictitious aggregated data, no personal
  data. **Read only:** the sales forecasting model checks its SHA-256 (line endings normalized to LF) on every run and in
  the tests; no process writes it.
