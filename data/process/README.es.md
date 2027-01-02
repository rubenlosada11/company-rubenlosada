# Carpeta `data/process`

Esta carpeta contiene **datos procesados/intermedios** y/o artefactos derivados de los pipelines (por ejemplo: datasets limpios, features, agregados, tablas intermedias o resultados de transformaciones).

- **Propósito principal**: separar claramente los datos “raw” de los datos listos para análisis/modelado/consumo por apps.
- **Recomendación**: documenta qué pipeline genera cada artefacto, su esquema, periodicidad, y cómo se valida su calidad (checks, constraints, tests de datos).

## Contenido actual

- [`weekly_performance/`](./weekly_performance/) — **transformaciones reutilizables** del Reporte Semanal de Desempeño
  (código, no datos): reglas de calidad (`validate`), KPIs por almacén, cliente y semana ISO (`aggregate`) y la
  transformación completa con controles de coherencia, huella de los datos y versión del código para la caché de
  Prefect (`transform`). Funciones puras sobre DataFrames: sin base de datos ni Prefect. Las usa
  [`data/pipelines/pipeline.py`](../pipelines/pipeline.py).
- [`rag.py`](./rag.py) — **base de conocimiento RAG** (Hito 7): carga de los cuatro documentos fuente de
  `docs/company-knowledge-base/`, chunking semántico, `embed()` (modelo de embeddings del gateway de 4Geeks) y
  `setup()`, que indexa la colección Qdrant `trackflow_knowledge` de forma idempotente (IDs deterministas). Ejecución
  desde la raíz: `uv run --project services/api --env-file services/api/.env python -m data.process.rag`.
  [`rag_evaluation.py`](./rag_evaluation.py): Recall@k y efecto del umbral (funciones puras). Diseño:
  [`docs/rag/rag-design.md`](../../docs/rag/rag-design.md).
- [`sales_forecast/`](./sales_forecast/) — **funciones puras** del modelo de predicción de ventas (código, no datos):
  carga y validación del CSV (`dataset`), separación 8/2 años (`split`), features causales (`features`), predicción con
  un modelo ya entrenado (`forecast`), métricas (`metrics`), pliegues de validación cruzada temporal
  (`cross_validation`, el único que importa scikit-learn) y evaluación del modelo (`evaluation`). Sin gráficos; las usan
  [`scripts/train_sales_forecast.py`](../../scripts/train_sales_forecast.py) y
  [`scripts/evaluate_sales_forecast.py`](../../scripts/evaluate_sales_forecast.py) con el entorno de
  [`data/pipelines/sales_forecast/`](../pipelines/sales_forecast/README.md).

## Contenido generado (ignorado en git)

- `rfps/<ticket_id>/document.md` — RFP recibida, convertida a Markdown por
  [`data/pipelines/rfp_intake/`](../pipelines/rfp_intake/) (Hito 9). Es un documento de un cliente. Si se borra, un análisis sin
  terminar lo vuelve a crear a partir del PDF.
