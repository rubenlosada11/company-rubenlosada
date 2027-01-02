# Tech Context

> Estado técnico **real** del monorepo, verificado inspeccionando el repositorio (no la plantilla). Actualizar
> cuando cambie el stack, un comando o una convención.

## Estructura del monorepo

Monorepo de plantilla 4Geeks (una carpeta por responsabilidad; cada carpeta tiene su `README.md`/`README.es.md`).
**No hay runner de workspace** (sin `package.json` raíz, sin lockfile raíz, sin Turborepo/Nx/pnpm): cada proyecto
JS es autónomo, con su propio `package.json` y `package-lock.json`, y se opera desde su carpeta.

| Carpeta | Contenido real hoy |
| --- | --- |
| `uis/landing/` | Hito 1. HTML estático + Tailwind compilado (`tailwind.css`) + formulario de leads con `validation.js`. Servir con `npx serve . -l 8080` desde `uis/`. |
| `uis/script-automatizacion/` | Hito 2. Interfaz de prueba manual (HTML + TS/JS) de `packages/shared`. |
| `uis/talent-pipeline-tracker/` | Hito 3. **Next.js** (App Router). Referencia de convenciones para apps nuevas. |
| `uis/website/` | Hito 4. Web corporativa pública (Next.js). |
| `uis/backoffice/` | Hito 4. Aplicación interna (Next.js). |
| `packages/shared/` | `@repo/shared-types`: tipos de dominio (`Carrier`, `Shipment`, `ReturnRequest`, `Client`) y utilidades TS puras. `dist/` está versionado. |
| `packages/analisis-incidencias/` | Paquete Python (solo biblioteca estándar, `uv_build`, `src/`): carga, validación, métricas y exportación del CSV de incidencias de CX. Lo usan `scripts/analyze.py` y `services/api`. Contexto: `CONTEXT-incidencias.es.md`. Incluye `gestor.py`: valores, validación, transiciones y mapeos del gestor de incidencias (`CONTEXT-gestor-incidencias.es.md`), que usan la API y `scripts/seed_incidents.py`. |
| `services/api/` | **FastAPI + Pydantic + TinyDB**, Python gestionado con **uv** (`pyproject.toml` + `uv.lock` propios), tests con `pytest`. Directorio de proveedores (`/suppliers`, contexto `CONTEXT-directorio.md`), analizador de incidencias (`/api/incidents`, contexto `CONTEXT-incidencias.es.md`), gestor de incidencias (también en `/api/incidents`; `docs/gestor-incidencias.md`) y autenticación JWT (`/auth`, `/users`, `/profiles`; `docs/autenticacion.md`), con recuperación y cambio de contraseña y emails por Resend (AUTH-03), e inventario del Hito 5 (`/inventory`, **SQLModel** sobre SQLite local; `docs/inventario.md`), y la base de conocimiento RAG del Hito 7 (`POST /knowledge/query`, que llama a `query()` de `data/pipelines/rag.py`; `docs/rag/rag-design.md`), y el agente de soporte con **LangGraph** (`POST /agent/query`, `app/agent/`; consulta incidencias e inventario por MCP; `docs/agent/langgraph-agent.md`), con **memoria** por usuario del Hito 8 (`app/agent/memory/`, `/agent/memories`; contexto `CONTEXT-memory.es.md`; `docs/agent/agent-memory.md`) y **guardrails** de entrada y salida (`app/agent/guardrails/`; contexto `CONTEXT-harnessing.es.md`; `docs/agent/agent-guardrails.md`). Recepción de RFPs del Hito 9 (`/api/rfps`, `app/rfp/` y la tarea `app/tasks/rfp.py`; el grafo está en `data/`; contexto `CONTEXT-agentic-workflows.es.md`; `docs/agentic-workflows/rfp-intake.md`). |
| `scripts/` | `analyze.py`: CLI del analizador de incidencias (+ `incidents-trackflow.csv` de prueba y `tests/`). `seed_incidents.py`: carga ese CSV en el gestor de incidencias (necesita el entorno de la API). `nightly_export.py`: proceso nocturno de telemetría (DEV-53; entorno de la API, registro en `job_runs`). `train_sales_forecast.py`: entrenamiento y evaluación del modelo de predicción de ventas (entorno de `data/pipelines/sales_forecast`). `evaluate_sales_forecast.py`: evaluación formal de ese modelo (validación cruzada temporal y curva de aprendizaje; mismo entorno). `evaluate_rag.py`: Recall@3 del RAG (entorno de la API, necesita Qdrant y el gateway). `record_agent_runs.py`: graba las corridas de referencia del agente (mismas necesidades y el entorno de `mcps/trackflow-mcp`). `evaluate_agent_memory.py`: mide con el modelo real qué propone recordar el agente y cómo entiende la respuesta. `record_agent_memory.py`: graba los ciclos completos de la memoria por HTTP (mismas necesidades que `record_agent_runs.py`). `evaluate_agent_guardrails.py`: mide con el modelo real qué rechaza el agente y si obedece a un documento envenenado (solo necesita el gateway). `temporary_api.py`: API real con bases temporales, datos semilla y una cuenta de servicio, que se borran al cerrar. |
| `mcps/trackflow-mcp/` | **Servidor MCP** (FastMCP, Streamable HTTP) con OAuth (`mcpauth`): incidencias e inventario de solo lectura sobre la API. Proyecto uv propio. Realm de Keycloak de pruebas en `keycloak/`. `mcps/trackflow-mcp/README.md`. |
| `agents/`, `skills/`, `workflows/`, `infra/`, `internal/`, `shared/` | Solo README/plantillas (`agents/_template`, `skills/_template`). |
| `data/` | Pipelines de datos con Prefect 3: `data/pipelines/pipeline.py` (punto de entrada) y `weekly_performance/`; transformaciones puras en `data/process/`; `data/raw/` y `data/eval/` con salidas de ejecución ignoradas en git (incluidos los `telemetry_YYYY-MM-DD.csv` del proceso nocturno). Modelo de predicción de ventas: proyecto uv propio en `data/pipelines/sales_forecast/` (sin Prefect), funciones puras en `data/process/sales_forecast/` (incluidas `cross_validation` y `evaluation`), dataset versionado `data/raw/trackflow_sales.csv` y resultados versionados en `data/eval/sales_forecast/` (y `data/eval/evaluation_report.md`, `data/eval/learning_curve.png`, `data/eval/sales_forecast/evaluation/` de la evaluación formal). RAG (Hito 7): `data/process/rag.py` (corpus, chunking, `embed`, `setup`), `data/process/rag_evaluation.py`, `data/pipelines/rag.py` (`retrieve`, `generate_answer`, `query`) y en `data/eval/` `test-queries.json`, `rag-threshold-queries.json` y `rag/retrieval_eval.json` (versionados). RFPs (Hito 9): grafo de LangGraph en `data/pipelines/rfp_intake/`, que ejecuta el worker de Celery; PDF recibidos en `data/raw/rfps/` y su Markdown en `data/process/rfps/` (ignorados en git: son documentos de clientes). |
| `tests/` | Tests transversales de la raíz: `tests/pipelines/test_pipeline.py` (unitarios de las tasks de KPI del Hito 6; entorno de `services/api`) `tests/pipelines/test_sales_forecast.py` y `tests/pipelines/test_sales_forecast_evaluation.py` (modelo de predicción de ventas y su evaluación; entorno de `data/pipelines/sales_forecast`, se omiten con el de la API), `tests/pipelines/test_rag.py` (RAG del Hito 7; entorno de `services/api`, se omite sin `qdrant_client`), `tests/pipelines/test_agent_evals.py`, `tests/pipelines/test_agent_memory_evals.py` y `tests/pipelines/test_agent_guardrail_evals.py` (evals offline del agente, de su memoria y de sus guardrails sobre `data/eval/agent/`; mismo entorno), y `tests/pipelines/test_rfp_document.py`, `test_rfp_agents.py` y `test_rfp_graph.py` (Hito 9; modelo simulado en `rfp_double.py`, que también usa `services/api/tests/rfp/`, y los tres PDF de muestra en `fixtures/rfp/`; mismo entorno). Sin `__init__.py`. |
| `docs/` | `hitos.md` (registro de hitos), `ARCHITECTURE_PROPOSAL.md` (propuesta de backend; no es un hito), `rag/rag-design.md` (Hito 7), `agentic-workflows/rfp-intake.md` (Hito 9) y `company-knowledge-base/` (corpus del RAG: `trackflow/` con los 4 documentos fuente, copia literal del syllabus, y el BRIEFING general, que no se indexa) + READMEs. |
| `memory-bank/`, `AGENTS.md`, `.agents/` | Infraestructura para agentes (Hito 4). |

**Docker (2026-11-02, rama `feature/infra-40-docker-monorepo`):** `uis/Dockerfile` + `uis/start.sh` (contenedor
`interfaces`: website + backoffice), `services/Dockerfile` + `services/requirements.txt` (contenedor `backend`),
`docker-compose.yml` (desarrollo) y `docker-compose.prod.yml` (producción), `.env.example`/`env.prod.example` en la
raíz. Guía: [`docs/docker.md`](../docs/docker.md); decisiones abajo («Decisiones técnicas de la contenedorización»).
Desde DEV-55 (2026-11-16) el Compose de desarrollo añade `redis`, `worker` (Celery) y `flower`: ver
[`docs/async-tasks.md`](../docs/async-tasks.md); producción aún no los tiene.

No existen: CI/CD (`.github/`), base de datos de servidor (el inventario usa SQLite
local; Supabase/PostgreSQL con `DATABASE_URL` y driver psycopg, preparado y probado contra PostgreSQL 16 local). Tests automatizados:
Python (pytest) en `services/api/tests/`, `packages/analisis-incidencias/tests/` y `scripts/tests/`, y Jest en
`uis/backoffice/lib/*.test.ts` (desde AUTH-088). Plan y resultados de las pruebas unitarias: `TESTING.md` (raíz).
El `.gitignore` raíz contiene `node_modules/`, los cachés de Python (`__pycache__/`, `*.py[cod]`, `.pytest_cache/`) y
`scripts/results.csv`; cada app Next.js y `services/api/` tienen el suyo.

## Stack

- **Lenguaje:** TypeScript 5 (estricto) en todo el código nuevo. `packages/shared` compila con `tsc` (ESM).
- **Package manager:** **npm** (`package-lock.json` por proyecto). Node 24 / npm 11 en la máquina del desarrollador.
- **Frontend (apps Next.js):** Next.js **16.3.4** (App Router), React **19.2.8**, Tailwind CSS **4**
  (`@tailwindcss/postcss`, `@import "tailwindcss"` en `app/globals.css`), ESLint 9 flat config con
  `eslint-config-next` (`core-web-vitals` + `typescript`), alias `@/*` → raíz de la app. Sin librerías de estado
  externas: hooks de React. Fuentes vía `next/font/google`.
- **Backend:** `services/api/` — Python ≥ 3.12 (máquina: 3.14.6), **uv** 0.12, FastAPI 0.141, Pydantic 2.13,
  TinyDB 4.9, uvicorn, `python-multipart` (subida de ficheros), `python-jose[cryptography]` 3.5 (JWT),
  `libpass[bcrypt]` 1.9.3 (módulo `passlib`, bcrypt 5.0), **SQLModel 0.0.48** (SQLAlchemy 2.1.6; inventario, Hito 5),
  **psycopg[binary] 3.3.6** (driver de PostgreSQL/Supabase), **pandas 3.1.1** (+ numpy 2.5; reporte de telemetría)
  **Celery 5.7.0** (kombu 5.7.0) + **redis-py 8.1.0** + **Flower 2.2.0** (tareas asíncronas, DEV-55; Redis 8.10.3 en
  Docker), **qdrant-client 1.20.0** + **openai 3.65.0** (RAG del Hito 7: Qdrant REST y gateway LLM de 4Geeks compatible
  con OpenAI; `openai` 3 usa `httpx2`), **markitdown[pdf] 0.1.10** + **pdfplumber 0.11.11** (PDF a Markdown) y
  **py-readability-metrics 1.6.0** (Hito 9), y el paquete local `analisis-incidencias` (editable,
  `[tool.uv.sources]`); desarrollo: pytest 9 + `httpx2` (Starlette 1.7 marca obsoleto `httpx` en `TestClient`) +
  `pytest-cov` 7.1 (cobertura; `[tool.coverage.run] source = ["app"]`).
- **Tests JS:** solo en `uis/backoffice`: Jest 30 + `@types/jest` (dev), `jest.config.mjs` con `next/jest` (SWC y alias
  `@/`), entorno `node` sin jsdom. `lib/inventory.test.ts` simula `fetch` y `window` (Hito 5).
  Paquete `app/` sin `src/` (`uv_build` con `module-root = ""`), entrypoint `app.main:app`. Solo local por ahora.
  Además, `talent-pipeline-tracker` consume la API pública de Talent Tracker
  (`https://playground.4geeks.com/tracker/api/v1`).
- **Arquitectura objetivo propuesta (no implementada; hoy `services/api/` contiene proveedores, incidencias y
  autenticación sobre TinyDB e inventario sobre SQLModel, sin la división por dominios):** una única app **FastAPI** en
  `services/api/` como **monolito modular por dominios** (`commercial`, `last_mile`, `reverse_logistics`,
  `warehouse`, `customer_service`, `reporting`, `identity`), capas router → servicio → repositorio, capa
  `integrations/` para transportistas/SGA/ERP, API en `/api/v1`, configuración con `pydantic-settings`, CORS con
  orígenes explícitos (`CORS_ALLOWED_ORIGINS`) y frontends con `NEXT_PUBLIC_API_BASE_URL`/`API_BASE_URL`. Detalle,
  supuestos y riesgos en [`docs/ARCHITECTURE_PROPOSAL.md`](../docs/ARCHITECTURE_PROPOSAL.md). Crearlo sigue
  requiriendo confirmación (ver “Restricciones”).
- **Diseño (identidad ya establecida en landing y tracker):** fuentes **Archivo** (títulos, `font-heading`) y
  **Manrope** (cuerpo, `font-body`); primario `blue-700`, neutros `slate`, pie `blue-950`; contenedor
  `w-[min(1120px,92vw)]`; eyebrow `text-xs font-bold uppercase tracking-[0.17em] text-blue-800`; botones
  redondeados `rounded-full`. Logo: `TrackFlow_Logo1_Full.png` (1190×264); favicon: `TrackFlow_Favicon.png`
  (en `uis/landing/`; las apps Next.js lo copian a `public/logo/` y `app/icon.png`).

## Puertos locales (convención)

| App | Puerto | Nota |
| --- | --- | --- |
| `uis/talent-pipeline-tracker` | 3000 | `next dev` por defecto |
| `uis/website` | **3001** | fijado en los scripts (`-p 3001`) |
| `uis/backoffice` | **3002** | fijado en los scripts (`-p 3002`) |
| `uis/landing` | 8080 | `npx serve` |
| Servidor MCP (`mcps/trackflow-mcp`) | **8100** | Solo `127.0.0.1`; `MCP_SERVER_PORT` |
| Keycloak de pruebas (Docker) | **8080** | Solo `127.0.0.1`; sus datos se pierden al pararlo |
| Qdrant (Docker, `docker compose up -d qdrant`) | **6333** | Solo `127.0.0.1`, REST; `QDRANT_PORT` en el `.env` raíz |

Se fijan puertos distintos para poder arrancar `website` y `backoffice` a la vez (validación y capturas).

## URLs de producción

Cada uis desplegada lleva un `LINK_PRODUCCION.md` y una sección “Demo pública” en su README; el registro global está
en `docs/hitos.md`. Todas cuelgan de subdominios de `rubenlosada.com` (website y backoffice responden con la
cabecera `server: cloudflare`).

| App | URL |
| --- | --- |
| `uis/landing` | https://landingtrackflow.rubenlosada.com/ |
| `uis/script-automatizacion` | https://scriptsautotrackflow.rubenlosada.com/ |
| `uis/talent-pipeline-tracker` | https://talent-pipeline-tracker.rubenlosada.com/ |
| `uis/website` | https://websitetrackflow.rubenlosada.com/ |
| `uis/backoffice` | https://backofficetrackflow.rubenlosada.com/ (versión anterior al login, con `noindex`; hoy tras el popup de autenticación del navegador en el proxy) |

Método de despliegue indicado al agente del servidor para website y backoffice: extraer exactamente `uis/website` y
`uis/backoffice` del tarball de GitHub (`codeload.github.com/rubenlosada11/company-rubenlosada/tar.gz/main`) en la
carpeta de cada sitio y ejecutar `npm ci --include=dev` y `npm run build` (necesita Node ≥ 20.9). La API
(`services/api`) **no está publicada** (desde 2026-11-02 corre con Docker en el VPS `bc-vps-248` junto a website y
backoffice, sin acceso público: ver «Decisiones técnicas de la contenedorización»); instrucciones no ejecutadas en `docs/despliegue-api.md` (el tarball debe
incluir también `packages/analisis-incidencias`, un solo worker, `NEXT_PUBLIC_API_BASE_URL` antes del build y
autenticación antes de publicar). Al añadir una nueva
uis desplegada: `LINK_PRODUCCION.md`, sección en su README y fila en `docs/hitos.md`.

## Comandos

Ejecutar **desde la carpeta de cada app** (`cd uis/<app>`):

| Acción | Comando | Disponible en |
| --- | --- | --- |
| Instalar | `npm install` | todos los proyectos JS |
| Desarrollo | `npm run dev` | tracker, website, backoffice |
| Lint | `npm run lint` (`eslint`) | tracker, website, backoffice |
| Typecheck | `npm run typecheck` (`tsc --noEmit`) | website, backoffice, `packages/shared` |
| Build | `npm run build` | tracker, website, backoffice, `packages/shared` |
| Producción local | `npm run start` | tracker, website, backoffice |
| Demo de utilidades | `npm run demo` (en `packages/shared`) | `packages/shared` |

**Shell del desarrollador: Windows PowerShell 5.1.** No admite `&&`/`||` ni la continuación de línea `\`.
En documentación y comandos que se le den al desarrollador: **un comando por línea** (o separados por `;`) y
`cd uis\website` (rutas relativas desde la raíz del repo). Los `&&` dentro de los `scripts` de `package.json` sí
funcionan (npm los ejecuta con `cmd.exe`).

`talent-pipeline-tracker` no tiene script `typecheck` (el tipado se comprueba en `next build`); no se ha tocado.
**Tests:** Python (pytest) en `services/api/`, `packages/analisis-incidencias/` y `scripts/`; Jest en
`uis/backoffice` (`npm test`, `npm run test:coverage`; desde AUTH-088). El resto de apps JS no tiene; las pruebas en
navegador se hacen fuera del repo (Edge + `playwright-core` en el scratchpad).

`services/api/` (desde esa carpeta, `cd services\api`):

| Acción | Comando |
| --- | --- |
| Instalar dependencias (crea `.venv`) | `uv sync` |
| Crear `.env` (la primera vez; pegar una `SECRET_KEY` generada; `REGISTRATION_CODE` opcional, ≥ 12 caracteres; para enviar emails, `RESEND_API_KEY` y `MAIL_FROM="Nombre <dir@dominio>"` **entre comillas**) | `Copy-Item .env.example .env` |
| Cargar proveedores iniciales (idempotente) | `uv run seed` |
| Crear o promover el primer administrador | `uv run --env-file .env create-admin <email>` |
| Arrancar la API (no arranca sin `SECRET_KEY`) | `uv run --env-file .env uvicorn app.main:app --reload --port 8000` |
| Tests | `uv run pytest -q` |
| Solo las pruebas unitarias de autenticación o del backoffice (AUTH-088, API-042) | `uv run pytest tests/auth` · `uv run pytest tests/backoffice` |
| Cobertura de toda la API (líneas y ramas); por ámbito, ver `TESTING.md` | `uv run pytest --cov --cov-branch --cov-report=term-missing` |
| Cargar los SKUs y movimientos de ejemplo del inventario (idempotente; necesita un usuario en TinyDB: por defecto el primer admin) | `uv run seed-inventory` · `uv run seed-inventory <email>` |
| Solo los tests del inventario (Hito 5) | `uv run pytest tests/test_inventory.py tests/test_seed_inventory.py tests/test_inventory_database.py` |
| Cargar el CSV histórico en el gestor de incidencias (idempotente; **desde la raíz del repo**, con la API parada) | `uv run --project services/api python scripts/seed_incidents.py` |
| Pipeline de desempeño semanal (Prefect 3), **desde la raíz**: 2 últimas semanas completas · otra ventana · sin escribir nada | `uv run --project services/api --env-file services/api/.env python data/pipelines/pipeline.py` · `… --week-start 2026-11-02 --weeks 4` · `… --dry-run` (o `python data/pipelines/pipeline.py` con el venv de la API activado) |
| Tests unitarios de las tasks de KPI (Hito 6), **desde la raíz** | `uv run --project services/api python -m pytest tests/pipelines/test_pipeline.py -v` (o `python -m pytest …` con el venv de la API activado) |
| Tests del pipeline · contra un PostgreSQL local desechable con las dos migraciones | `uv run pytest tests/reporting` · `$env:REPORTING_TEST_DATABASE_URL = "postgresql+psycopg://…@127.0.0.1:…"` y `uv run pytest tests/reporting/test_postgres.py` |
| Proceso nocturno de telemetría (DEV-53), **desde la raíz**: día anterior en UTC · otro día (`$env:TARGET_DATE = "2026-11-14"` antes) | `uv run --project services/api --env-file services/api/.env python scripts/nightly_export.py` |
| Tests del job runner y del proceso nocturno · contra un PostgreSQL local con la migración de `job_runs` | `uv run pytest tests/jobs` · `$env:JOBS_TEST_DATABASE_URL = "postgresql+psycopg://…@127.0.0.1:…"` y `uv run pytest tests/jobs/test_job_runner_postgres.py` |
| Tareas asíncronas (DEV-55): worker sin Docker (Windows; Redis en `127.0.0.1:6379`, p. ej. `docker compose up -d redis`) | `uv run --env-file .env celery -A app.celery_app worker --pool=solo --loglevel=INFO` |
| Tests de las tareas asíncronas · DLQ contra PostgreSQL local · E2E con el stack Docker | `uv run pytest tests/tasks` · `$env:TASKS_TEST_DATABASE_URL = "postgresql+psycopg://…@127.0.0.1:…"` · `ASYNC_E2E_API_URL`, `ASYNC_E2E_DATABASE_URL` y `ASYNC_E2E_MANAGER_TOKEN`/`OTHER`/`ADMIN`, y `uv run pytest tests/tasks/test_e2e_docker.py` |
| Regenerar `services/requirements.txt` (Docker) tras cambiar dependencias | `uv export --frozen --format requirements.txt --no-dev --no-emit-project --no-emit-package analisis-incidencias --output-file ../requirements.txt` |

Docker (desde la **raíz** del repo; detalle en `docs/docker.md`). Website `:3000`, backoffice `:3001`, API `:8000`
(solo `127.0.0.1`; no confundir con los puertos de `npm run dev`, 3001/3002):

| Acción | Comando |
| --- | --- |
| Primera vez | `Copy-Item .env.example .env` y rellenar `SECRET_KEY` |
| Levantar / en segundo plano / parar | `docker compose up` · `docker compose up -d` · `docker compose down` |
| Estado / logs / reconstruir | `docker compose ps` · `docker compose logs -f` · `docker compose up --build` |
| Tras cambiar un `package-lock.json` | `docker compose up --build --renew-anon-volumes` |
| Scripts de la API | `docker compose exec backend python -m app.seed` (también `app.seed_inventory`, `app.create_admin <email>`) |
| Compilar producción (en local, nunca en el VPS) | `$env:IMAGE_TAG = git rev-parse --short HEAD` · `docker compose -f docker-compose.prod.yml --env-file env.prod.example build` |
| Enviar imágenes al VPS | `cmd /c "docker save trackflow-interfaces:%IMAGE_TAG% trackflow-backend:%IMAGE_TAG% \| ssh -C bc-vps-248 docker load"` |
| Producción (en el VPS, `/opt/company-rubenlosada`) | `docker compose -f docker-compose.prod.yml up -d --no-build` · `… ps` · `… logs -f` |
| Acceso a producción (túnel) | `ssh -N -L 13000:127.0.0.1:3000 -L 13001:127.0.0.1:3001 -L 18000:127.0.0.1:8000 bc-vps-248` |

Modelo de predicción de ventas (**desde la raíz**; entorno uv propio, `data/pipelines/sales_forecast/`):

| Acción | Comando |
| --- | --- |
| Instalar el entorno (crea su `.venv`) | `uv sync --project data/pipelines/sales_forecast --locked` |
| Entrenar, evaluar y regenerar `data/eval/sales_forecast/` (~45 s, determinista) | `uv run --project data/pipelines/sales_forecast python scripts/train_sales_forecast.py` |
| Tests | `uv run --project data/pipelines/sales_forecast python -m pytest tests/pipelines/test_sales_forecast.py -v` |
| Evaluación formal: validación cruzada temporal, curva de aprendizaje y resultados de `data/eval/evaluation_report.md` (~20 s, determinista) | `uv run --project data/pipelines/sales_forecast python scripts/evaluate_sales_forecast.py` |
| Tests de la evaluación | `uv run --project data/pipelines/sales_forecast python -m pytest tests/pipelines/test_sales_forecast_evaluation.py -v` |
| Comprobar el lock | `uv lock --project data/pipelines/sales_forecast --check` |

RAG del Hito 7 (**desde la raíz**; entorno de `services/api`; variables en `services/api/.env`, ver `.env.example`):

| Acción | Comando |
| --- | --- |
| Levantar Qdrant | `docker compose up -d qdrant` |
| Indexar (idempotente; `--recreate` solo al cambiar de modelo de embeddings) | `uv run --project services/api --env-file services/api/.env python -m data.process.rag` |
| Recall@3 y umbral (escribe `data/eval/rag/retrieval_eval.json`) | `uv run --project services/api --env-file services/api/.env python scripts/evaluate_rag.py` |
| Tests del pipeline (sin red) | `uv run --project services/api python -m pytest tests/pipelines/test_rag.py -v` |
| Tests del endpoint (desde `services/api`) | `uv run pytest tests/test_knowledge.py` |
| Indexar dentro de Docker | `docker compose exec -w /app backend python -m data.process.rag` |

Agente de soporte con LangGraph (**desde la raíz**; mismas variables y Qdrant que el RAG):

| Acción | Comando |
| --- | --- |
| Evals offline (sin red) | `uv run --project services/api python -m pytest tests/pipelines/test_agent_evals.py -v` |
| Grabar las corridas de referencia (modelos reales) | `uv run --project services/api --env-file services/api/.env python scripts/record_agent_runs.py` |
| Medir el enrutamiento (modelo real; no a la vez que la grabación: 40 peticiones/min) | `uv run --project services/api --env-file services/api/.env python scripts/evaluate_agent_routing.py` |
| Tests del grafo, las tools, el cliente MCP y el endpoint (desde `services/api`) | `uv run pytest tests/test_agent.py tests/test_agent_tools.py tests/test_agent_mcp_client.py tests/test_agent_endpoint.py` |
| Consultar traces (desde `services/api`) | `uv run --env-file .env python -m app.agent.trace_store [trace_id]` |
| Memoria: evals offline | `uv run --project services/api python -m pytest tests/pipelines/test_agent_memory_evals.py` |
| Memoria: medir propuestas y decisiones (modelo real, ~3 min) | `uv run --project services/api --env-file services/api/.env python scripts/evaluate_agent_memory.py` |
| Memoria: grabar los ciclos completos (todo real, ~5 min) | `uv run --project services/api --env-file services/api/.env python scripts/record_agent_memory.py` |
| Memoria: tests (desde `services/api`) | `uv run pytest tests/test_agent_memory.py tests/test_agent_memory_model.py tests/test_agent_memory_policy.py tests/test_agent_memory_store.py tests/test_agent_memory_endpoint.py`; con PostgreSQL local y `MEMORY_TEST_DATABASE_URL`, `tests/test_agent_memory_postgres.py` |
| Guardrails: tests (desde `services/api`; sin red ni claves) | `uv run pytest tests/guardrails` |
| Guardrails: evals offline | `uv run --project services/api python -m pytest tests/pipelines/test_agent_guardrail_evals.py` |
| Guardrails: medir con el modelo real (~8 min; no a la vez que otra evaluación) | `uv run --project services/api --env-file services/api/.env python scripts/evaluate_agent_guardrails.py` |
| Guardrails: contadores de activaciones (desde `services/api`) | `uv run --env-file .env python -m app.agent.guardrails.summary [--since 2027-01-01] [--json]` |

Recepción de RFPs del Hito 9 (necesita API, worker y Redis en marcha; las mismas variables que el RAG):

| Acción | Comando |
| --- | --- |
| Worker, en Windows (desde `services/api`) | `uv run --env-file .env celery -A app.celery_app worker --pool=solo --loglevel=INFO` |
| Tests del grafo y los agentes (sin red; desde la raíz) | `uv run --project services/api python -m pytest tests/pipelines/test_rfp_document.py tests/pipelines/test_rfp_agents.py tests/pipelines/test_rfp_graph.py` |
| Tests de endpoints, tarea y tablas (desde `services/api`) | `uv run pytest tests/rfp`; con PostgreSQL local y la migración, `$env:RFP_TEST_DATABASE_URL = "postgresql+psycopg://…@127.0.0.1:…"` |

Servidor MCP (desde `mcps/trackflow-mcp`; Keycloak y configuración, en su README §2):

| Acción | Comando |
| --- | --- |
| Instalar | `uv sync` |
| Arrancar (la API y el proveedor OAuth, antes) | `uv run --env-file .env trackflow-mcp` |
| Tests | `uv run pytest -q` |
| API de prueba con datos temporales (desde la raíz) | `uv run --project services/api python scripts/temporary_api.py --port 8000` |

Analizador de incidencias (Python ≥ 3.11 del sistema, sin instalar nada):

| Acción | Comando |
| --- | --- |
| Ejecutar el script (desde `scripts`) | `python analyze.py incidents-trackflow.csv` |
| Tests del paquete y del script (desde la raíz) | `python -m pytest scripts/tests packages/analisis-incidencias/tests` |

## Convenciones arquitectónicas

- **Regla de ubicación** (`README.es.md` raíz): interfaz visual → `uis/`; API/segundo plano → `services/`; datos →
  `data/`; trabajo de un modelo → `agents/` (+ `skills/`/`mcps/`); código compartido por 2+ carpetas → `packages/`.
- Cada app/servicio nuevo lleva **subcarpeta + README** (y se lista en `uis/README.md`/`uis/README.es.md`).
- **Una app = un proyecto independiente.** `uis/website` y `uis/backoffice` no importan código entre sí. Si hace
  falta compartir algo, se extrae a `packages/` (decisión que requiere confirmación).
- Estructura de app Next.js (patrón del tracker): `app/` (rutas), `components/`, `lib/`, `types/`, `public/`.
  Los datos derivados del CONTEXT viven en módulos TS tipados (`lib/`), no en JSX.
- Documentación en **español**; READMEs de carpeta suelen ser bilingües (`README.md` + `README.es.md`), y los de
  apps de hitos (tracker) solo `README.md` en español.
- Componentes de servidor por defecto; `"use client"` solo donde hay estado/eventos.

## Decisiones técnicas del Hito 4

| Decisión | Motivo |
| --- | --- |
| `website` y `backoffice` en **Next.js 16 + Tailwind 4 + TS**, mismas versiones que el tracker | Es el único framework de app ya presente; “no introducir un framework alternativo”. La `landing` estática es de hito 1 y no se reutiliza como base. |
| Sin `/services` ni backend | Las dos UIs cumplen el requisito con datos derivados del CONTEXT; un backend sería artificial. |
| CTA del website → formulario existente de `uis/landing/formulario/` (URL pública documentada en `uis/landing/README.md`) | No duplicar el formulario de captación. |
| Backoffice con datos tipados en `lib/`, sin métricas en vivo | El CONTEXT no aporta métricas en tiempo real. Solo se muestran hechos documentados, etiquetados como “datos de partida”. |
| Skill en `.agents/skills/validate-delivery/` (no en `skills/`) | Ubicación exigida por el hito; `skills/` (plantilla 4Geeks) queda para skills de dominio. Mismo formato `SKILL.md`. |
| `AGENTS.md` en la raíz | Las apps Next.js ignoran su propio `AGENTS.md` generado por `next dev` (regla ya presente en el `.gitignore` del tracker); el de la raíz es el protocolo del repo. |
| Fichero de contexto = `CONTEXT.es.md` | `CONTEXT.md` no existe. Se referencia el real; no se crea duplicado. |
| Script `typecheck` añadido en apps nuevas | Permite el flujo lint → typecheck → build definido en `AGENTS.md` (patrón ya usado en `packages/shared`). |

## Decisiones técnicas del directorio de proveedores (`services/api/`)

| Decisión | Motivo |
| --- | --- |
| **TinyDB** (JSON en disco), sin PostgreSQL/ORM/Docker | Requisito deliberado del ejercicio; excepción aprobada a `docs/ARCHITECTURE_PROPOSAL.md`. |
| **uv** con `pyproject.toml` + `uv.lock` propios del servicio | Un solo gestor de dependencias Python, igual que cada app JS tiene su lockfile. |
| Paquete `app/` (no ficheros sueltos) | `uv run seed` necesita un script de `[project.scripts]`, que exige un paquete instalable. |
| Enums (`StrEnum`) con los valores exactos de `CONTEXT-directorio.md` | Valores no válidos → 422 antes de llegar a TinyDB. |
| Tarifa `strict` (`> 0`, finita) | En modo laxo Pydantic convertía `true` en `1.0`. |
| `updated_at` solo lo pone el servidor (UTC) y solo cambia con la tarifa | El CONTEXT lo define como “última actualización de tarifa”. |
| Email con regex básica | Decisión del desarrollador: sin `email-validator`. |
| Base en `services/api/db/suppliers.json` (ignorada), `SUPPLIERS_DB_PATH` para cambiarla | Datos locales fuera de git; tests aislados en ficheros temporales. |
| TinyDB se abre/cierra en cada uso + `threading.Lock` | TinyDB no es thread-safe y FastAPI usa un pool de hilos; sin candado el JSON se corrompe (comprobado). El candado no cubre otros procesos (seeder). |
| Respuestas `application/json; charset=utf-8` (`default_response_class`) | Sin `charset`, PowerShell 5.1 decodifica como ISO-8859-1 y rompe los acentos. |
| API sin prefijo `/api/v1` (`/suppliers`) | Rutas exactas del briefing del directorio; el versionado de la propuesta queda para cuando crezca. |
| `POST` 201, `DELETE` 204, filtros como enums (422 si no existen) | Convenciones HTTP de FastAPI; un filtro con un país/categoría inexistente es un error del cliente. |
| CORS por `CORS_ALLOWED_ORIGINS` (por defecto el backoffice `:3002`) | Patrón de `docs/ARCHITECTURE_PROPOSAL.md` §11.4, con orígenes explícitos. |
| Backoffice → API desde el navegador (componentes cliente) con `NEXT_PUBLIC_API_BASE_URL` | Filtros sin recarga contra la API real; patrón del tracker. Requiere CORS. La variable se incrusta en `next build`. |
| Sin la variable, `lib/http.ts` no lanza al importar: error en la UI | Un `throw` en módulo rompería `next build` en el servidor de producción (sin `.env.local`). |
| Backoffice: tests E2E fuera del repo (Edge + playwright-core en el scratchpad) | Sin runner de tests JS en el repo (no acordado); mismo método que el Hito 4. |
| Seeder `app/seed.py` → `[project.scripts] seed = "app.seed:main"` | Requisito `uv run seed`. Clave natural `(name casefold, country)`; no modifica existentes; valida con `SupplierCreate`; `stdout` en UTF-8 (en tuberías Windows usa cp1252). |

## Decisiones técnicas de la autenticación (AUTH-01)

Contexto: ticket AUTH-01. Documentación: `docs/autenticacion.md`. Rama `feature/auth-api` (2026-09-29).

| Decisión | Motivo |
| --- | --- |
| `User` y `Profile` solo en TinyDB (`db/auth.json`, `AUTH_DB_PATH`); `id` UUID = `sub` del JWT = `user_uuid` | Requisito del ticket; en el repo no hay Supabase/PostgreSQL. UUID: no enumerable, a diferencia del `doc_id` de proveedores. |
| JWT HS256 (`python-jose`), `sub` + `iat` + `exp`, `algorithms=["HS256"]` fijo, `require_sub`/`require_exp` | Firma y caducidad obligatorias; evita `alg: none` y la confusión de algoritmos. |
| `SECRET_KEY` obligatoria (≥ 32 caracteres, distinta de `change-me`), comprobada en el `lifespan` | La API no arranca con una clave insegura. Sin `pydantic-settings`: el repo lee `os.environ`, y se lee en cada uso para que los tests la cambien. |
| `.env` cargado con `uv run --env-file .env` | uv lo admite de serie; sin añadir `python-dotenv`. |
| bcrypt vía `libpass` (`passlib.context.CryptContext`), contraseña de 8 caracteres a 72 bytes | Dependencia pedida por el ticket; límite real de bcrypt 5. |
| `POST /users` con `extra: forbid`: siempre `role=user`; primer admin con `uv run create-admin` | Registro público sin escalada de privilegios. |
| Permisos explícitos en `routes/users.py`; se comprueban **antes** que la existencia | 403 frente a 404 sin revelar qué ids existen. |
| Login con el mismo 401 para email inexistente y contraseña mala, con verificación bcrypt de relleno; inactivo → 403 solo con la contraseña correcta | No revelar qué emails están registrados. |
| `get_current_user` relee el usuario en cada petición | Borrar o desactivar un usuario invalida sus tokens al momento. |
| `POST /auth/login` (JSON) + `POST /auth/token` (formulario OAuth2, `tokenUrl`) | El ticket pide `email`/`password`; el botón Authorize de Swagger necesita el formulario OAuth2. |
| Rutas existentes protegidas con `dependencies=[...]` en su `APIRouter` | Cambio mínimo; los endpoints y sus contratos no cambian. |
| Candado propio para la base de usuarios; los servicios abren y cierran la base en cada operación | Evita el bloqueo mutuo con el candado de proveedores, que retiene su dependencia con `yield`. |
| CORS: `Authorization` y `PUT`, sin `allow_credentials` | Bearer sin cookies. |
| Backoffice: `/login` propio, grupo `app/(panel)/` con `AuthGate`, token en `sessionStorage`, `next` saneado | Login cuidado en lugar del popup (decisión del desarrollador); sin cookies (ticket); sin redirecciones abiertas. **AUTH-02 cambia el almacenamiento a `localStorage`** (ver abajo). |
| `/login` dinámica (`searchParams` en el servidor) | Leer `next`/`motivo` sin `useSearchParams` + `Suspense`, que dejaría el formulario fuera del HTML prerenderizado. |
| Commits `Autenticación JWT — …`, sin entrada en `docs/hitos.md` | Práctica sin hito (convención del desarrollador). |

## Decisiones técnicas de los flujos de autenticación del frontend (AUTH-02)

Contexto: ticket AUTH-02. Rama `feature/auth-frontend` (2026-10-01). Documentación: `docs/autenticacion.md`
(sección «Backoffice (AUTH-02)»). Solo `uis/backoffice` y `services/api`; `website` y `landing` sin cambios.

| Decisión | Motivo |
| --- | --- |
| Token en **`localStorage`** (misma clave `trackflow.backoffice.token`), leído solo en efectos/eventos | Requisito del ticket (D1). Sin lecturas en el render del servidor → sin problemas de hidratación. |
| Sin middleware de Next.js ni cookies | El middleware corre en el servidor y no ve `localStorage`; la API valida el token. |
| `lib/http.ts`: peticiones autenticadas por defecto, `{ auth: false }` en login y registro; un 401 autenticado cierra la sesión **aunque no hubiera token** | Un solo punto para el Bearer y el 401; el 401 de credenciales no expulsa a nadie; sin estado autenticado falso. |
| Sincronización entre pestañas con el evento `storage` | Con `localStorage` la sesión es compartida: logout/login en una pestaña se refleja en las demás. |
| `AuthGate` comprueba que el token sigue guardado en cada cambio de ruta y al volver a la pestaña | El evento `storage` no avisa a la propia pestaña: sin esto, un token borrado dejaba el panel visible en páginas sin llamadas a la API (reproducido). |
| Registro en `/register` (pública) y perfil en `/account/profile` (dentro de `(panel)`) | Rutas del ticket; el grupo protege el perfil sin código extra. |
| **`REGISTRATION_CODE` en la API** (opcional; ≥ 12 caracteres o la API no arranca; `hmac.compare_digest` en bytes; se comprueba antes que el email → 403, nunca 409) | **Mejora adicional, fuera del enunciado del ticket** (D2): evitar registros aleatorios en la demo pública. Validarlo en el cliente no protegería nada. Sin la variable, registro abierto como pide el ticket (local y tests). |
| `lib/authErrors.ts`: traducción de los mensajes reales de la API solo en los formularios de cuenta; lo desconocido se muestra tal cual | D4. Tabla hecha a partir de las respuestas reales de la API; proveedores no cambia. |
| `AuthShell` extraído de `LoginScreen` | Login y registro comparten layout, campo de contraseña e iconos sin duplicar. |
| Foco tras error con un efecto posterior al render | Durante el envío los inputs están `disabled` y no aceptan foco (fallo heredado de AUTH-01 en el login, corregido). |
| Perfil: se envían siempre `name`, `phone` y `address` (vacío → `null`) | `PUT /profiles/me` exige al menos un campo y `null` borra el dato. Email y rol de solo lectura. |
| Commit `Autenticación JWT — …`, sin `docs/hitos.md` | Práctica sin hito (D6). |

## Decisiones técnicas de la recuperación y el cambio de contraseña (AUTH-03)

Contexto: ticket AUTH-03. Rama `feature/password-reset` (2026-10-01/02). Documentación: `docs/autenticacion.md`
(sección «Recuperación y cambio de contraseña (AUTH-03)»). Solo `services/api` y `uis/backoffice`.

| Decisión | Motivo |
| --- | --- |
| Tabla `password_reset_tokens` en `db/auth.json` (sin migraciones: TinyDB) con `token_hash` SHA-256, `expires_at`, `used_at` | Estado en servidor para invalidar el enlace (un JWT con `exp` no basta). SHA-256 basta para 256 bits aleatorios y permite buscar. |
| Token opaco `secrets.token_urlsafe(32)`; 30 min (`RESET_TOKEN_EXPIRE_MINUTES`, 15–60); el último enlace anula los anteriores | Requisitos del ticket; la API no arranca fuera de rango. |
| Uso atómico bajo `_auth_lock` (comprobar + `used_at` + contraseña); bcrypt antes, fuera del candado; filtro previo a bcrypt | Un solo uso con peticiones simultáneas (un solo worker); un token inventado no gasta CPU. |
| `forgot-password`: siempre 200 con el mismo cuerpo; email en `BackgroundTasks`; 1 enlace por usuario cada 60 s; inactivos sin enlace | No enumerar usuarios (tampoco por tiempo); sin bombardeo de emails. |
| Resend con `urllib` (sin dependencia), `EmailSender` + `get_email_sender` (tests con emisor falso), `DisabledSender` sin clave, `deliver` que nunca lanza | Un solo `POST`; ningún test envía emails; un fallo del proveedor no cambia la respuesta. Logs sin token, enlace, clave ni destinatario. |
| `MAIL_FROM` validado (`dir@dominio.tld` o `Nombre <dir@dominio.tld>`, sin `=`/comillas en el nombre) | Hallazgos reales: sin comillas `uv run --env-file` descarta la línea y las siguientes; con la línea duplicada Resend aceptaba el nombre «MAIL_FROM=TrackFlow». |
| Dominio `rubenlosada.com` verificado en Resend (`send` MX/TXT, `resend._domainkey` TXT en Cloudflare); remitente `no-reply@`; clave de solo envío | Sin dominio, Resend solo entrega al titular. No toca el correo de Hostinger. |
| `User.password_changed_at` (opcional, solo tras el primer cambio) + `get_current_user` rechaza `iat < floor(password_changed_at)` | Reset y cambio cierran todas las sesiones (D2). `change-password` devuelve un token nuevo. |
| `change-password`: 400 (no 401) con la actual incorrecta | El backoffice cierra la sesión ante un 401. |
| `PUT /users/{id}` sin `password` (422) y cambio de email solo con `current_password` (anula enlaces pendientes) | D1 y D7: con un token robado no se puede cambiar la contraseña ni el email (cadena email → enlace → cuenta robada). |
| Backoffice: `/forgot-password` (mensaje fijo en el frontend), `/reset-password` (dinámica, `referrer: no-referrer`, `router.replace`), `/account/change-password` en `(panel)` | Reutiliza `AuthShell`, `http.ts`, `AuthGate`; `lib/authRules.ts` comparte las reglas con el registro. |
| `AuthProvider.changePassword` guarda el token y reprograma la caducidad (`tokenVersion`) | Sin ello la sesión se cerraba al caducar el token antiguo (verificado con mutación y tokens de 1 minuto). |
| Pruebas E2E con una copia aislada del backoffice (`:3003`, `npm ci` propio: Turbopack rechaza un `node_modules` enlazado fuera de la raíz) y API en `:8011` con TinyDB temporal | El desarrollador tenía `next dev` en `:3002` y su API en `:8000`. Next.js 16 aísla `next dev` en `.next/dev`, así que el `npm run build` del repo no lo rompe. |
| Commit `Autenticación JWT — … (AUTH-03)`, sin `docs/hitos.md` | Práctica sin hito. |

## Decisiones técnicas del analizador de incidencias

Contexto: `CONTEXT-incidencias.es.md`. Documentación: `docs/analizador-incidencias.md`. Se construyó en el repositorio
`analizador-incidencias` y se integró aquí (2026-09-28).

| Decisión | Motivo |
| --- | --- |
| Python estándar, sin pandas; lógica en `packages/analisis-incidencias` | Conteos simples sobre 100 filas; un solo código para el script y la API. El script la importa desde `src/` (sin instalar); la API, como dependencia editable con `uv`. |
| Validación: 8 reglas del CONTEXT + 5 complementarias (ID `TRF-` + 6 dígitos, fecha real `YYYY-MM-DD`, `customer_type`, `status`, número de columnas) | Las complementarias cubren campos obligatorios del CONTEXT sin alterar los valores esperados. |
| Criterios: un inválido cuenta una vez y aparece en cada regla; con país inválido solo se comprueba que el transportista exista; solo se recortan espacios (`closed` es inválido); puntuación en OPEN/DISCARDED válida pero fuera del índice | Contrato fijado con los valores esperados del CONTEXT. |
| Salida en español; pregunta `¿Deseas exportar los resultados a CSV? [s / n]` (`s/sí/si/y/n/no`, repite ante otra respuesta, EOF/Ctrl+C sin exportar) | Decisión del equipo. |
| `results.csv`: una fila por métrica (`seccion,metrica,valor,porcentaje`), UTF-8 con BOM; mismos bytes en script y API (`generar_csv_bytes`) | Petición de Valentina Cruz; Excel respeta los acentos. |
| Endpoints en la API existente: `POST /api/incidents/analyze` (multipart, `file`) y `GET /api/incidents/results/export` | Los exige el ejercicio (con prefijo `/api`, a diferencia de `/suppliers`); sin app FastAPI aparte. |
| Errores JSON `{"detail"}`: 400 sin fichero, 404 export sin análisis, 413 > 5 MB, 415 no `.csv`, 422 no procesable, 500 genérico | El 500 se captura **solo en el router de incidencias** (D4): un manejador global cambiaría proveedores. *(Sustituido por la gestión de errores común: ver su sección.)* |
| Logger `trackflow` a INFO con handler propio en `app/main.py` | La línea de resumen por análisis sale en uvicorn sin tocar el logger raíz. |
| Último análisis en memoria (`app.state.ultimo_analisis`); un análisis fallido no lo sustituye | Sin base de datos. Exige **un solo worker** en producción. |
| La respuesta incluye `reglas` (etiquetas) | El frontend no duplica las etiquetas. |
| CORS con `expose_headers=["Content-Disposition"]` (D5) | Sin ella, el navegador no puede leer el nombre del fichero de la descarga. |
| Backoffice: `fetchApi` en `lib/http.ts` + `lib/incidencias.ts`; sin proxy `rewrites` | `request` fuerza JSON y rompe `FormData`/blob; `fetchApi` comparte URL base y errores con proveedores. |
| Página `/incidencias`: resumen → categoría → estado → satisfacción → inválidos → desgloses → temporal → cruces; es-ES; barras `blue-700`; aviso de inválidos en ámbar con icono y texto | Diseño acordado; reutiliza `StatCard`, `PageSection` y `NavLink`. |
| Privacidad: `customer_email` nunca en consola, JSON, exportación, página ni logs; inválidos por línea e `incident_id` | Requisito del CONTEXT; cubierto por tests. |
| Pruebas en navegador fuera del repo (D3); capturas manuales del desarrollador (D2) | Convenciones de `AGENTS.md`. |
| Práctica sin número de hito (D6): commits `Analizador de incidencias — …`; no va a `docs/hitos.md` ni a `lib/data/milestones.ts` | Decisión del desarrollador, igual que proveedores. |

## Decisiones técnicas del gestor de incidencias

Contexto: `CONTEXT-gestor-incidencias.es.md`. Documentación: `docs/gestor-incidencias.md`. Rama
`feature/gestor-incidencias` (2026-10-04), por fases con parada y confirmación.

| Decisión | Motivo |
| --- | --- |
| Valores, validación, transiciones y mapeos en `packages/analisis-incidencias/src/analisis_incidencias/gestor.py` (solo stdlib); **no** en `packages/shared` | Los consumen el seed y la API; `packages/shared` es TypeScript y área protegida. Los enums de Pydantic se construyen desde ese módulo. |
| Tabla TinyDB `incidents` en `db/incidents.json` (`INCIDENTS_DB_PATH`), candado propio; sin migraciones | Patrón de proveedores y usuarios. TinyDB no impone restricciones: toda escritura (alta, seed y cambio de estado) pasa por `IncidentRecord`. |
| `description` **obligatoria** en el alta, igual que `title`, `category`, `origin` y `branch` | Decisión expresa del desarrollador. Máximos: 120 (CONTEXT) y 2.000 caracteres (límite técnico). |
| `id` = `doc_id` de TinyDB; el `incident_id` del CSV se guarda como `source_id` interno y la API no lo devuelve | El CONTEXT dice que no se almacena, pero sin él el seed no puede ser idempotente: `title + created_at` solo da 88 claves para 95 filas. Aprobado por el desarrollador. |
| Router nuevo `routes/incident_manager.py` con el mismo prefijo `/api/incidents` que el analizador; `/summary` declarada antes de `/{incident_id}` | Rutas exactas del enunciado sin tocar el analizador. |
| **400** en datos no válidos solo en ese router, con una clase de ruta propia (`IncidentRoute`); `detail` = lista de `{field, loc, msg}` en español, sin el valor recibido | Lo pide el enunciado. Un manejador global cambiaría el 422 de proveedores y autenticación. `lib/http.ts` ya entiende ese formato. |
| 500 genérico capturado en el router **y** manejador global de `Exception` en `main.py` | El global lo pide el enunciado, pero Starlette lo ejecuta fuera de CORS (el navegador vería un fallo de red); por eso el gestor lo captura además dentro del router. |
| Transición no permitida → 400 en el campo `status` con el motivo; comprobar y escribir bajo el mismo candado | Enunciado; dos peticiones simultáneas no aplican dos transiciones desde el mismo estado. |
| Seed en `scripts/seed_incidents.py`, ejecutado con `uv run --project services/api python …`; sus tests en `services/api/tests` | Ubicación exigida por el enunciado; el Python del sistema no tiene TinyDB. |
| Backoffice: `/gestor-incidencias` (resumen + listado) y `/gestor-incidencias/nueva` (formulario); `/incidencias` sigue siendo el analizador | No romper una ruta ya entregada. |
| Filtro adicional por categoría en el listado | El CONTEXT pide filtrar con facilidad `lost_parcel` y `carrier_issue`. |
| Cambio de estado optimista con vuelta atrás; resumen con petición y error propios | Requisitos del enunciado: rollback tras fallo y que un fallo del resumen no rompa el resto. |
| Etiquetas de sede literales del CONTEXT; las de categoría, origen y estado, traducción propia | El CONTEXT solo fija las de sede. Sin soporte bilingüe (no existe en el backoffice). |
| Commits `Gestor de incidencias — …`, sin `docs/hitos.md` | Práctica sin hito, aunque sienta bases del Hito 5 (indicación del desarrollador). |

## Decisiones técnicas de la gestión de errores

Rama `feature/error-handling-audit` (2026-10-04), por fases con parada y confirmación. Resumen para quien usa la API en
`services/api/README.md` («Gestión de errores»). **Sustituye** a lo que las tablas anteriores dicen sobre el 500 (antes
solo se capturaba dentro de los routers de incidencias) y sobre no tener un manejador común de validación.

| Decisión | Motivo |
| --- | --- |
| `UnexpectedErrorMiddleware` (ASGI puro, `app/errors.py`) registrado **antes** que `CORSMiddleware` | El último middleware añadido es el más externo: así el 500 genérico lleva cabeceras CORS en todas las rutas. Fuera de CORS el navegador lo ve como fallo de red y el backoffice decía «API apagada». |
| El `exception_handler(Exception)` y los `except Exception` de los routers de incidencias se mantienen | Último recurso (fallo en el propio CORS) y código con tests; son inocuos. |
| Manejador común de `RequestValidationError`: 422 con `type`, `loc` y `msg`, sin `input` ni `ctx` | El 422 por defecto devuelve el valor recibido: la contraseña en login, registro y cambio de contraseña. No cambia el código ni los campos que lee `lib/http.ts`. El gestor sigue con su 400 propio (lo captura antes su `IncidentRoute`). |
| `StorageError` en `app/database.py`, con una sola apertura (`_open_db`) para las tres bases | TinyDB lee al usar la tabla, no al abrir: se vigila también el bloque que usa la base. Solo `OSError`, `JSONDecodeError` y `UnicodeDecodeError`; el resto de errores pasa intacto. El mensaje lleva ruta y motivo, nunca el contenido. |
| `log_unexpected`: de un `ValidationError` de Pydantic solo modelo, campo, tipo y línea del código propio | Su texto incluye el documento (email, hash de la contraseña). El resto de errores conserva la traza completa. |
| Línea `La API no puede arrancar: …` antes de relanzar `ConfigError` | Starlette imprime igualmente la traza del arranque fallido; cambiarlo rompería los tests que esperan `ConfigError`. |
| Backoffice: tiempo máximo de 20 s con `AbortController` propio (no `AbortSignal.any`) | Compatibilidad con navegadores sin `AbortSignal.any`; el aviso de quien llama sigue cancelando también la lectura del cuerpo. |
| Mensajes con detalle técnico (variable de entorno, URL de la API) solo si `NODE_ENV !== "production"` | El aviso sigue ayudando en desarrollo sin exponer configuración en la demo pública. |
| `apiErrorMessage(error, acción)` en `lib/http.ts`; `incidentErrorMessage` del gestor no se toca | Un solo traductor para proveedores, analizador, perfil y sesión; el del gestor ya era correcto y tiene pruebas propias. |
| Validación: los mensajes propios de la API (`Value error, …` y los del gestor) se respetan; los de Pydantic se traducen y, si no se conocen, «Valor no válido.» | Nunca se muestra un mensaje técnico en inglés. |
| `app/error.tsx`, `app/(panel)/error.tsx`, `app/global-error.tsx`, `app/not-found.tsx` y `ErrorPanel` (enlace `<a href="/">`, no `<Link>`) | Salida ante un fallo de render; el del panel conserva el menú lateral. Tras un fallo conviene recargar la aplicación entera. |
| Scripts: `StorageError` → stderr y código 1; `create-admin` captura `InvalidInput` (subclase de `ValueError`) en lugar de `ValueError` | `JSONDecodeError` es un `ValueError`: antes una base corrupta se presentaba como error de validación. |
| `scripts/analyze.py`: `except Exception` final que solo muestra el tipo de error | Límite de una CLI para personal no técnico; el mensaje podría arrastrar datos de una fila. Con 0 registros válidos sigue terminando con 0 (decisión del desarrollador). |
| Apps de hitos anteriores (tracker, landing, script-automatizacion) sin tocar | Áreas protegidas; quedan en «Trabajo pendiente» de `progress.md`. |
| Un solo commit `Gestión de errores — …`, sin `docs/hitos.md` | Práctica sin hito; indicación expresa del desarrollador para esta práctica. |

## Decisiones técnicas de las pruebas unitarias (AUTH-088, API-042, FE-019)

Rama `feature/auth-088-tests` (2026-10-19/20), por fases; detalle, casos y cifras en `TESTING.md`.

| Decisión | Motivo |
| --- | --- |
| Suites nuevas en `services/api/tests/auth/` y `tests/backoffice/` (paquetes con `__init__.py`), **un módulo por endpoint**; `test_auth.py` y `test_password_reset.py` no se tocan | Enunciado del ticket; sin `__init__.py` el `conftest.py` de cada carpeta chocaría con el de `tests/`. Los tests HTTP existentes siguen siendo la red de regresión. |
| Unitarias: se llama a la función del router o del servicio con dependencias reales (bcrypt, JWT, TinyDB temporal); `TestClient` solo para el cableado `Depends` de una ruta | Probar decisiones de negocio, no FastAPI ni la serialización. Los espías envuelven la función real (solo cuentan llamadas). |
| Reloj: fixture `clock` con `monkeypatch` de `datetime` en `app.security`, `app.services.users`, `app.services.password_reset` y `jose.jwt` (metaclase para que `isinstance` siga funcionando); `tests/auth/test_fixtures.py` vigila que el parche siga valiendo | Sin dependencia nueva (`freezegun`/`time-machine` descartados por el desarrollador). Depende de un detalle interno de python-jose. |
| `pytest-cov` en el grupo `dev`, `[tool.coverage.run] source = ["app"]`; `.coverage` y `htmlcov/` ignorados | Medición exigida por el ticket; `--cov` sin módulo mide solo la API. |
| Jest 30 solo en `uis/backoffice`, sin jsdom (`localStorage` simulado en `lib/session.test.ts`); `coverage/**` ignorado por ESLint | Dependencias mínimas aprobadas; `tsc` también revisa los tests. |
| D-1: `UserCreate.password` con `StringConstraints(strip_whitespace=False)` | El registro recortaba la contraseña (heredaba `str_strip_whitespace` de `ProfileFields`) y el login no. |
| D-2: `decode_access_token` rechaza `int(exp) <= ahora` | python-jose aceptaba el token durante el segundo exacto de `exp` (RFC 7519 §4.1.4). `int()` como jose, para que un `exp` en texto no dé 500. |
| Pruebas de mutación manuales (cambiar el código, ver fallar el test, restaurar) en cada fase | Un test que nunca ha fallado no demuestra nada; detectó un falso positivo propio en la infraestructura. |
| Commits `Pruebas de autenticación — …` (escalonados), sin `docs/hitos.md` | Práctica sin hito. |

## Decisiones técnicas del Hito 5 — Gestión de inventario backend

Contexto: `CONTEXT-gestor-inventario.es.md` (ticket TRK-0341). Documentación: `docs/inventario.md`. Rama
`feature/inventory-orm` (2026-10-31), sin paradas intermedias por indicación del desarrollador.

| Decisión | Motivo |
| --- | --- |
| Integrado en `services/api/app/` y no en la estructura literal del briefing (`services/main.py`, `routers/`…) | La API ya existe con su autenticación; una segunda app FastAPI es un cambio de arquitectura (`AGENTS.md`). Equivalencias en `docs/inventario.md` |
| `inventory_models.py` / `inventory_schemas.py` / `routes/inventory.py` / `services/inventory.py` | `app/models.py` ya es el de proveedores; patrón `auth_models.py`/`incident_models.py`; la carpeta de routers es `routes/` |
| SQLModel con SQLite por defecto (`db/inventory.db`) y `DATABASE_URL` para PostgreSQL/Supabase | El briefing pide SQLModel y Supabase; la contraseña es un secreto que solo pone el desarrollador en su `.env` |
| Supabase vía *Session pooler* (`postgresql+psycopg://…:5432/postgres?sslmode=require`), `psycopg[binary]`, `connect_timeout` 10 s, RLS activado a mano en las tres tablas | La conexión directa es solo IPv6; el *Transaction pooler* no admite *prepared statements*; una base caída no cuelga peticiones; las tablas creadas por SQL no llevan RLS. Guía en `docs/inventario.md` |
| Motor creado al primer uso (`get_engine`), `create_all` sin Alembic; se sustituye si cambia `DATABASE_URL` | Si la base falla, solo falla el inventario (500 genérico); los tests usan una base SQLite por test. `TestClient` sin `with` no ejecuta el `lifespan` |
| SQLite: `check_same_thread=False` + `PRAGMA foreign_keys=ON` en cada conexión | Pool de hilos de FastAPI; SQLite no comprueba las FK por defecto |
| `current_stock` = stock del almacén del SKU + `stock_by_warehouse` `{LA, ZGZ}`; listado con desglose, nunca total | Regla 6 y nota de evaluación «por almacén, no agregado». Los movimientos llevan su propio `warehouse` (opcional; por defecto el del SKU) |
| Salida: comprobar y escribir bajo `threading.Lock` + `SELECT … FOR UPDATE` del SKU | Dos salidas simultáneas no gastan el mismo stock (test con 10 hilos). El candado cubre un solo worker |
| Mensaje de stock insuficiente literal en inglés; el resto, en español | El briefing fija el texto; convención del repo para los demás |
| `tracking_number` validado en `StockExitCreate` (`validate_default`) → 422 en el campo; vacío = nulo | «Error de validación» del briefing; también cuando el campo no se envía |
| `user_uuid` = `sub` del JWT; `id`/`created_at`/`user_uuid` del cuerpo se ignoran | Regla 4 sin modelo `User` en SQL; nadie firma movimientos por otro |
| Código `sku` único sin distinguir mayúsculas → 409 (comprobación + índice único) | El mensaje de la regla 2 identifica el SKU por su código |
| `created_at` `DateTime(timezone=True)`; los schemas devuelven siempre UTC | SQLite pierde la zona horaria al leer |
| `quantity` entero estricto > 0 y ≤ 2.147.483.647 | Rechaza `"5"`, `5.0` y `true`; cabe en `INTEGER` de PostgreSQL |
| Seed `uv run seed-inventory [email]`: firmado por un usuario existente (primer admin activo por defecto); SKUs por código; movimientos solo si no hay ninguno | Regla 4 (UUIDs reales de TinyDB) e idempotencia sin duplicar movimientos |
| `.env.example` con `# DATABASE_URL="…"` comentada | Autorizado por el desarrollador (2026-11-01); comentada = SQLite local |
| Hito con número: commits `Hito 5 — …` escalonados, entrada en `docs/hitos.md` y en `lib/data/milestones.ts` (`in-progress`; `delivered` tras fusionar las PR #18 y #19); iniciativa «API de inventario unificada» como `foundation` | El briefing es el Hito 5; convención de hitos (memoria del desarrollador) |

## Decisiones técnicas del Hito 5 — Interfaz de inventario (backoffice)

Rama `feature/inventory-backoffice` (2026-11-01). Documentación: `uis/backoffice/README.md` («Qué muestran las rutas
`/inventory/…`») y `docs/inventario.md` («Interfaz en el backoffice»).

| Decisión | Motivo |
| --- | --- |
| Rutas `app/(panel)/inventory/{products,orders,orders/inbound,orders/outbound}`; `/inventory` redirige a products | Rutas del prompt sin el prefijo `/backoffice` (es la raíz de la app); el grupo `(panel)` ya las protege con `AuthGate` |
| `lib/inventory.ts` único punto de llamada, sobre `lib/http.ts` (nueva opción `baseUrl` en `ApiOptions` y `http.get`) | Reutiliza Bearer, 401 → logout, tiempo máximo y errores; ningún componente llama a `fetch` |
| `NEXT_PUBLIC_INVENTORY_API_URL` con respaldo en `NEXT_PUBLIC_API_BASE_URL` | La pide el prompt; hoy es la misma API y el token solo vale en ella. Solo URL: nunca secretos |
| Guards de forma en las respuestas (`isProduct`, `isStockEntry`, `isStockExit`, `isMovement`) | «Respuestas inesperadas» del prompt sin `any` ni `as`; un 200 raro da un mensaje legible |
| Umbrales de presentación `STOCK_THRESHOLDS` (crítico ≤ 10, bajo ≤ 30; agotado ≤ 0) | El CONTEXT no define mínimos; elegidos con los datos semilla y documentados como no oficiales |
| Stock reactivo con `GET /inventory/products/{id}` (`useProductStock`): `AbortController` + resultado ligado a `skuId` y versión | Endpoint real; evita mostrar el stock anterior y que una respuesta antigua pise la nueva |
| Bloqueo de envío solo con dato fiable; el 400 de la regla 2 se traduce (regex del mensaje literal) y va a `quantity` | La API es la autoridad; el texto del briefing está en inglés y la UI nunca muestra inglés técnico |
| Movimientos sin `warehouse` en el cuerpo (almacén del SKU) | Es lo que hace la API por defecto y lo que muestra el formulario; `current_stock` es el de ese almacén |
| Selector «nombre · SKU · almacén»; preselección por `?sku_id=` leída en el servidor (`searchParams`) | El mismo nombre existe en LA y ZGZ; patrón de `/login`; un id inexistente se avisa y se ignora |
| Historial con filtros de la API (`warehouse`, `sku_id`), clave `movement_type-id`, «Tú» con `useAuth` | Entradas y salidas tienen numeración propia; sin endpoint de usuarios para cualquier rol |
| Tablas: `relative` + región enfocable en el historial | Hallazgos reales: `sr-only` ensanchaba la página en móvil; axe `scrollable-region-focusable` |
| `Badge` con tono `red` | Stock crítico/agotado; sin tocar los tonos existentes |
| Pruebas en navegador fuera del repo con una API de prueba (`:8021`, bases temporales) y backoffice en `:3003` | Convención del repo; no tocar el `.env` ni Supabase del desarrollador |

## Decisiones técnicas de la contenedorización (Docker)

Ticket «Contenedorización del monorepo» (infra-40). Rama `feature/infra-40-docker-monorepo` (2026-11-02), por fases
con parada y «CONTINÚA» (fases 7–13 seguidas por indicación del desarrollador). Guía: `docs/docker.md`.

| Decisión | Motivo |
| --- | --- |
| Ficheros en `uis/`, `services/` y la raíz (no en `infra/`) | Estructura pedida por el ticket |
| Dos contenedores: `interfaces` (website + backoffice, `next` ×2) y `backend` (API), red con nombre propio | Ticket. Website **3000** y backoffice **3001** dentro y fuera del contenedor; los scripts de `npm` (3001/3002) no se tocan: `start.sh` llama a `next` con `--port` |
| `node:24.19.0-alpine3.24` + `tini` + `start.sh` POSIX (prefijo de logs, reenvío de SIGTERM/SIGINT, si una app cae se para la otra y sale con error) | Misma versión de Node que el equipo; lockfiles con binarios musl. Señales y caídas probadas (143/130/137) |
| `npm ci` por app con su lockfile; prod: `next build` + `npm ci --omit=dev` + `next start` (sin `output: "standalone"`) | Sin tocar las apps; `next start` lee `next.config.ts` sin TypeScript. Imagen ≈ 1,1 GB; standalone la reduciría pero cambia `next.config.ts` |
| `NEXT_PUBLIC_API_BASE_URL` como build-arg obligatorio en prod (`http://localhost:18000`, túnel) | Next.js la incrusta al compilar; el navegador no resuelve `backend` |
| Dev: **webpack con sondeo** (`NEXT_DEV_BUNDLER=webpack`, `WATCHPACK_POLLING=true`) por defecto | Docker Desktop en Windows no propaga eventos de ficheros: Turbopack no veía los cambios (comprobado). `NEXT_DEV_BUNDLER=turbopack` en Linux/macOS |
| `python:3.13.18-slim-trixie` + uv 0.12.19; `requirements.txt` **generado con `uv export` desde `uv.lock`**, con hashes (`--require-hashes`) | El ticket pide `uv pip install -r requirements.txt`; el lock sigue siendo la fuente de verdad. Hay que regenerarlo al cambiar dependencias |
| La API **no se instala**: se ejecuta desde el código con `PYTHONPATH` (`/app/services/api` + `packages/analisis-incidencias/src`), contexto adicional `packages` | Las bases se buscan con `Path(__file__)…/db`: instalada, irían a `site-packages`. Así se aplica `services/.dockerignore` |
| Usuarios sin privilegios (`node`, `trackflow` uid 1000); uvicorn dev con `--reload-dir app` (StatReload, por sondeo) | La recarga funciona en Windows sin configurar nada; no vigila `.venv` ni `db/` |
| Un `.env` en la raíz; secretos solo al `backend` (`env_file`); CORS, `FRONTEND_BASE_URL` y `NEXT_PUBLIC_API_BASE_URL` calculados en Compose a partir de los puertos | Cambiar un puerto no rompe CORS. `.gitignore` raíz: `.env`, `.env.*`, `!.env.example`. Plantilla de producción `env.prod.example` (sin punto inicial: AGENTS.md solo admite versionar `.env.example`) |
| Puertos solo en `127.0.0.1` (dev y prod) | Docker Desktop publicaba en todas las interfaces; en el VPS Docker se salta `ufw` |
| Dev: datos de `services/api/db` del host (bind mount) | Mismos datos que sin Docker. No usar a la vez `uv run uvicorn` en :8000 |
| Prod: `restart: unless-stopped`, healthchecks, `mem_limit` (512/256 MB), logs rotados, `cap_drop: ALL`, `no-new-privileges`, API `read_only` + `tmpfs /tmp`, volumen `trackflow-api-data`, `pull_policy: never`, `IMAGE_TAG` obligatoria | VPS de 1 GB compartido; reinicio tras caída probado (`kill -9` del proceso en el host) |
| Imágenes compiladas en el equipo y enviadas con `cmd /c "docker save … \| ssh -C … docker load"` | El VPS tiene ~1 GB de RAM; las tuberías de PowerShell 5.1 no son binarias, las de `cmd` sí (probado) |
| VPS `bc-vps-248` (4Geeks): Docker CE 29.9 + Compose 5.6 del repositorio oficial; despliegue en `/opt/company-rubenlosada`, `.env` 600 con secretos generados allí; **sin acceso público** (sin dominio/proxy/HTTPS), túnel SSH 13000/13001/18000 | Decisión del desarrollador: no se publica demo. OpenClaw y code-server siguen activos; no hizo falta pararlos |
| Sin contenedor de base de datos: SQLite en el volumen; `DATABASE_URL` opcional (proyecto Supabase existente) | Memoria del VPS; decisión del desarrollador |
| Commits `Contenedorización — …` escalonados, sin `docs/hitos.md` ni `Co-authored-by` | Práctica sin número de hito; el ticket prohíbe firmas de IA |

## Decisiones técnicas de la auditoría de rendimiento de los frontends

Contexto: práctica sin hito, rama `feature/frontend-performance-audit` (2026-11-02). Diagnóstico en `AUDIT.md`,
resultados en `REPORT.md`, evidencias y scripts en `audit/`.

| Decisión | Motivo |
| --- | --- |
| Medir siempre con `npm run build` + `next start`, Lighthouse 12.8.2 por API de Node, 5 ejecuciones y mediana | Reproducible y comparable; la variabilidad móvil es grande (una ejecución suelta llegó a dar 68 frente a la mediana de 93). Herramientas fuera del repo; scripts en `audit/scripts/` |
| Backoffice medido con la API arrancada sobre **copias** de las bases y un usuario de auditoría; token en `localStorage` + `disableStorageReset` | Medir el panel con sesión sin tocar los datos reales ni Supabase |
| `next/image`: en Next 16 `priority` es un alias obsoleto de `preload` y **no** añade `fetchpriority` | `fetchPriority="high"` en el hero del website se probó y se descartó: Lantern +100 ms de LCP móvil y sin diferencia con throttling real de DevTools |
| Logos con `sizes` según su tamaño pintado y sin precarga salvo la pantalla «Comprobando tu sesión» | Sin `sizes`, Next pide 1200/3840 px para imágenes de 126–200 px; los preloads de imágenes que no son LCP compiten con la carga |
| Website: `images.formats: ["image/avif", "image/webp"]` | −45 % de bytes en la foto del hero; la primera codificación AVIF es más lenta y queda en la caché de `.next/cache/images` |
| Backoffice: `preconnect` (con `crossorigin`) al origen de `NEXT_PUBLIC_API_BASE_URL` en `app/layout.tsx` (`preconnect` de `react-dom`) | La sesión se valida con `GET /auth/me` en otro origen. En rutas dinámicas (`/login`) Next solo manda la pista en el payload RSC |
| Hook `lib/useApiRequest.ts` para las peticiones de listados (clave + recarga, `AbortController`, `useEffectEvent`, `keepDataOnError`, `onSuccess`, `update`) | Sustituye seis copias del mismo patrón. Las vistas nuevas que pidan datos por filtros deben usarlo. `useProductStock` sigue aparte (estado «sin producto») |
| Componente `components/LoadErrorAlert.tsx` para «No se pudo cargar… / Reintentar» | Sustituye cinco copias; botón de 44 px |
| Resumen del gestor: estructura invisible con ceros durante la primera carga | Reserva el alto exacto y elimina el CLS (0,133 → 0) |
| SEO 63 del backoffice se acepta | `noindex` intencionado de una herramienta interna |

## Decisiones técnicas de la auditoría de serialización

Práctica sin hito, rama `feature/serialization-audit` (2026-11-02). Detalle por endpoint en
`docs/serialization-audit.md`.

| Decisión | Motivo |
| --- | --- |
| `response_model` **explícito en el decorador** de toda ruta JSON (la anotación de retorno se mantiene) | El contrato no depende de que nadie cambie la anotación; `tests/test_serialization.py` falla si falta |
| Esquemas de salida con campos propios y `ConfigDict(from_attributes=True)`; nunca heredan de uno de entrada ni de un modelo persistido | Un campo nuevo de entrada o de `User` no se expone solo; las reglas de entrada no se repiten al responder (un dato antiguo no tumba un listado) |
| `POST /users` responde `RegisterResponse` **sin email**; solo `GET /auth/me` lo devuelve | Requisito del enunciado; el backoffice no lee esa respuesta |
| `ResultadoAnalisis` (`app/analysis_schemas.py`) para el analizador, nombres en español | Forma exacta de `types/incidencias.ts`; claves nuevas del paquete se descartan hasta declararlas |
| 204 sin `response_model`; descarga con `response_class=Response` + `responses` `text/csv` | Sin cuerpo JSON que serializar; OpenAPI documenta el tipo real |
| Entradas de proveedores, incidencias e inventario siguen **ignorando** `id`/`status`/fechas/`user_uuid` | Decisiones documentadas de cada práctica; mismo efecto de seguridad; cubierto por tests |
| `SupplierCategory` / `ProductCategory` con alias `Category` | Nombres únicos en OpenAPI sin tocar imports |
| Sin paginación nueva ni cambios de consultas | Listados de decenas de registros; sin N+1 |
| Commits `Auditoría de serialización — …` escalonados, sin `docs/hitos.md` | Práctica sin hito |

## Decisiones técnicas de la optimización con caché

Práctica sin hito, rama `feature/caching-optimisation` (2026-11-03). Informe y mediciones en `CACHING_REPORT.md` y
`audit/caching/`.

| Decisión | Motivo |
| --- | --- |
| `RequestTimingMiddleware` (`app/timing.py`): ASGI puro, dentro de CORS y fuera del 500 genérico; log `trackflow.api.timing` con la **plantilla** de ruta, estado, ms y `sql=N` | Medir sin registrar ids, query strings ni tokens; `try/finally` registra también las excepciones |
| Caché en memoria `TTLCache` (`app/cache.py`), sin Redis ni dependencias | Un worker, VPS de 1 GB y datos pequeños; Redis solo si la API pasa a varios workers o instancias |
| Instantáneas JSON (`bytes`) + `validate_json` en cada acierto; las funciones del router siguen devolviendo modelos | Nada mutable compartido y contrato idéntico (comprobado byte a byte); las pruebas API-042 llaman a las funciones del router directamente |
| Solo `GET /inventory/products` (TTL 30 s) y `GET /api/incidents/summary` (60 s); invalidación en los servicios **después** de escribir | Únicos candidatos con mejora medida (−82 % / −92 %); la comprobación de stock y `GET /inventory/products/{id}` nunca usan la caché |
| Clave = origen de los datos (`DATABASE_URL` o ruta del JSON) + parámetros validados; contador de generación | Bases distintas no comparten entrada; una lectura cruzada con una escritura no se guarda |
| `GET /suppliers` sin caché (probado: −6 %, dentro del ruido) | El coste está en serializar 500 modelos, no en leer TinyDB |
| Tests: fixture autouse `clear_api_caches` en `tests/conftest.py`; relojes falsos (`cache.clock`) para el TTL | Ningún test ve la caché de otro; el TTL se prueba sin esperar |
| Carga diferida con `lib/deferredModule.ts` (`import()` + `use()` + `Suspense`), no `next/dynamic` ni `React.lazy` | `next/dynamic` añadía 3 KB de runtime; ambos suspenden aunque el chunk esté descargado y React 19 retrasa ~300 ms la sustitución del fallback |
| `useMemo` de las `<option>` en `ProductSelect` y lista vacía estable `NO_PRODUCTS` en `useProducts` | Cada pulsación de los formularios de stock rehacía todas las opciones (4,9 → 1,0 ms con 1.001 SKUs y CPU ×4) |
| Benchmarks con `next build --webpack`, Edge + `playwright-core` fuera del repo y prefetch del router bloqueado | Turbopack no compila aquí (Google Fonts); el prefetch del sidebar mezcla el JS de otras rutas |
| Commits `Optimización con caché — …` escalonados, sin `docs/hitos.md` ni `Co-authored-by` | Práctica sin hito; el prompt prohíbe firmas de IA |

## Decisiones técnicas del plan de telemetría (diseño, sin implementar)

Práctica sin hito, rama `docs/telemetry-design` (2026-11-10). Especificación en `docs/telemetry/telemetry-plan.md` y
`docs/telemetry/event-schemas.json` (JSON Schema Draft-07). Quien implemente debe seguir estas decisiones:

| Decisión | Motivo |
| --- | --- |
| Envelope con `eventId`, `timestamp`, `sessionId`, `userId`, `event_type`, `schemaVersion`, `requestId`, `source`, `environment`, `properties`; allowlist cerrada sin propiedades opcionales (lo que no aplica, `null`) | Forma fija y validable; separar datos del seed y de desarrollo |
| `userId` = `usr_` + HMAC-SHA256(`TELEMETRY_PSEUDONYM_KEY`, `"user:" + User.id`)[:32]; el navegador nunca lo envía (lo pone el colector desde el token) | Seudonimizar sin perder el recuento por usuario; nadie puede atribuir eventos a otro |
| `sessionId` lo crea el backoffice al hacer login (`X-Session-Id`, en `localStorage`); `requestId` lo crea la API (`X-Request-Id`) | La API es JWT sin estado; correlación frontend ↔ API ↔ logs. Requiere tocar CORS |
| `eventId` UUID v5 determinista en los eventos que nacen de una fila (órdenes, altas, fotos de stock) | Reconstruir eventos perdidos desde `stock_entries`/`stock_exits` sin duplicar |
| Eventos de negocio emitidos en los servicios tras el `commit`, con `source = internal_process` desde los seeds | Un solo punto para API y scripts |
| Validar en Python exige `jsonschema` (dependencia nueva, por aprobar) o modelos Pydantic equivalentes | No añadir dependencias sin aprobación |

## Decisiones técnicas de la captura de telemetría

Práctica sin hito, rama `feature/telemetry-capture` (2026-11-10). Detalle en `docs/telemetry/telemetry-capture.md`.

| Decisión | Motivo |
| --- | --- |
| Única API de captura: `track(eventType, properties)` de `uis/backoffice/lib/telemetry.ts`; ningún componente hace peticiones de telemetría | Un solo punto de envío, allowlist y control de frecuencia |
| Lotes de 10 s o 20 eventos, un lote en vuelo, 3 reintentos (1/2/4 s), descarte contado en `telemetry_events_dropped`; `sendBeacon` (`text/plain`) al ocultar la página | Requisitos del enunciado; `text/plain` evita la petición previa de CORS que un beacon no puede hacer |
| El navegador envía `userId = null`; `POST /telemetry/events` lo calcula con el Bearer (HMAC, `TELEMETRY_PSEUDONYM_KEY`) y solo para eventos con sesión; un lote nunca mezcla sesiones | Contrato §8.3: nadie puede atribuir eventos a otro |
| Métricas obligatorias emitidas por la API (`app/telemetry/emitter.py`) tras el commit, hacia el mismo receptor; `source = internal_process` desde el seed | El contrato no admite `frontend` para ellas; solo la API sabe si la orden existe |
| Validación contra la copia `services/api/app/telemetry/event-schemas.json` (idéntica a `docs/`, lo comprueba un test) con un validador propio de las palabras clave del catálogo | Sin `jsonschema` (dependencia por aprobar); la imagen Docker solo incluye `services/api/app` |
| El receptor no guardaba nada en la captura (sustituido en la fase de almacenamiento, ver abajo) | La persistencia era la fase siguiente |
| `X-Request-Id` (lo genera el backoffice o la API) y `X-Session-Id` en todas las peticiones; CORS los admite y expone `X-Request-Id` | Unir `form_submitted` con el evento de negocio y con los logs |
| Cola solo en memoria (sin `localStorage` para eventos) | El enunciado prohíbe persistencia local de eventos sin aprobación |

## Decisiones técnicas del almacenamiento de telemetría

Práctica sin hito, rama `feature/telemetry-storage` (2026-11-11). Detalle en `docs/telemetry/telemetry-storage.md`.

| Decisión | Motivo |
| --- | --- |
| Tabla `telemetry_events` con los 10 campos del envelope (`id` = `eventId` PK, `service` = `source`, `tags` JSONB = `properties`) | El BRIEFING no define las «8 columnas»; las 8 de la lista mínima + las 2 del plan §8.1, sin perder datos |
| Migración SQL versionada en `services/api/migrations/` (nombre compatible con Supabase CLI), idempotente; se aplica en el SQL Editor | No había sistema de migraciones; no se introduce ninguno |
| RLS sin políticas, `revoke all` a `anon`/`authenticated`/`service_role` (esta recupera `select, insert`) y triggers que bloquean UPDATE/DELETE/TRUNCATE | Los privilegios por defecto de Supabase daban todo; la API se conecta como propietario |
| Validación individual con `TelemetryEvent.model_validate`; envelope comprobado a mano (422); `TelemetryBatch` solo documenta OpenAPI | Aceptación parcial de lotes sin modificar el modelo |
| Un único `INSERT … VALUES … ON CONFLICT (id) DO NOTHING` por lote, en una transacción; 503 si falla, sin reintentos ni inserciones sueltas | Bulk insert atómico; reintentos idempotentes |
| Eventos del backend guardados en un hilo aparte (`collector.run_in_background`, 1 hilo, ≤ 1000 pendientes) | La telemetría no bloquea ni rompe la operación (§15) |
| Persistencia por `DATABASE_URL` (SQLAlchemy), sin `supabase-py`; SQLite local sin `DATABASE_URL` | Reutilizar la conexión existente; sin dependencias nuevas |

## Decisiones técnicas del reporte técnico de telemetría

Práctica sin hito, rama `feature/telemetry-report` (2026-11-11). Detalle en `docs/telemetry/telemetry-report.md`.

| Decisión | Motivo |
| --- | --- |
| Pipeline en `services/api/app/telemetry/analysis.py`; periodo, caché y modelos en `report.py`; endpoint en el router existente | Sin servicio paralelo; reutiliza la conexión (`storage.telemetry_engine`) y el router `/telemetry` |
| Cada métrica: `SELECT` de sus columnas con `timestamp >= from AND timestamp < to` (y `event_type IN`), luego Pandas (`str.get` sobre `tags`, `to_datetime(utc=True)`, `groupby` + `size/sum/agg`) | Requisito del ejercicio; los índices de la migración sirven los filtros |
| Incidencias = lista fija de `event_type` del catálogo (`ERROR_EVENT_TYPES`), común a las dos métricas de errores | Clasificación estable y comprobable (un test la contrasta con el catálogo) |
| `TTLCache` de `app/cache.py` (60 s) + candado por clave; clave `(DATABASE_URL, from, to)` en UTC; «ahora» redondeado al minuto siguiente | Reutilizar la caché existente; sin cálculos duplicados; las peticiones sin fechas comparten entrada |
| `pandas` como dependencia de la API | Exigida por el ejercicio; el analizador de incidencias sigue sin pandas |
| Vista como sección `#telemetria` del panel de inicio, sin librería de gráficos | El enum `section` del catálogo es cerrado; no cambiar el contrato por una vista opcional |

## Decisiones técnicas del pipeline de desempeño semanal

Práctica sin hito, rama `feature/weekly-performance-pipeline` (2026-11-13). Diseño en `data/pipelines/PIPELINE_DESIGN.md`
(movido desde `docs/reporting/` en la Parte 2); operación y verificación en `docs/reporting/weekly-performance-pipeline.md`.
**Parte 2 (Prefect 3, rama `feature/prefect-performance-pipeline`):** ver la tabla siguiente a esta.

| Decisión | Motivo |
| --- | --- |
| `services/api/app/reporting/` + router `/reporting` (el `services/reporting/` del BRIEFING); no importa `app/telemetry/analysis.py` ni `report.py` | Misma API y conexión que la telemetría; el reporte técnico queda fuera de alcance |
| Flow `run_weekly_performance` con subflows como funciones (`extract` → `validate` → `aggregate` → `load`), sin Prefect/Airflow | Un pipeline semanal pequeño; sin servidor ni dependencias nuevas; cada subflow se prueba solo |
| Extract en transacción `READ ONLY` (`execution_options(postgresql_readonly=True)`), filtros de tipo, entorno y ventana en SQL | Garantía en la base de que nunca escribe en `telemetry_events` |
| Semana ISO en UTC; solo semanas completas; ventana por defecto 2 semanas | Eventos tardíos y autorreparación si falla un lunes; la semana en curso nunca aparece como «la más reciente» |
| Esquema `reporting` (migración `20261113120000`): tabla del BRIEFING + checks con nombre y `pipeline_runs` genérica; RLS sin políticas, solo `service_role` lee | No se escribe en `public.telemetry_events`; mismo modelo de seguridad que la telemetría |
| SQLite: `schema_translate_map={"reporting": None}` y `create_all` al primer uso | SQLite no tiene esquemas; los tests y el desarrollo local no necesitan migraciones |
| Load: `DELETE … tuple NOT IN` de las semanas recalculadas + `INSERT … ON CONFLICT DO UPDATE`, una transacción | Idempotente y exacto (cubre una purga futura del origen); todo o nada |
| Filtro `environment` = `TELEMETRY_ENVIRONMENT` | Los eventos de pruebas no llegan al reporte del CEO; la tabla no tiene columna de entorno |
| `POST` síncrono, solo `admin`/`manager`, candado por proceso (409); ejecuciones `running` de más de 30 min → `abandoned` | Segundos de cálculo; registro auditable incluso si el proceso cae |
| Programación por `cron` del host (`python -m app.reporting`, lunes 06:00 UTC), no dentro de la API | Varios workers o reinicios no duplican ni pierden ejecuciones; instalarlo requiere confirmación (infra) |
| Candado entre procesos = índice único parcial `pipeline_runs (pipeline) where status = 'running'` (+ `threading.Lock`) | El cron y un `POST` no se solapan (409) sin advisory locks ni tablas de bloqueo; funciona igual en SQLite |
| `phase` como checkpoint de diagnóstico; una corrida fallida no se retoma, se recalcula la ventana | Recalcular es barato e idempotente; guardar resultados intermedios costaría más |
| Subflow `observe` no bloqueante: eventos/sesiones por día y órdenes del inventario (`stock_entries`, `stock_exits` `dispatch`) frente a eventos | Distinguir actividad cero, captura caída y mediciones perdidas o duplicadas |
| Trazabilidad: `request_id` (X-Request-Id) en `pipeline_runs`, `run_id` en cada fila, `stats.changes` por semana | Reconstruir petición → corrida → filas y saber qué semanas publicadas corrigió cada corrida |
| `GET` del reporte: 404 si ninguna corrida correcta cubre la semana; 200 con `entries: []` si se calculó sin actividad | No confundir «sin actividad» con «sin calcular» |

### Parte 2 — orquestación con Prefect 3 (sustituye a «subflows como funciones, sin Prefect»)

| Decisión | Motivo |
| --- | --- |
| `prefect>=3` (3.9.3) en `services/api`; sin servidor dedicado (servidor temporal) | Lo exige la Parte 2; el único entorno Python con acceso a la base |
| ETL en `data/pipelines/` (flows, tasks, E/S) y `data/process/` (transformaciones puras); la API solo HTTP + lecturas + registro y **importa** el flow (`app/reporting/runner.py`, perezoso) | Sin lógica ETL duplicada en el backend; los `GET` funcionan aunque el pipeline no esté desplegado (503 solo en el `POST`) |
| Paquete `data` importable desde la raíz: `sys.path` en `pipeline.py` y `runner.py`; `pythonpath = ["../.."]` en pytest | `python data/pipelines/pipeline.py` funciona desde la raíz con el venv de la API |
| Reintentos solo ante `ReportingStorageError.transient` (SQLSTATE 08/53/57P/40001/40P01, conexión invalidada, timeout del pool, SQLite locked) | Un error permanente no se arregla esperando; extract 3 (2/10/30 s), load 2 (5/15 s), registro 2 (1/5 s) |
| Caché solo en `transform-weekly-kpis`: clave = huella del contenido extraído + semanas + entorno + `CODE_VERSION`; 1 día; disco local `data/raw/prefect-results/` | Nunca sirve un KPI obsoleto; Prefect 3 no admite bloques de almacenamiento sin guardar |
| Opcionales `observe-source` y `write-eval-snapshot` con `return_state=True` → `stats.outcome = partial`; `load-weekly-kpis` con `return_state=True` → `failed` | Distinguir éxito, parcial y fallo sin migrar el `check` de `pipeline_runs.status` (ya aplicado en Supabase); `outcome` en la API |
| Id de la ejecución = id del flow run de Prefect | Un solo identificador en Prefect, registro, filas y snapshot |
| Snapshots de evaluación en `data/eval/weekly_performance/` y caché en `data/raw/prefect-results/`, ignorados en git | Son salidas de ejecución, no código |
| Docker sin tocar: la imagen de la API no incluye `data/` | Cambio de infraestructura pendiente de confirmación (PIPELINE_DESIGN §18.10) |

### Hito 6 — subflows, tests unitarios y dashboard de negocio (rama `feature/hito-6-pipeline-subflows`)

| Decisión | Motivo |
| --- | --- |
| Flow principal `weekly-warehouse-client-performance` (mismo nombre) que solo coordina subflows: `extract-weekly-inventory-events`, `compute-weekly-warehouse-client-kpis`, `load-weekly-warehouse-client-performance` + opcionales `observe-source-health` y `export-eval-snapshot` (`return_state=True`); `register-run`/`close-run` siguen en el principal | Observabilidad por etapa y ejecución independiente; CLI, API y registro sin cambios |
| Una task por KPI sobre funciones puras de `data/process/weekly_performance/kpis.py` (`KpiInputError` si la entrada incumple el contrato); `aggregate_rows`/`transform_events` se conservan como composición equivalente | Cada KPI se prueba solo; equivalencia con la Parte 2 comprobada |
| Caché movida a `prepare-weekly-events` (misma clave y caducidad) | Es la etapa costosa; Prefect 3 no cachea flows |
| Lo que pasa entre subflows son modelos Pydantic (`Extraction`, `WeeklyKpis`) con `model_serializer` que devuelve un **resumen** | Prefect guarda los parámetros de cada flow run como JSON y rechaza > 512 KB: con un DataFrame fallaba a partir de ~2.000 eventos |
| Coste aceptado: con el servidor temporal (SQLite) cada subflow puede añadir ~2 s (503 «database is locked» + reintento del cliente); la suite de reporting pasa de ~1,5 a ~6 min | Limitación del servidor SQLite de Prefect; no se toca su configuración. Con servidor dedicado PostgreSQL no ocurre |
| Tests unitarios en `tests/pipelines/test_pipeline.py` (raíz, **sin** `__init__.py` ni `conftest.py`): llaman a `task.fn`, datos en memoria, fixture que bloquea red y E/S | Lo exige el enunciado; sin paquete `tests` en la raíz para no chocar con `services/api/tests` |
| Dashboard `/reporting` en el backoffice (grupo `(panel)`): solo consume `GET /reporting/weekly-warehouse-client-performance` (+ `week_start`) y `GET /reporting/pipeline-runs/latest`; 404 = «sin calcular»; sin sumar KPIs entre clientes; evolución = una petición por semana; tarjetas por cliente en móvil | Contrato de la API sin cambios; el navegador no calcula KPIs |
| Aviso de frescura (`weeksBehind`) en el dashboard; alerta por email solo como propuesta | Único riesgo nuevo del hito (cron aplazado); el email necesita servicio externo y secretos (confirmación) |

## Decisiones técnicas de los procesos en segundo plano (DEV-53, proceso nocturno de telemetría)

Práctica sin hito, rama `feature/nightly-telemetry-export` (2026-11-15). Detalle en `docs/telemetry/nightly-export.md`.

| Decisión | Motivo |
| --- | --- |
| `scripts/nightly_export.py` (orquestación) + `services/api/app/jobs/job_runner.py` (persistencia); la API no importa ninguno (test) | Proceso independiente del ciclo de vida de FastAPI; reutiliza `get_engine` y `telemetry_events` sin otro cliente |
| Tabla `public.job_runs` separada de `reporting.pipeline_runs` (sin tocarla) | Orquestación nocturna frente a ejecución interna del ETL |
| Candado = índice único parcial `(job_name) where status in ('pending','processing')`; el `INSERT` del `pending` es la adquisición | Atómico en la base (23505 al perdedor, sin fila); sin tablas de locks, Redis ni ficheros; mismo patrón que `pipeline_runs` |
| Índice `(job_name, target_date)` no único; idempotencia comprobada antes y dentro de la transacción de adquisición | Reintentos como filas nuevas; cierra la carrera «comprobé, el otro completó, adquirí» |
| Transiciones *compare-and-set* (`UPDATE … WHERE status IN (orígenes)`); arista extra `pending → failed` | Un `pending` huérfano no puede bloquear para siempre; sin estado `cancelled` |
| Activas de más de 2 h → `failed` (`abandoned`) al adquirir | Recupera `SIGKILL`/caídas, que ningún `finally` cubre; 2 h > timeout del pipeline (30 min) |
| `TARGET_DATE` solo días terminados en UTC | Un día a medias marcado `completed` no se volvería a exportar |
| CSV: `READ ONLY`, `yield_per` 1000, temporal + `fsync` + `os.link` (no sobrescribe), cabecera si hay 0 eventos | Copia de auditoría íntegra sin cargar el día en memoria; el pipeline no la lee |
| Pipeline con `subprocess.run` (lista, sin shell, `sys.executable`, `--week-start` del lunes de la última semana completa), timeout 30 min, salidas a **ficheros temporales** | El servidor temporal de Prefect hereda los pipes: con `capture_output` el timeout no cortaba en Windows |
| Códigos 0 (hecho u omitido por duplicado) / 1 / 2 / 75 (candado, `EX_TEMPFAIL`) / 130 / 143 | Distinguir omisiones de fallos en cron y monitorización |
| Programación con `crontab` del host, `0 2 * * *` UTC (documentada, no instalada) | La imagen del backend no incluye `data/` ni `scripts/`; cambiar Docker requiere confirmación |

## Decisiones técnicas de las tareas asíncronas (DEV-55, Celery + Redis)

Práctica sin hito, rama `feature/async-tasks-celery` (2026-11-16). Detalle y evidencias en `docs/async-tasks.md`.

| Decisión | Motivo |
| --- | --- |
| Operación asíncrona = `POST /reporting/pipeline-runs` (flow de Prefect), ahora 202 `{task_id}` + `Location`; la ejecución, en `GET /tasks/{id}` → `result` | La más lenta (70,6 s en frío, 3,7–6,4 s después); parámetros ligeros, idempotente, con candado y errores clasificados; el backoffice no usa ese POST |
| `app/celery_app.py` + paquete `app/tasks/`; worker `celery -A app.celery_app worker` | Dentro del paquete existente de la API (mismo entorno uv y misma imagen), sin proyecto paralelo |
| `REDIS_URL` única para broker, result backend y registro; Docker `redis://redis:6379/0` (fijada en Compose), local `redis://127.0.0.1:6379/0` | En Windows `localhost` prueba antes `::1` y cada conexión perdía ~2 s (medido) |
| JSON, `track_started`, `acks_late` + `reject_on_worker_lost`, prefetch 1, límites 300/360 s, `expires` 1 h, `visibility_timeout` 1 h, `result_expires` 1 día, conexión 2 s | Entrega al menos una vez y sin pérdidas al caer el worker; fallar pronto con Redis caído (503) |
| Ventana resuelta en la API al encolar; la tarea recibe la semana final explícita | Reintentos deterministas aunque cambie la semana |
| Reintentos solo transitorios (`ReportingStorageError.transient`, `PipelineAlreadyRunning`, `ConnectionError`/`TimeoutError`): 1 + 3 con 2/4/8 s; límites de tiempo y permanentes sin reintento | No retrasar errores que no se arreglan solos |
| El reintento viaja con `TransientTaskError` (nunca la excepción original) | Con el worker real, `PipelineAlreadyRunning` (de `data.pipelines`) tumbaba el proceso padre con `ModuleNotFoundError` |
| Cadena de errores con la regla de Python (`raise … from None` corta) | `ReportingStorageError` oculta a propósito la excepción del driver (cadena de conexión, SQL) |
| DLQ = tabla `public.task_dead_letters` en la base de `DATABASE_URL` (migración `20261116120000`, RLS); `task_id` único + `ON CONFLICT DO NOTHING RETURNING id`; motivos `retries_exhausted`/`permanent_error`/`time_limit`/`expired`; desde `on_failure` y `task_revoked(expired)` | Registro duradero e idempotente sin una segunda base; `rowcount` no distinguía insertado/ignorado con psycopg 3 |
| Registro de dueños en Redis (`trackflow:tasks:<id>`, TTL = resultados) | Distinguir desconocido de `pending` y no enseñar tareas de otro usuario (404) sin tablas nuevas |
| Estado `retrying` (Celery `RETRY`) además de pending/started/success/failure | Es un estado real de Celery; el cliente ve que la tarea no está parada |
| Redis `redis:8.10.3-alpine`, `noeviction` + `maxmemory 256mb`, AOF en volumen, solo 127.0.0.1 | Nunca descartar mensajes en silencio; los pendientes sobreviven a reinicios |
| Worker con la imagen del backend, `data/` montado, `PREFECT_HOME=/tmp/prefect`, `concurrency 1`, `restart: unless-stopped`; Flower con la misma imagen y `FLOWER_BASIC_AUTH` obligatoria | La imagen no incluye `data/`; el contenedor no tiene HOME; el pipeline admite una ejecución a la vez |
| Tests: modo eager + backend `cache+memory://` + Redis simulado solo en `tests/conftest.py`; suites opcionales con PostgreSQL y con el stack Docker real | Suite rápida sin servicios; integración real verificable |

## Decisiones técnicas de la predicción de ventas (modelo de regresión)

Práctica sin hito, rama `feature/sales-forecast-model` (2026-12-06). Informe en `data/pipelines/sales_forecast/README.md`.

| Decisión | Motivo |
| --- | --- |
| Proyecto uv propio `data/pipelines/sales_forecast/` (no instalable), no `uv init` en la raíz ni dependencias en `services/api` | Un `pyproject.toml` raíz sería un workspace raíz (confirmación); scikit-learn/matplotlib engordarían la imagen de la API. Mismo patrón `uv run --project …` |
| CSV versionado en `data/raw/` con huella SHA-256 normalizada a LF (`EXPECTED_SHA256_LF`) | El BRIEFING lo sitúa ahí; el fichero oficial trae CRLF y `core.autocrlf` cambia los bytes según el sistema |
| Split por años naturales completos; error si no hay exactamente 10 años consecutivos, si faltan meses o si hay fechas repetidas | Regla 8/2 sin recortar ni rellenar datos |
| Objetivo `revenue / rolling_mean_12` (causal) y predicción = ratio × nivel | Un árbol no extrapola: la prueba supera el máximo de entrenamiento (PSI 5,89) |
| Sin `shipments_processed`, `avg_revenue_per_shipment_eur` del mismo mes, `year` ni trimestre; sin escalado | Fuga (su producto es el ingreso), años fuera de rango, redundancia; los árboles son invariantes a escalas |
| Random Forest (500 árboles, `random_state=42`), rejilla de 27 combinaciones con `TimeSeriesSplit(4, test_size=12)` dentro del entrenamiento | 81 filas, explicabilidad para Finanzas; la prueba nunca elige nada |
| Evaluación principal a un paso (lags reales hasta t-1, sin reentrenar) + recursiva a 24 meses + 3 referencias sin modelo | Mes siguiente y escenario de planificación; un error solo significa algo frente a una referencia |
| Intervalo empírico del 80 %: cuantiles de `log(real/pred)` de las predicciones fuera de muestra de la validación; dispersión entre árboles mostrada aparte como no calibrada | No usar la prueba para calibrar; la dispersión de árboles cubrió solo el 42 % |
| «K2 Score» = K² de D'Agostino-Pearson de los residuos + R² en su propia fila | Sin definición oficial; no se fabrica una fórmula (pendiente de confirmar) |
| PSI con 5 cuantiles y ε = 1e-4, tres comparaciones; la de mercados, `null` | 24 meses de prueba; el CSV solo tiene `consolidated` |
| Resultados y figuras versionados (`data/eval/sales_forecast/`), PNG sin metadatos de versión | Son el entregable; deterministas byte a byte |
| Tests omitidos (`importorskip`) con el entorno de la API | `pytest tests/pipelines` con ese entorno no se rompe |
| Commits `Predicción de ventas — …`, sin `docs/hitos.md` | Práctica sin hito |

## Decisiones técnicas de la evaluación del modelo de regresión

Práctica sin hito, rama `feature/regression-model-evaluation` (2026-12-06). Informe en `data/eval/evaluation_report.md`.

| Decisión | Motivo |
| --- | --- |
| Se evalúa el modelo original sin cambios: hiperparámetros leídos de `data/eval/sales_forecast/metrics.json`, `SEED` y `N_ESTIMATORS` importados de `scripts/train_sales_forecast.py`; el script comprueba que lo reconstruye idéntico (MAE dentro de muestra e importancias) | El ticket prohíbe reconstruirlo o cambiar su arquitectura; una sola fuente de la configuración |
| Solo se cargan 2016–2023; los años de prueba no intervienen | La prueba no puede elegir ni ajustar nada |
| `TimeSeriesSplit(5, test_size=12, gap=0)`, ventana expansiva, envuelto en `cross_validation.temporal_folds` con `check_folds` | Pliegues anuales = un ciclo estacional cada uno; horizonte de un mes sin etiquetas solapadas; 81 filas no dan para 6 pliegues |
| `cross_validation` es el único módulo de `data/process/sales_forecast` que importa scikit-learn; `evaluation` recibe `make_model` | Mantener funciones puras y probar con un bosque pequeño |
| Desviación estándar muestral (`ddof=1`) | Los pliegues son una muestra de periodos; el `cv_results.csv` anterior usaba `ddof=0` |
| Curva de aprendizaje manual: N meses inmediatamente anteriores a cada año de validación, 12–66 en pasos de 6 | `learning_curve` de scikit-learn toma los primeros N y aleja la validación |
| Comprobaciones de fuga en cada ejecución: features de cada fila recalculadas con su mes desconocido y las de entrenamiento con la serie cortada al final del pliegue | Detectan un `rolling` sin `shift` aunque se use de forma coherente |
| MAE como métrica principal; RMSE y su cociente como alarma | Error en euros por mes para Finanzas; el BRIEFING no define un coste asimétrico |
| Resultados versionados (`data/eval/learning_curve.png`, `data/eval/sales_forecast/evaluation/`) | Entregable pequeño y determinista byte a byte |
| Commits `Evaluación del modelo de regresión — …`, sin `Co-authored-by` (lo pide el enunciado), sin `docs/hitos.md` | Práctica sin hito |

## Decisiones técnicas del Hito 7 — RAG y Base de Conocimiento

Rama `feature/rag-knowledge-base` (2026-12-07). BRIEFING `CONTEXT-training-rag.md`; diseño `docs/rag/rag-design.md`.

| Decisión | Motivo |
| --- | --- |
| Gateway LLM de 4Geeks `https://llm.4geeks.ai/v1` (compatible con OpenAI) con el SDK `openai`; variables `GEEKS_LLM_API_KEY`, `GEEKS_LLM_BASE_URL`, `RAG_EMBEDDING_MODEL`, `RAG_GENERATION_MODEL` | Lección oficial «Cómo obtener una API key de LLM en 4Geeks»; el SDK da errores tipados, timeout y reintentos |
| Embeddings `madrid-spain/openrouter/perplexity/pplx-embed-v1-0.6b` (1024 dim, no normalizados, deterministas) | Único modelo de embeddings de la clave; separa bien relevante/ajeno (0,74/0,02) |
| Generación `madrid-spain/openrouter/openai/gpt-6-luna`, `temperature=0.1` | Comparado con `deepseek-v4-flash` sobre el pipeline real: este calculó una cifra no documentada y atribuyó mal una aprobación; `glm-5.3-flash` (400) y `mimo-v2.5` (404) no funcionan |
| `setup()` y `embed()` en `data/process/rag.py`; `retrieve`/`generate_answer`/`query` en `data/pipelines/rag.py`; `rank()` separado de `retrieve()` | Distribución del enunciado; `rank()` permite medir Recall@3 sin el umbral |
| Chunking por estructura: encabezados → párrafos (= reglas con sus excepciones) → introducción «…:» unida a su lista; título delante; partición solo > 1.200 caracteres | Documentos de políticas breves; 14 chunks (3/5/3/3) |
| Qdrant `qdrant/qdrant:v1.20.3` en `docker-compose.yml`, solo `127.0.0.1:6333`, volumen `qdrant-data`; colección `trackflow_knowledge`, coseno | Nombre del BRIEFING; Qdrant devuelve similitud (mayor = mejor), comprobado |
| Idempotencia con UUIDv5 (empresa, documento, índice) + `content_hash`/`embedding_model` en el payload; borra los chunks sobrantes de TrackFlow | No vacía la colección al reindexar y no re-vectoriza (ni gasta presupuesto) lo que no cambia |
| `min_score = 0.40` calibrado con `data/eval/rag-threshold-queries.json` (dominio 0,511–0,667; ajenas ≤ 0,217) | Distinto del conjunto de evaluación; solo válido para este modelo |
| Sin contexto: `NO_CONTEXT_ANSWER` sin llamar al LLM | Nunca inventar; ahorra la llamada |
| Endpoint con `get_current_user`, solo `{answer}`, importación perezosa como `app/reporting/runner.py`; errores del RAG → 503 genérico | Herramienta interna; la imagen de producción no lleva `data/` |
| La API de Docker monta `data/` y `docs/company-knowledge-base/` en solo lectura; `docker-compose.prod.yml` sin cambios | Desarrollo; producción fuera del alcance |
| Interfaz en el backoffice (`/conocimiento`), sin modo oscuro | El backoffice no tiene sistema de temas |
| Commits `Hito 7 — …` escalonados, sin `Co-authored-by` (lo prohíbe el enunciado); PR con el título oficial `feat: rag knowledge base` | Convención del repo y del enunciado |

## Decisiones técnicas del agente de soporte con LangGraph (Parte 1)

Rama `feature/langgraph-agent-base` (2026-12-27). Diseño y motivos: `docs/agent/langgraph-agent.md` §7.

| Decisión | Motivo |
| --- | --- |
| `langgraph` 1.3.6 (única dependencia nueva; trae `langsmith`, sin usar) | Exigida por el enunciado. No definir `LANGSMITH_TRACING` |
| `services/api/app/agent/`; los nodos llaman a `retrieve()` y `generate_answer()`, nunca a `query()` | RAG sin cambios y sin recuperar dos veces |
| Estado: `question`, `context`, `response`, `error` | Mínimo; `trace_id` = `thread_id` va en la configuración |
| `InMemorySaver` con las últimas 100 ejecuciones | Preguntas independientes; **no es persistencia duradera** |
| Traces en `agent_traces` (`DATABASE_URL`), a partir de los eventos `tasks` de LangGraph; sin el texto de la pregunta | Patrón de `telemetry_events` y `task_dead_letters` |
| Grafo compilado al arrancar: mal construido → la API no arranca; sin `data/` → agente 503 | Fallo temprano sin romper la imagen de producción |
| Evals sobre traces reales versionados (`data/eval/agent/`), con el dato comprobado también en el documento fuente | Offline y reproducibles; si cambia la política, el eval avisa |

## Decisiones técnicas del agente de soporte con LangGraph (Parte 2)

Rama `feature/langgraph-external-tools` (2026-12-27). Diseño y motivos: `docs/agent/langgraph-agent.md` §10. Las dos
primeras y la de `httpx2` quedaron **sustituidas** por el servidor MCP (sección siguiente).

| Decisión | Motivo |
| --- | --- |
| Gestores por HTTP (`TRACKFLOW_API_URL`, por defecto `http://127.0.0.1:8000`), no en proceso | Mismo contrato, permisos y errores que el resto de clientes |
| Token de quien pregunta, en `AgentContext` y no en el estado | Sin cuenta de servicio; no llega a checkpoints ni traces |
| *Tool calling* con el SDK de OpenAI; sin `bind_tools` ni `ToolNode` | Sin LangChain; las tools son nodos y el orden queda en el trace |
| Un identificador que no está escrito en la pregunta se descarta | El modelo no puede inventar qué consultar |
| Datos operativos redactados por código | No se inventan ni salen hacia el gateway, salvo la categoría de la incidencia en las preguntas mixtas |
| Router sin reintentos | El gateway limita a 40 peticiones/min y pide esperar 60 s |
| `httpx2` de desarrollo a dependencia directa | Ya instalado por `openai` |
| Los estados nuevos de un trace necesitan migración en PostgreSQL | El `CHECK` no existe en SQLite; un test compara ambos |

## Decisiones técnicas del servidor MCP con OAuth

Rama `feature/mcp-oauth-tools` (2026-12-28). Diseño y motivos: `mcps/trackflow-mcp/README.md` (§4, §7 y §11) y
`docs/agent/langgraph-agent.md` §10.

| Decisión | Motivo |
| --- | --- |
| Proyecto uv propio, separado de `services/api` | FastMCP 4 usa `mcp` 2.x y `langchain-mcp-adapters`, `mcp` 1.x |
| `mcpauth` **0.2.0b1** fijada, con la comprobación de tokens propia en `auth.py` | La estable no publica los metadatos del recurso. La beta acepta tokens sin `exp` y no dice qué scope falta |
| Un scope por acción: `incidents:read`, `incidents:write`, `incidents:manage`, `inventory:read` | Mínimo privilegio |
| Cuenta de servicio hacia la API; el token del cliente no se reenvía | Lo exige MCP. La API no sabe qué persona hay detrás; el registro del servidor, sí |
| Lista cerrada de método y ruta en el transporte HTTP | El inventario es de solo lectura aunque se añada una tool por error |
| Sin sesiones, respuestas JSON y *keep-alive* de 75 s | Identidad por petición. Los 5 s de uvicorn cortaban conexiones detrás de un túnel |
| El agente solo usa MCP, con identidad propia y permisos de lectura (`app/agent/mcp_client.py`) | Una sola vía; no puede escribir |
| Proveedor OAuth de pruebas: Keycloak 26.8.4, sin tocar `docker-compose.yml` | Estándar y gratuito; Docker requiere confirmación |

## Decisiones técnicas de la memoria del agente (Hito 8, Parte 1, MEM-092)

Rama `feature/agent-memory` (2027-01-01). Diseño, alternativas y motivos: `docs/agent/agent-memory.md`.

| Decisión | Motivo |
| --- | --- |
| Memoria episódica clave-valor en tres tablas de `DATABASE_URL`, no Redis, VectorDB, grafo ni *fine-tuning* | Autorización, recuerdo y registro en una transacción; sin servicios ni dependencias nuevas |
| Nunca se escribe en `trackflow_knowledge`, y los recuerdos no entran en los prompts del RAG ni del router | Requisito del hito; un recuerdo no puede dar órdenes |
| `commit_memory()` es la única escritura y exige un `APPROVE` explícito, comprobado por código | El modelo no puede aprobar por el usuario: en las pruebas reales lo intentó dos veces |
| Una edición es otra propuesta con su propia aprobación; solo una pendiente por usuario y conversación (índice único parcial) | Se guarda exactamente lo que se ha leído |
| Clave por asunto (`carrier_rule:seur:es`) y caducidad por categoría (180, 14 y 365 días) | Consolidación que sugiere el BRIEFING; los plazos los fija el proyecto |
| Registro de solo inserción con *triggers*; RLS y sin permisos, tampoco para `service_role` | Auditoría que la aplicación no puede alterar; datos privados de cada usuario |
| Identidad del token en `AgentContext`; sin usuario, el grafo se comporta como antes | No llega al estado, los checkpoints, los traces ni los prompts |

## Decisiones técnicas de los guardrails del agente (Hito 8, Parte 2, SEC-114)

Rama `feature/agent-guardrails` (2027-01-01). Diseño, pruebas y limitaciones: `docs/agent/agent-guardrails.md`.

| Decisión | Motivo |
| --- | --- |
| Cuatro nodos en el mismo grafo (`guard_input`, `refuse_request`, `answer_casually`, `guard_output`); paquete propio `app/agent/guardrails/` | Se prueba aparte y ninguna respuesta llega al final sin pasar por él |
| Primero reglas, que solo bloquean, y después el modelo, que no puede desbloquear | Las reglas son repetibles; el modelo entiende lo que no tiene una forma fija. Dar por bueno un mensaje por sus palabras dejaba pasar ataques |
| Sin clasificación no se pasa: `guard_failed` → 503 | Dejar pasar cuando falla el modelo sería la forma de saltárselo |
| Mensaje de sistema constante; documentos y pregunta, en JSON en el mensaje de usuario (`generate_answer(build=…)`) | El contenido externo no puede convertirse en instrucciones |
| Rechazos con texto fijo y sin preguntas de sí o no | Repetibles, y un «sí» posterior no aprueba un recuerdo pendiente |
| Sin `status` nuevo: un rechazo es `no_context`, y el motivo va en el trace (formato 5) | No cambia el contrato de la API ni pide una migración |
| Todo pedido concreto se deniega por autorización | Ninguna fuente dice de quién es un envío |
| Contadores calculados desde `agent_traces`, con una consola | Sin tabla, endpoint ni dependencia nuevos |

## Decisiones técnicas de la recepción de RFPs (Hito 9, Parte 1)

Rama `feature/rfp-intake` (2027-01-02). Diseño, contrato del handoff, pruebas y limitaciones:
`docs/agentic-workflows/rfp-intake.md`.

| Decisión | Motivo |
| --- | --- |
| Grafo en `data/pipelines/rfp_intake/`, separado del agente de soporte; contratos, tablas y ficheros en `services/api/app/rfp/` | Lo exige el hito. El worker importa el grafo de forma perezosa y la API no lo importa |
| El Celery y el Redis que ya había, con una tarea propia que solo recibe `ticket_id` | Sin cola ni servicio nuevos; el estado está en PostgreSQL |
| Dos estados por ticket: `status` (negocio, los tres del CONTEXT) y `processing_state` (ejecución) | Un fallo técnico no es un descarte ni un análisis completo. Los `CHECK` de la base impiden mezclarlos |
| Sin checkpointer: cada nodo guarda su resultado y un reintento salta lo hecho | Un checkpointer sería una segunda fuente de verdad |
| El ticket guarda el `task_id` de la única tarea que puede escribir | Un mensaje repetido o antiguo no hace nada, y dos reintentos a la vez no se pisan |
| El modelo propone y el código comprueba: citas literales, cifras presentes en su cita, moneda por país y responsables | Ningún dato entra solo porque lo diga el modelo |
| Solo se descarta con una decisión firme; lo dudoso sigue con `needs_review` | Perder a un cliente es peor que analizar un documento de más |
| Las tablas del PDF se leen con pdfplumber | MarkItDown separaba las columnas de la RFP formal de muestra |
| Legibilidad solo en inglés y desde 100 palabras | Las escalas están calibradas para inglés |
| `SelectorCsv` pasa a ser `SelectorFichero`, común a incidencias y RFP | Un solo componente para subir ficheros |
| En Docker, `backend` escribe solo en `data/raw/rfps/`; el resto de `data/` sigue en solo lectura | Tiene que guardar el PDF que lee el worker. Cambio de `docker-compose.yml` aprobado por el desarrollador |
| Si el modelo devuelve una fecha o un presupuesto sin su cifra, el código pone la fecha validada o la cita | A veces respondía con el nombre del campo, y el resumen decía que no había fecha |

## Restricciones y cosas que el agente NO debe cambiar unilateralmente

- `CONTEXT.es.md` y `CONTEXT-trackflow.es.md` (fuente de verdad del negocio).
- Versiones mayores de `next`, `react`, `tailwindcss`, `typescript`, `eslint` (alineadas con el tracker).
- El framework/estilo de cada app existente (`landing` estática, `script-automatizacion`, tracker).
- La identidad visual (fuentes, paleta, logo) y el idioma base (español).
- La estructura de carpetas de primer nivel y su responsabilidad.
- `packages/shared` (`dist/` versionado; cambios de tipos afectan a hitos previos).
- Secretos, `.env*` (solo `.env.example` se versiona), credenciales, despliegue, DNS/dominios `rubenlosada.com`.
- Añadir CI/CD, workspace raíz o backend: requiere confirmación. Docker ya existe (ver arriba); cambiar su
  arquitectura, publicar puertos fuera de `127.0.0.1` o tocar el VPS también requiere confirmación.
