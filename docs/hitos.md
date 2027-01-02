# Hitos completados — TrackFlow

Registro de los hitos entregados en este proyecto transversal, con sus carpetas y demos públicas. Contexto de
negocio completo en [`CONTEXT.es.md`](../CONTEXT.es.md) y [`CONTEXT-trackflow.es.md`](../CONTEXT-trackflow.es.md).

## Hito 1 — Sitio Web Público

| | |
| --- | --- |
| Carpetas | [`uis/landing/`](../uis/landing/), [`uis/landing/formulario/`](../uis/landing/formulario/) |
| Descripción | Landing comercial de TrackFlow (servicios, cobertura US/ES, contacto) + formulario de captación de leads con validación completa en cliente, Tailwind compilado localmente, Schema.org. |
| Demo pública | [landingtrackflow.rubenlosada.com](https://landingtrackflow.rubenlosada.com/) |
| Detalle | [`uis/landing/README.md`](../uis/landing/README.md) |

## Hito 2 — Scripts de automatización y procesamiento de datos

| | |
| --- | --- |
| Carpetas | [`packages/shared/`](../packages/shared/) (tipos y utilidades), [`uis/script-automatizacion/`](../uis/script-automatizacion/) (interfaz de prueba manual) |
| Descripción | Modelado de las entidades de dominio de TrackFlow (`Carrier`, `Client`, `Shipment`, `ReturnRequest`) y utilidades TypeScript puras y tipadas: filtrado multicriterio, ordenamiento inmutable, búsqueda lineal y binaria, agregaciones/reportes de negocio (coste por kg, tasa de entrega a tiempo, devoluciones por motivo, clientes a renovar) y validaciones con `{ valid, errors[] }`. |
| Demo pública | [scriptsautotrackflow.rubenlosada.com](https://scriptsautotrackflow.rubenlosada.com/) |
| Detalle | [`packages/shared/README.md`](../packages/shared/README.md), [`uis/script-automatizacion/README.md`](../uis/script-automatizacion/README.md) |

## Hito 3 — Talent Pipeline Tracker

| | |
| --- | --- |
| Carpeta | [`uis/talent-pipeline-tracker/`](../uis/talent-pipeline-tracker/) |
| Descripción | Aplicación Next.js (App Router, TypeScript, Tailwind, sin librerías de estado externas) para People & Talent: listado de candidaturas con filtros por estado/etapa (query params) y búsqueda en cliente, detalle con cambio de estado/etapa y gestión de notas (crear/eliminar), y formularios de creación y edición. Consume directamente la API pública de [Talent Tracker](https://playground.4geeks.com/tracker/api/v1/docs) (`GET/POST/PUT/PATCH/DELETE /records`, notas). |
| Demo pública | [talent-pipeline-tracker.rubenlosada.com](https://talent-pipeline-tracker.rubenlosada.com/) |
| Detalle | [`uis/talent-pipeline-tracker/README.md`](../uis/talent-pipeline-tracker/README.md) |

## Hito 4 — Ingeniería impulsada por IA

| | |
| --- | --- |
| Carpetas | [`memory-bank/`](../memory-bank/), [`AGENTS.md`](../AGENTS.md), [`.agents/`](../.agents/), [`uis/website/`](../uis/website/), [`uis/backoffice/`](../uis/backoffice/) |
| Descripción | Infraestructura para agentes de programación: memory bank (`projectbrief`, `techContext`, `progress`), protocolo `AGENTS.md` (lectura inicial, flujo previo a cada commit, áreas que requieren confirmación), regla `project-conventions` (`scope: always`) y skill `validate-delivery` con dos scripts de comprobación. Además, dos aplicaciones Next.js independientes derivadas de `CONTEXT.es.md`: web corporativa pública (`website`, puerto 3001) y aplicación interna (`backoffice`, puerto 3002). Sin backend. |
| Demo pública | Website: [websitetrackflow.rubenlosada.com](https://websitetrackflow.rubenlosada.com/) · Backoffice: [backofficetrackflow.rubenlosada.com](https://backofficetrackflow.rubenlosada.com/) |
| Detalle | [`memory-bank/progress.md`](../memory-bank/progress.md), [`uis/website/README.md`](../uis/website/README.md), [`uis/backoffice/README.md`](../uis/backoffice/README.md) |

## Hito 5 — Gestión de inventario backend

| | |
| --- | --- |
| Carpeta | [`services/api/`](../services/api/) (`/inventory`) y [`uis/backoffice/`](../uis/backoffice/) (`/inventory/…`) |
| Descripción | API de inventario unificada de los almacenes de Los Ángeles y Zaragoza (ticket TRK-0341): SKUs, recepciones de mercancía (`StockEntry`) y salidas por despacho o pérdida (`StockExit`) con **SQLModel** (SQLite en local, preparada para PostgreSQL/Supabase con `DATABASE_URL`). El stock nunca se guarda: se calcula como entradas menos salidas y **por almacén**; ninguna salida puede dejarlo en negativo. Autenticación JWT existente (usuarios en TinyDB) y datos semilla con `uv run seed-inventory`. Interfaz de operaciones en el backoffice: productos con indicadores de stock, registro de entradas y de salidas (con stock reactivo y aviso de stock insuficiente) e historial de movimientos de solo lectura. |
| Demo pública | — (API solo en local) |
| Detalle | [`docs/inventario.md`](./inventario.md), [`services/api/README.md`](../services/api/README.md#inventario-hito-5) |

## Hito 6 — Mejora del Pipeline: Subflows, Tests y Dashboard de Negocio

| | |
| --- | --- |
| Carpeta | [`data/pipelines/`](../data/pipelines/), [`data/process/weekly_performance/`](../data/process/weekly_performance/), [`tests/pipelines/`](../tests/pipelines/) y [`uis/backoffice/`](../uis/backoffice/) (`/reporting`) |
| Descripción | Parte 3 de 3 del proyecto de data pipelines (Reporte Semanal de Desempeño por Almacén y Cliente, BRIEFING [`CONTEXT-datapipelines.es.md`](../CONTEXT-datapipelines.es.md)). El flow de Prefect 3 pasa a coordinar **subflows** de extracción, transformación y carga (más dos opcionales con `return_state=True`); la transformación tiene una task por KPI (Volumen de entrada, Throughput de salida, Frecuencia de quiebre de stock, Tasa de discrepancia) sobre funciones puras; tests unitarios de esas tasks sin base, red ni servidor de Prefect; la línea de comandos `python data/pipelines/pipeline.py` se conserva. Dashboard de negocio para dirección en el backoffice (`/reporting`) que consume el endpoint existente `GET /reporting/weekly-warehouse-client-performance`, con evolución semanal y aviso de frescura del dato. |
| Demo pública | — (API solo en local) |
| Detalle | [`data/pipelines/PIPELINE_DESIGN.md`](../data/pipelines/PIPELINE_DESIGN.md#19-hito-6--subflows-tests-unitarios-y-dashboard-de-negocio) (§19), [`docs/reporting/weekly-performance-pipeline.md`](./reporting/weekly-performance-pipeline.md) y [`uis/backoffice/README.md`](../uis/backoffice/README.md#qué-muestra-la-ruta-reporting) |

## Hito 7 — RAG y Base de Conocimiento

| | |
| --- | --- |
| Carpeta | [`data/process/rag.py`](../data/process/rag.py), [`data/pipelines/rag.py`](../data/pipelines/rag.py), [`services/api/`](../services/api/) (`/knowledge`), [`uis/backoffice/`](../uis/backoffice/) (`/conocimiento`), [`tests/pipelines/test_rag.py`](../tests/pipelines/test_rag.py) y [`docs/company-knowledge-base/`](./company-knowledge-base/) |
| Descripción | Asistente para el equipo Comercial (BRIEFING [`CONTEXT-training-rag.md`](../CONTEXT-training-rag.md)) que responde con la voz de un vendedor de TrackFlow a partir de cuatro documentos internos (SLA de entrega, devoluciones, transportistas y tarifas de almacenamiento). RAG modular sin frameworks de orquestación: chunking semántico (14 chunks), embeddings y generación con dos modelos distintos del gateway LLM de 4Geeks, Qdrant (`trackflow_knowledge`, coseno, indexación idempotente), umbral de similitud con respuesta honesta sin contexto, `POST /knowledge/query` (solo `{answer}`) e interfaz en el backoffice. Recall@3 = 1,000 en 16 preguntas de evaluación. |
| Demo pública | — (API solo en local) |
| Detalle | [`docs/rag/rag-design.md`](./rag/rag-design.md) |

## Hito 8 — Memoria y Auto-mejora de Agentes (Parte 1)

| | |
| --- | --- |
| Carpeta | [`services/api/app/agent/memory/`](../services/api/app/agent/memory/) (`/agent`), [`services/api/migrations/`](../services/api/migrations/), [`data/eval/agent/`](../data/eval/agent/) y [`scripts/`](../scripts/) |
| Descripción | Memoria persistente para el agente de soporte (ticket MEM-092, BRIEFING [`CONTEXT-memory.es.md`](../CONTEXT-memory.es.md)). El agente de LangGraph detecta las correcciones que merecen recordarse, las propone al final de su respuesta y solo las guarda si el usuario lo aprueba de forma expresa; en otra conversación las muestra aparte de la documentación. Memoria clave-valor por usuario en tres tablas propias (SQLite en local, Supabase), independiente del RAG, con registro de solo inserción, consolidación por asunto, caducidad y bloqueo de datos prohibidos. Con el modelo real: 18 de 18 escenarios, 0 propuestas prohibidas y 0 falsas aprobaciones. |
| Demo pública | — (API solo en local, sin interfaz todavía) |
| Detalle | [`docs/agent/agent-memory.md`](./agent/agent-memory.md) y [`docs/agent-memory-evidence.md`](./agent-memory-evidence.md) |

## Hito 8 — Aseguramiento de Agentes: Harness y Guardrails (Parte 2)

| | |
| --- | --- |
| Carpeta | [`services/api/app/agent/guardrails/`](../services/api/app/agent/guardrails/) (`/agent`), [`services/api/tests/guardrails/`](../services/api/tests/guardrails/), [`data/eval/agent/`](../data/eval/agent/) y [`scripts/`](../scripts/) |
| Descripción | Protección del agente de soporte (ticket SEC-114, BRIEFING [`CONTEXT-harnessing.es.md`](../CONTEXT-harnessing.es.md)). El mismo agente de LangGraph clasifica cada mensaje antes de tocar la memoria, los documentos o las herramientas: contesta breve a una charla y vuelve a TrackFlow, y rechaza el uso personal, los intentos de cambiar sus instrucciones y la información protegida (pedidos, tarifas negociadas, ubicaciones, política de otro país). Los documentos y los datos de MCP se tratan como datos, toda respuesta generada pasa un control de salida y cada activación queda registrada sin el mensaje. Con el modelo real: 99,0 % de los mensajes prohibidos rechazados y 99,1 % de los legítimos admitidos; con mensajes nuevos, 44 de 46 y 38 de 40. No demuestra que sea infranqueable: las limitaciones están en el documento de diseño. |
| Demo pública | — (API solo en local, sin interfaz todavía) |
| Detalle | [`docs/agent/agent-guardrails.md`](./agent/agent-guardrails.md) |

## Hito 9 — Flujo Agéntico de RFPs: Recepción y Enrutamiento (Parte 1)

| | |
| --- | --- |
| Carpeta | [`data/pipelines/rfp_intake/`](../data/pipelines/rfp_intake/), [`services/api/app/rfp/`](../services/api/app/rfp/) (`/api/rfps`), [`services/api/migrations/`](../services/api/migrations/), [`uis/backoffice/`](../uis/backoffice/) (`/rfps`) y [`tests/pipelines/`](../tests/pipelines/) |
| Descripción | Recepción de solicitudes de propuesta para Ventas (BRIEFING [`CONTEXT-agentic-workflows.es.md`](../CONTEXT-agentic-workflows.es.md)). Se sube el PDF al backoffice, la API responde 202 y un worker de Celery ejecuta un grafo de LangGraph propio: conversión a Markdown, clasificación, metadatos, reparto, análisis de los departamentos en paralelo y síntesis. Ventas ve qué pide el cliente, qué tiene que pedir a cada departamento y a quién, y qué falta por preguntar. El modelo propone y el código comprueba citas y cifras. Todo queda en cuatro tablas de PostgreSQL, con un handoff versionado para la Parte 2. Con los tres PDF de muestra y el modelo real, los tres resultados son los esperados. |
| Demo pública | — (solo en local; el Compose de producción no tiene Redis ni worker) |
| Detalle | [`docs/agentic-workflows/rfp-intake.md`](./agentic-workflows/rfp-intake.md) |
