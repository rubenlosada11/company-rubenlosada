# Carpeta `data/pipelines`

Esta carpeta agrupa **todos los pipelines de datos del monorepo** relacionados con la compañía: procesos de ingesta, ETL/ELT, limpieza, transformación y carga hacia sistemas analíticos o de producción.

Cada subcarpeta o archivo dentro de `data/pipelines/` debe representar **un pipeline o conjunto de jobs** (por ejemplo `sales-etl`, `telemetry-stream`, `customer-segmentation`) e incluir la configuración necesaria (scripts, orquestación, conectores, esquemas, etc.).

- **Propósito principal**: unificar en un único lugar la lógica de movimiento y transformación de datos que soporta las aplicaciones y analíticas de la compañía.
- **Recomendación**: documenta aquí los pipelines que vayas añadiendo, describiendo su objetivo, orígenes/destinos de datos, dependencias y cómo ejecutarlos en desarrollo, pruebas y producción.

## Pipelines actuales

### Reporte Semanal de Desempeño por Almacén y Cliente (Prefect 3)

- **Punto de entrada:** [`pipeline.py`](./pipeline.py) — flow principal `weekly-warehouse-client-performance`, que
  coordina los subflows de extracción (`extract-weekly-inventory-events`), transformación
  (`compute-weekly-warehouse-client-kpis`, una task por KPI) y carga (`load-weekly-warehouse-client-performance`), más
  dos opcionales (`observe-source-health`, `export-eval-snapshot`); y `weekly-warehouse-client-performance-preview`
  (`--dry-run`). Hito 6: PIPELINE_DESIGN §19.
- **Etapas con entrada/salida:** [`weekly_performance/`](./weekly_performance/) (extract, observe, load, snapshot de
  evaluación). **Transformaciones puras:** [`../process/weekly_performance/`](../process/weekly_performance/).
- **Origen → destino:** `telemetry_events` (solo lectura) → `reporting.weekly_warehouse_client_performance` (upsert
  sobre `unique (warehouse, client_id, week_start)`) + `reporting.pipeline_runs` (registro de ejecuciones).
- **Diseño:** [`PIPELINE_DESIGN.md`](./PIPELINE_DESIGN.md) (la §18 describe la implementación con Prefect). Operación:
  [`docs/reporting/weekly-performance-pipeline.md`](../../docs/reporting/weekly-performance-pipeline.md).
- **Ejecución** (desde la raíz; Prefect está instalado en el entorno de `services/api`):

  ```powershell
  uv run --project services/api --env-file services/api/.env python data/pipelines/pipeline.py
  uv run --project services/api --env-file services/api/.env python data/pipelines/pipeline.py --dry-run
  ```

  Con el entorno virtual de `services/api` activado basta `python data/pipelines/pipeline.py`.
- **Tests:** unitarios de las tasks de KPI en [`tests/pipelines/test_pipeline.py`](../../tests/pipelines/test_pipeline.py)
  (`uv run --project services/api python -m pytest tests/pipelines/test_pipeline.py -v` desde la raíz; sin base, red
  ni servidor de Prefect) e integración en `services/api/tests/reporting/` (`uv run pytest tests/reporting` desde
  `services/api`).
- **Dónde quedan los KPIs:** `reporting.weekly_warehouse_client_performance` (los sirve
  `GET /reporting/weekly-warehouse-client-performance` y los muestra el backoffice en `/reporting`).

### Base de conocimiento RAG — recuperación y generación (Hito 7)

- **Módulo:** [`rag.py`](./rag.py) — `retrieve(query, *, k=5, min_score=0.40)` (búsqueda en Qdrant + umbral de
  similitud), `generate_answer(question, context)` (prompt con la voz del equipo Comercial + modelo de generación del
  gateway de 4Geeks) y `query(question)`, que es literalmente `retrieve()` + `generate_answer()`. Lo usa
  `POST /knowledge/query` de la API. Preparación del corpus, `embed()` e indexación:
  [`../process/rag.py`](../process/rag.py).
- **Diseño:** [`docs/rag/rag-design.md`](../../docs/rag/rag-design.md). **Tests:**
  `uv run --project services/api python -m pytest tests/pipelines/test_rag.py -v` desde la raíz.

### Recepción y enrutamiento de RFPs (Hito 9, Parte 1)

- **Carpeta:** [`rfp_intake/`](./rfp_intake/) — grafo de LangGraph que convierte una RFP en PDF a Markdown, decide si es una
  solicitud de un cliente, extrae sus metadatos, la reparte solo entre los departamentos necesarios y consolida qué debe pedir
  Ventas a cada uno. Es independiente del agente de soporte.
- **Origen → destino:** `data/raw/rfps/` → `data/process/rfps/` (Markdown) y las tablas `rfp_*` de `DATABASE_URL`.
- **Ejecución:** no tiene línea de comandos. La lanza la tarea de Celery `rfp.process_ticket` al subir un PDF en el backoffice
  (`/rfps`). Las tablas y los contratos están en [`services/api/app/rfp/`](../../services/api/app/rfp/).
- **Diseño:** [`docs/agentic-workflows/rfp-intake.md`](../../docs/agentic-workflows/rfp-intake.md). **Tests** (sin red), desde la
  raíz:

  ```powershell
  uv run --project services/api python -m pytest tests/pipelines/test_rfp_document.py tests/pipelines/test_rfp_agents.py tests/pipelines/test_rfp_graph.py
  ```

### Predicción de ventas — modelo de regresión (Random Forest)

- **Carpeta:** [`sales_forecast/`](./sales_forecast/) — entorno uv propio (`pyproject.toml` + `uv.lock`) y
  [README](./sales_forecast/README.md) con el informe completo (datos, split 8/2 años, features, algoritmo, métricas,
  visualización y limitaciones). BRIEFING: [`CONTEXT-sales-forecasting.es.md`](../../CONTEXT-sales-forecasting.es.md).
- **Origen → destino:** `data/raw/trackflow_sales.csv` (solo lectura) → `data/eval/sales_forecast/` (métricas,
  predicciones y figuras). Sin base de datos ni Prefect.
- **Código:** funciones puras en [`../process/sales_forecast/`](../process/sales_forecast/); script
  [`scripts/train_sales_forecast.py`](../../scripts/train_sales_forecast.py).
- **Evaluación formal** (validación cruzada temporal, curva de aprendizaje y diagnóstico):
  [`scripts/evaluate_sales_forecast.py`](../../scripts/evaluate_sales_forecast.py) → informe
  [`data/eval/evaluation_report.md`](../eval/evaluation_report.md) y `data/eval/learning_curve.png`.
- **Ejecución y tests** (desde la raíz):

  ```powershell
  uv run --project data/pipelines/sales_forecast python scripts/train_sales_forecast.py
  uv run --project data/pipelines/sales_forecast python -m pytest tests/pipelines/test_sales_forecast.py -v
  uv run --project data/pipelines/sales_forecast python scripts/evaluate_sales_forecast.py
  uv run --project data/pipelines/sales_forecast python -m pytest tests/pipelines/test_sales_forecast_evaluation.py -v
  ```
