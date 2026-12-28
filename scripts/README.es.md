# Carpeta `scripts`

Esta carpeta contiene **scripts auxiliares** del monorepo: automatizaciones de desarrollo, utilidades de mantenimiento, tareas repetitivas (setup, lint, migraciones, generación de datos, etc.) y tooling interno.

- **Propósito principal**: agrupar herramientas de soporte que no pertenecen a una app/agente/pipeline específico, pero facilitan el trabajo del equipo.
- **Recomendación**: documenta cada script (qué hace, parámetros, requisitos, ejemplos de uso) y procura que sean reproducibles (y seguros) en distintos entornos.

## Analizador de incidencias

CLI del analizador del CSV de incidencias de CX ([`CONTEXT-incidencias.es.md`](../CONTEXT-incidencias.es.md)). La
validación, las métricas y la exportación viven en [`packages/analisis-incidencias`](../packages/analisis-incidencias/README.md),
que el script importa desde `src/` sin instalarlo. Solo necesita Python ≥ 3.11 (biblioteca estándar).

| Fichero | Qué es |
| --- | --- |
| [`analyze.py`](./analyze.py) | Informe en consola y exportación opcional a `results.csv` (una fila por métrica) |
| [`incidents-trackflow.csv`](./incidents-trackflow.csv) | CSV de prueba del ejercicio (100 filas; datos ficticios) |
| [`tests/`](./tests/) | Tests de la CLI y del contrato con los valores esperados del CONTEXT |

En Windows PowerShell, desde la raíz del repo (un comando por línea):

```powershell
cd scripts
python analyze.py incidents-trackflow.csv
```

- Al terminar pregunta `¿Deseas exportar los resultados a CSV? [s / n]` (acepta `s`, `sí`, `si`, `y`, `n`, `no`; con
  Ctrl+C o fin de entrada termina sin exportar). `-o/--output` cambia el fichero de destino; `scripts/results.csv`
  está en `.gitignore`.
- Códigos de salida: `0` correcto, `1` error (fichero que no existe o no se puede leer, CSV no procesable, fallo al
  escribir la exportación o error imprevisto), `2` falta el argumento. Los errores se escriben en stderr, sin trazas.
- Nunca muestra ni exporta `customer_email`: los inválidos se identifican por línea e `incident_id`.

Tests, desde la raíz del repo: `python -m pytest scripts/tests packages/analisis-incidencias/tests`. Documentación
completa (API, backoffice, reglas y decisiones): [`docs/analizador-incidencias.md`](../docs/analizador-incidencias.md).
Captura de la salida en consola (tres partes): [1](./screenshots/screenshot%20script%20consola1.png),
[2](./screenshots/screenshot%20script%20consola2.png) y [3](./screenshots/screenshot%20script%20consola3.png).

## Seed del gestor de incidencias

[`seed_incidents.py`](./seed_incidents.py) carga el CSV histórico [`incidents-trackflow.csv`](./incidents-trackflow.csv)
en la base del gestor de incidencias (`services/api/db/incidents.json`), con los mapeos de
[`CONTEXT-gestor-incidencias.es.md`](../CONTEXT-gestor-incidencias.es.md). Valida cada fila con la misma lógica que el
analizador, la pasa por el modelo de la API y descarta e informa de las que no valen.

A diferencia de `analyze.py`, necesita el entorno de la API (TinyDB y los modelos). Desde la **raíz del repo**, con la
API parada:

```powershell
uv run --project services/api python scripts/seed_incidents.py
```

- Resultado con el CSV de prueba: 100 filas leídas, 95 válidas e insertadas, 5 inválidas. Es idempotente: la segunda
  ejecución da 0 insertadas y 95 duplicadas.
- Admite la ruta de otro CSV como argumento. `INCIDENTS_DB_PATH` cambia el fichero de la base.
- Códigos de salida: `0` correcto, `1` error del CSV, de escritura o de la base de datos (fichero ilegible o JSON
  corrupto: indica cuál y por qué), `2` falta el entorno de la API (p. ej. al ejecutarlo con el Python del sistema).
  Los errores se escriben en stderr, sin trazas.
- No imprime ni guarda `customer_email`.

Sus tests están en [`services/api/tests/test_seed_incidents.py`](../services/api/tests/test_seed_incidents.py), porque
necesitan TinyDB (`uv run pytest -q` desde `services\api`). Documentación completa:
[`docs/gestor-incidencias.md`](../docs/gestor-incidencias.md).

## Proceso nocturno de telemetría

[`nightly_export.py`](./nightly_export.py) (ticket DEV-53) es un proceso **independiente de la API** pensado para el
`cron` de las 02:00 UTC: exporta los eventos de `telemetry_events` del día anterior en UTC (o de
`TARGET_DATE=YYYY-MM-DD`) a `data/raw/telemetry_YYYY-MM-DD.csv` (copia de auditoría, ignorada en git), lanza el pipeline
del Hito 6 (`data/pipelines/pipeline.py`) en un subprocess y registra cada ejecución en la tabla `job_runs`, con
idempotencia por fecha y un candado atómico en PostgreSQL. Necesita el entorno de la API y la migración
`services/api/migrations/20261115120000_job_runs.sql`. Desde la **raíz del repo**:

```powershell
uv run --project services/api --env-file services/api/.env python scripts/nightly_export.py
```

- Códigos de salida: `0` completada u omitida por estar ya completada, `1` fallida, `2` `TARGET_DATE` no válida, `75`
  omitida porque otra ejecución tiene el candado.
- Logs en stderr, una línea por evento con fecha UTC, job, fecha objetivo, id de ejecución y estado.

Sus tests están en [`services/api/tests/jobs/`](../services/api/tests/jobs/). Documentación completa (arquitectura,
estados, candado, cron, limitaciones): [`docs/telemetry/nightly-export.md`](../docs/telemetry/nightly-export.md).

## Evaluación del RAG (Hito 7)

[`evaluate_rag.py`](./evaluate_rag.py) mide **Recall@3** del retrieval sobre
[`data/eval/test-queries.json`](../data/eval/test-queries.json) con el ranking real (sin umbral) y, aparte, cuántos
chunks relevantes sobreviven a `min_score`; también resume el umbral sobre
[`data/eval/rag-threshold-queries.json`](../data/eval/rag-threshold-queries.json). Necesita Qdrant con la colección
indexada y el gateway de embeddings (no llama al modelo de generación). Escribe `data/eval/rag/retrieval_eval.json`;
sale con código `1` si Recall@3 < 0,80 o si el conjunto ya no señala los chunks que dice. Desde la raíz:

```powershell
uv run --project services/api --env-file services/api/.env python scripts/evaluate_rag.py
```

## Evals del agente de soporte (LangGraph)

[`record_agent_runs.py`](./record_agent_runs.py) ejecuta los casos de
[`data/eval/agent/cases.json`](../data/eval/agent/cases.json) con el agente real, evalúa sus traces y, si todos pasan, los
escribe en `data/eval/agent/reference_runs.json`, que evalúa sin red `tests/pipelines/test_agent_evals.py`. Necesita
Qdrant y los modelos del gateway. Las incidencias y el stock salen de una instancia de la API que arranca el propio script,
con bases temporales y los datos semilla. Si algún caso falla, sale con código `1` y no escribe nada.

[`evaluate_agent_routing.py`](./evaluate_agent_routing.py) mide si el agente elige bien las fuentes con las preguntas de
[`routing_cases.json`](../data/eval/agent/routing_cases.json) y escribe `routing_eval.json`. Solo necesita el gateway. No
lances los dos a la vez: comparten su límite de 40 peticiones por minuto. Desde la raíz:

```powershell
uv run --project services/api --env-file services/api/.env python scripts/record_agent_runs.py
uv run --project services/api --env-file services/api/.env python scripts/evaluate_agent_routing.py
```

## Modelo de predicción de ventas

[`train_sales_forecast.py`](./train_sales_forecast.py) entrena y evalúa el Random Forest que predice los ingresos
mensuales de TrackFlow ([`CONTEXT-sales-forecasting.es.md`](../CONTEXT-sales-forecasting.es.md)): lee
`data/raw/trackflow_sales.csv` en solo lectura, separa 2016–2023 (entrenamiento) y 2024–2025 (prueba), elige
hiperparámetros con validación temporal dentro del entrenamiento y escribe métricas, predicciones y figuras en
`data/eval/sales_forecast/`. Usa el entorno uv de [`data/pipelines/sales_forecast/`](../data/pipelines/sales_forecast/README.md).
Desde la raíz del repo:

```powershell
uv run --project data/pipelines/sales_forecast python scripts/train_sales_forecast.py
```

Opciones: `--data <csv>` y `--output-dir <carpeta>`. Código de salida `1` si el CSV no es el original o incumple el
BRIEFING. Informe completo en el README enlazado.

### Evaluación formal del modelo

[`evaluate_sales_forecast.py`](./evaluate_sales_forecast.py) evalúa ese mismo modelo sin cambiarlo (comprueba que lo
reconstruye idéntico): validación cruzada temporal con 5 pliegues anuales dentro de 2016–2023 y ventana expansiva, MAE
y RMSE de entrenamiento y validación con media ± desviación estándar, curva de aprendizaje temporal
(`data/eval/learning_curve.png`) y los resultados del informe [`data/eval/evaluation_report.md`](../data/eval/evaluation_report.md).
No lee los años de prueba (2024–2025). Mismo entorno:

```powershell
uv run --project data/pipelines/sales_forecast python scripts/evaluate_sales_forecast.py
```

Opciones: `--data <csv>` y `--output-dir <carpeta base>` (por defecto `data/eval`). Código de salida `1` si el CSV no es
el original o si el modelo reconstruido no coincide con el del proyecto anterior.
