# `docs` folder

This folder holds **cross-cutting documentation** for the monorepo: architecture guides, technical decisions, conventions, processes, and any material shared across applications, pipelines, agents, and workflows.

- **Main purpose**: provide a single place for “global” project documentation (not tied to one app or agent only).
- **Recommendation**: organize docs by topic (architecture, deployment, data, security, observability, etc.) and keep links from each component’s README to these guides.

> _Spanish version: [README.es.md](./README.es.md)._

## Existing documents

- [`hitos.md`](./hitos.md) — record of completed milestones, their folders, and their public demos (in Spanish).
- [`ARCHITECTURE_PROPOSAL.md`](./ARCHITECTURE_PROPOSAL.md) — backend architecture proposal (FastAPI modular monolith
  by business domain) for `services/api/`; not implemented yet (in Spanish).
- [`analizador-incidencias.md`](./analizador-incidencias.md) — CX incidents CSV analyzer: script, API, backoffice page,
  validation rules, metrics and decisions (in Spanish).
- [`pruebas-analizador-incidencias.md`](./pruebas-analizador-incidencias.md) — analyzer test record (in Spanish).
- [`gestor-incidencias.md`](./gestor-incidencias.md) — centralized incident manager: model, historical CSV seed,
  endpoints, backoffice pages, error handling, tests and limitations (in Spanish).
- [`inventario.md`](./inventario.md) — Milestone 5, inventory backend: `/inventory` API with SQLModel, mapping to the
  briefing's file structure, per-warehouse stock rules, seed data, Supabase and limitations (in Spanish).
- [`telemetry/telemetry-plan.md`](./telemetry/telemetry-plan.md) and
  [`telemetry/event-schemas.json`](./telemetry/event-schemas.json) — telemetry plan (design, in Spanish): 43 events,
  envelope, allowlists, privacy and retention (validatable JSON Schema).
- [`telemetry/telemetry-capture.md`](./telemetry/telemetry-capture.md) — telemetry capture (in Spanish): backoffice
  `TelemetryService` (`track()`, batching, retries, `sendBeacon`), temporary receiver `POST /telemetry/events`,
  instrumented events, variables, tests and limitations.
- [`telemetry/telemetry-storage.md`](./telemetry/telemetry-storage.md) — telemetry storage (in Spanish):
  `telemetry_events` table in Supabase (migration, indexes, RLS and immutability), per-event validation with partial
  batch acceptance, bulk insert and the `{received, stored, rejected}` response.
- [`telemetry/telemetry-report.md`](./telemetry/telemetry-report.md) — technical telemetry report (in Spanish):
  Pandas pipeline over `telemetry_events` (SQL period and event-type filters), `GET /telemetry/report` with a 60 s
  cache, metric definitions, error classification, real Supabase verification and the backoffice section.
- [`../data/pipelines/PIPELINE_DESIGN.md`](../data/pipelines/PIPELINE_DESIGN.md) and
  [`reporting/weekly-performance-pipeline.md`](./reporting/weekly-performance-pipeline.md) — weekly warehouse/client
  performance pipeline (in Spanish): design (KPI → event traceability, ISO week, idempotency, run log and the Prefect 3
  implementation: flows, tasks, retries, caching and partial failures) and operations (commands, cron, `/reporting`
  endpoints, verification).
- [`rag/rag-design.md`](./rag/rag-design.md) — RAG knowledge base (Milestone 7, in Spanish): architecture, corpus,
  semantic chunking, 4Geeks models, Qdrant, similarity threshold, Recall@3, `POST /knowledge/query`, the `/conocimiento`
  backoffice page, tests and configuration.
- [`agent/langgraph-agent.md`](./agent/langgraph-agent.md) — LangGraph support agent (in Spanish): graph, routing between the RAG
  and the read-only incident and inventory tools (through the [MCP server](../mcps/trackflow-mcp/README.md)), contracts,
  timeout and fallback, traces (`agent_traces`),
  `POST /agent/query`, evals, configuration and limitations.
- [`agent/agent-memory.md`](./agent/agent-memory.md) — agent memory (Milestone 8, MEM-092, in Spanish): chosen architecture and
  alternatives, memory vs RAG, self-evaluation, consent, audit log, expiry, security, API and limitations.
  [`agent-memory-evidence.md`](./agent-memory-evidence.md): approved and rejected cycles and other cases with the real model.
- [`agent/agent-guardrails.md`](./agent/agent-guardrails.md) — agent guardrails (Milestone 8, SEC-114, in Spanish): protection
  layers, instruction hierarchy, message classification, RAG and MCP content as data, output checks, logging and counters,
  documented jailbreaks, tests and limitations.
- [`agentic-workflows/rfp-intake.md`](./agentic-workflows/rfp-intake.md) — RFP intake and routing (Milestone 9, Part 1, in
  Spanish): from a PDF to what Sales must ask each department. Graph, agents, tables and migration, `/api/rfps`, failure
  recovery, the handoff contract for Part 2, results with the sample documents and limitations.
- [`telemetry/nightly-export.md`](./telemetry/nightly-export.md) — nightly telemetry process (DEV-53, in Spanish):
  standalone script that exports the day to CSV and runs the pipeline in a subprocess, `job_runs` table (state
  machine, atomic lock via a partial unique index, per-date idempotency), cron, logs, tests and limitations.
- [`docker.md`](./docker.md) — Docker setup of the monorepo (in Spanish): `interfaces` (website + backoffice) and
  `backend` (API) containers, development Compose with hot reload, production Compose, environment variables and
  deployment to the VPS without public access.
- [`despliegue-api.md`](./despliegue-api.md) — deployment instructions (not executed) for `services/api` and the
  production backoffice: tarball, `uv`, variables, proxy, authentication and checks (in Spanish).
