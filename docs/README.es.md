# Carpeta `docs`

Esta carpeta contiene la **documentación transversal** del monorepo: guías de arquitectura, decisiones técnicas, convenciones, procesos, y cualquier material compartido entre aplicaciones, pipelines, agentes y workflows.

- **Propósito principal**: tener un punto único para la documentación “global” del proyecto (no específica de una sola app/agente).
- **Recomendación**: organiza la documentación por temas (arquitectura, despliegue, datos, seguridad, observabilidad, etc.) y mantén enlaces desde los READMEs de cada componente hacia estas guías.

## Documentos existentes

- [`hitos.md`](./hitos.md) — registro de los hitos completados, sus carpetas y sus demos públicas.
- [`ARCHITECTURE_PROPOSAL.md`](./ARCHITECTURE_PROPOSAL.md) — propuesta de arquitectura de backend (monolito
  modular FastAPI por dominios de negocio) para `services/api/`; aún no implementada.
- [`analizador-incidencias.md`](./analizador-incidencias.md) — analizador del CSV de incidencias de CX: script,
  API, página del backoffice, reglas de validación, métricas y decisiones.
- [`pruebas-analizador-incidencias.md`](./pruebas-analizador-incidencias.md) — registro de pruebas del analizador.
- [`gestor-incidencias.md`](./gestor-incidencias.md) — gestor de incidencias centralizado: modelo, seed del CSV
  histórico, endpoints, páginas del backoffice, manejo de errores, tests y limitaciones.
- [`inventario.md`](./inventario.md) — Hito 5, gestión de inventario backend: API `/inventory` con SQLModel,
  equivalencia con la estructura del briefing, reglas de stock por almacén, datos semilla, Supabase y limitaciones.
- [`telemetry/telemetry-plan.md`](./telemetry/telemetry-plan.md) y
  [`telemetry/event-schemas.json`](./telemetry/event-schemas.json) — plan de telemetría (diseño): 43 eventos,
  envelope, allowlists, privacidad y retención (JSON Schema validable).
- [`telemetry/telemetry-capture.md`](./telemetry/telemetry-capture.md) — captura de telemetría: `TelemetryService`
  del backoffice (`track()`, lotes, reintentos, `sendBeacon`), receptor temporal `POST /telemetry/events`, eventos
  instrumentados, variables, pruebas y limitaciones.
- [`telemetry/telemetry-storage.md`](./telemetry/telemetry-storage.md) — almacenamiento de telemetría: tabla
  `telemetry_events` en Supabase (migración, índices, RLS e inmutabilidad), validación individual con aceptación
  parcial de lotes, bulk insert y respuesta `{received, stored, rejected}`.
- [`telemetry/telemetry-report.md`](./telemetry/telemetry-report.md) — reporte técnico de telemetría: pipeline con
  Pandas sobre `telemetry_events` (periodo y tipos filtrados en SQL), `GET /telemetry/report` con caché de 60 s,
  definición de las métricas, clasificación de incidencias, verificación en Supabase y sección del backoffice.
- [`../data/pipelines/PIPELINE_DESIGN.md`](../data/pipelines/PIPELINE_DESIGN.md) y
  [`reporting/weekly-performance-pipeline.md`](./reporting/weekly-performance-pipeline.md) — pipeline del Reporte
  Semanal de Desempeño por Almacén y Cliente: diseño (trazabilidad KPI → evento, semana ISO, idempotencia, registro
  de ejecuciones e implementación con Prefect 3: flows, tasks, reintentos, caché y fallos parciales) y operación
  (comandos, `cron`, endpoints `/reporting`, verificación).
- [`rag/rag-design.md`](./rag/rag-design.md) — **base de conocimiento RAG** (Hito 7): arquitectura (`setup`,
  `embed`, `retrieve`, `generate_answer`, `query`), corpus de `company-knowledge-base/`, chunking semántico, modelos de
  4Geeks, Qdrant (`trackflow_knowledge`, coseno, idempotencia), umbral, Recall@3, `POST /knowledge/query`, interfaz
  `/conocimiento`, tests y configuración.
- [`agent/langgraph-agent.md`](./agent/langgraph-agent.md) — **agente de soporte con LangGraph**: grafo, enrutamiento entre
  el RAG y las tools de solo lectura de incidencias e inventario (a través del
  [servidor MCP](../mcps/trackflow-mcp/README.md)), contratos, timeout y fallback, traces (`agent_traces`),
  `POST /agent/query`, evals, configuración y limitaciones.
- [`agent/agent-memory.md`](./agent/agent-memory.md) — **memoria del agente** (Hito 8, MEM-092): arquitectura elegida y
  alternativas, memoria frente a RAG, autoevaluación, consentimiento, auditoría, caducidad, seguridad, API y limitaciones.
  [`agent-memory-evidence.md`](./agent-memory-evidence.md): los ciclos aprobado y rechazado y los demás casos, con el modelo real.
- [`agent/agent-guardrails.md`](./agent/agent-guardrails.md) — **guardrails del agente** (Hito 8, SEC-114): capas de protección,
  jerarquía de instrucciones, clasificación de mensajes, contenido del RAG y de MCP como datos, control de salida, registro y
  contadores, jailbreaks documentados, tests y limitaciones.
- [`agentic-workflows/rfp-intake.md`](./agentic-workflows/rfp-intake.md) — **recepción y enrutamiento de RFPs** (Hito 9, Parte
  1): de un PDF a qué pedir a cada departamento. Grafo, agentes, tablas y migración, `/api/rfps`, recuperación ante fallos,
  contrato del handoff para la Parte 2, resultados con las muestras y limitaciones.
- [`telemetry/nightly-export.md`](./telemetry/nightly-export.md) — proceso nocturno de telemetría (DEV-53): script
  independiente de la API que exporta el día a CSV y lanza el pipeline en un subprocess, tabla `job_runs` (máquina de
  estados, candado atómico con índice único parcial, idempotencia por fecha), `cron`, logs, pruebas y limitaciones.
- [`docker.md`](./docker.md) — Docker del monorepo: contenedores `interfaces` (website + backoffice) y `backend`
  (API), Compose de desarrollo con hot reload y de producción, variables, despliegue en el VPS sin acceso público,
  actualización, vuelta atrás y problemas habituales.
- [`despliegue-api.md`](./despliegue-api.md) — instrucciones (no ejecutadas) para desplegar `services/api` y conectar
  el backoffice de producción: tarball, `uv`, variables, proxy, autenticación y verificación.
