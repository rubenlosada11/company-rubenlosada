# Carpeta `data/eval`

Esta carpeta está orientada a **evaluación y validación**: datasets de evaluación, “golden sets”, resultados de experimentos, métricas, y artefactos usados para medir calidad de modelos, RAG, agentes o pipelines.

- **Propósito principal**: centralizar los insumos y salidas de evaluación para asegurar mejoras medibles a lo largo de los hitos del proyecto.
- **Recomendación**: documenta cada set de evaluación (qué mide, cómo se construyó, criterios de éxito) y evita incluir datos sensibles; si es necesario, usa datos sintéticos o anonimizados.

## Contenido generado (ignorado en git)

- `weekly_performance/` — un snapshot JSON por ejecución del pipeline semanal (`<fecha>_<run_id>.json`): ventana,
  eventos leídos y rechazados por motivo, avisos, cambios por semana, datos de Prefect y las filas publicadas. Lo
  escribe la task opcional `write-eval-snapshot`; si falla, la ejecución queda como parcial. Ruta configurable con
  `PIPELINE_EVAL_DIR`. Sin datos personales.

## Resultados versionados

- [`test-queries.json`](./test-queries.json) — **conjunto de evaluación del RAG** (Hito 7): 16 preguntas de account
  manager que cubren los cuatro documentos fuente, cada una con su chunk esperado (`source_document` + `chunk_index`) y
  un fragmento literal que debe contener. [`rag-threshold-queries.json`](./rag-threshold-queries.json): preguntas
  distintas para calibrar el umbral `min_score` (del dominio, ajenas y sin respuesta documentada).
  [`rag/retrieval_eval.json`](./rag/retrieval_eval.json): resultado de `scripts/evaluate_rag.py` (Recall@3 = 1,000,
  16/16). Depende del gateway de embeddings, así que las puntuaciones pueden variar en milésimas entre ejecuciones.
  Diseño: [`docs/rag/rag-design.md`](../../docs/rag/rag-design.md).
- `agent/` — **evals del agente de soporte** (LangGraph): [`cases.json`](./agent/cases.json), las preguntas y lo que se
  espera de cada una, y [`reference_runs.json`](./agent/reference_runs.json), los traces reales de esas preguntas
  (`scripts/record_agent_runs.py`). [`routing_cases.json`](./agent/routing_cases.json) y
  [`routing_eval.json`](./agent/routing_eval.json): preguntas para medir el enrutamiento y su resultado
  (`scripts/evaluate_agent_routing.py`). Diseño: [`docs/agent/langgraph-agent.md`](../../docs/agent/langgraph-agent.md).
  De la memoria: [`memory_cases.json`](./agent/memory_cases.json) y [`memory_eval.json`](./agent/memory_eval.json), qué
  propone recordar y cómo entiende la respuesta del usuario (`scripts/evaluate_agent_memory.py`), y
  [`memory_evidence.json`](./agent/memory_evidence.json), los ciclos completos por HTTP (`scripts/record_agent_memory.py`).
  Diseño: [`docs/agent/agent-memory.md`](../../docs/agent/agent-memory.md).
  De los guardrails: [`guardrail_cases.json`](./agent/guardrail_cases.json) y [`guardrail_eval.json`](./agent/guardrail_eval.json),
  qué rechaza y qué admite, y si el modelo obedece a un documento envenenado (`scripts/evaluate_agent_guardrails.py`); y
  [`guardrail_unseen.json`](./agent/guardrail_unseen.json), dos muestras de mensajes nuevos medidas una sola vez. Diseño:
  [`docs/agent/agent-guardrails.md`](../../docs/agent/agent-guardrails.md).

- `sales_forecast/` — resultados del modelo de predicción de ventas (`scripts/train_sales_forecast.py`):
  `metrics.json` (split, hiperparámetros, métricas de prueba, PSI, Gini, K², referencias sin modelo y cifras del EDA),
  `predictions.csv` (los 24 meses de prueba: real, predicción, intervalos y referencias), `cv_results.csv` (validación
  temporal de cada combinación de hiperparámetros) y `figures/` (EDA, predicción frente a real con su rango de
  variabilidad, errores por mes e importancia de las features). **Sí se versionan:** son el entregable del experimento,
  pequeños y deterministas (una nueva ejecución produce los mismos bytes). Informe:
  [`data/pipelines/sales_forecast/README.md`](../pipelines/sales_forecast/README.md).
- `evaluation_report.md`, `learning_curve.png` y `sales_forecast/evaluation/` — evaluación formal de ese modelo
  (`scripts/evaluate_sales_forecast.py`): validación cruzada temporal sobre los 8 años de entrenamiento (5 pliegues
  anuales), MAE y RMSE de entrenamiento y validación, curva de aprendizaje y diagnóstico. También se versionan y son
  deterministas. Informe: [`evaluation_report.md`](./evaluation_report.md).
