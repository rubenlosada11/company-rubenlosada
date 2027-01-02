# Carpeta `data/raw`

Esta carpeta está pensada para almacenar **datos en bruto** (raw) relacionados con la compañía: dumps, exports, archivos de ejemplo, muestras de eventos, o datasets sin transformar.

- **Propósito principal**: servir como zona de aterrizaje o referencia de datos originales antes de ser procesados por pipelines.
- **Recomendación**: documenta el origen de cada dataset, formato, tamaño esperado, consideraciones de privacidad/PII y cómo se versiona (idealmente evitando subir datos sensibles al repositorio).

## Contenido generado (ignorado en git)

- `prefect-results/` — resultados cacheados de la task `transform-weekly-kpis` del pipeline semanal
  ([`data/pipelines/pipeline.py`](../pipelines/pipeline.py)): ficheros intermedios con caducidad de 1 día. Se pueden
  borrar en cualquier momento (la siguiente ejecución recalcula). Ruta configurable con
  `PREFECT_RESULTS_LOCAL_STORAGE_PATH`.
- `telemetry_YYYY-MM-DD.csv` — copia diaria de `telemetry_events` (eventos de ese día en UTC) que escribe el proceso
  nocturno [`scripts/nightly_export.py`](../../scripts/nightly_export.py). Es un backup de auditoría y recuperación:
  ningún pipeline lo lee. Nunca se sobrescribe; contiene seudónimos de usuario y de sesión (no se sube al repositorio).
  Los `.telemetry_*.tmp` son temporales de escritura que el proceso borra.

- `rfps/<ticket_id>.pdf` — solicitudes de propuesta (RFP) subidas desde el backoffice, tal como se recibieron (Hito 9). **Son
  documentos de clientes.** Nunca se sobrescriben, y borrarlos impide reintentar su análisis. Diseño:
  [`docs/agentic-workflows/rfp-intake.md`](../../docs/agentic-workflows/rfp-intake.md).

## Datasets versionados

- `trackflow_sales.csv` — ingresos mensuales consolidados de TrackFlow, 2016-01 a 2025-12 (120 filas; columnas `month`,
  `revenue_eur`, `shipments_processed`, `avg_revenue_per_shipment_eur`, `market`). **Origen:** CSV oficial del syllabus de
  AI Engineering de 4Geeks (`content/contexts/sales-forecasting/trackflow/`), copiado sin cambios; descrito en
  [`CONTEXT-sales-forecasting.es.md`](../../CONTEXT-sales-forecasting.es.md). Datos ficticios y agregados, sin datos
  personales. **Solo lectura:** el modelo de predicción de ventas comprueba su huella SHA-256 (con finales de línea
  normalizados a LF) en cada ejecución y en los tests; ningún proceso lo escribe.
