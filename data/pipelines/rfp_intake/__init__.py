"""Análisis agéntico de RFP (Hito 9, Parte 1): de un PDF a un resultado que Ventas puede usar.

Diseño: `docs/agentic-workflows/rfp-intake.md`. Es un grafo propio, independiente del agente de soporte (`services/api/app/agent/`).

- `graph.py`: grafo de LangGraph y punto de entrada, `run_rfp_intake`.
- `state.py`: estado compartido. `nodes.py`: los pasos; guardan cada resultado en cuanto lo tienen.
- `document.py`: PDF → Markdown, y su división en bloques citables. `metrics.py`: tamaño, coste y legibilidad.
- `evidence.py`: comprueba citas y cifras contra el documento. `llm.py`: llamadas al modelo con salida estructurada.
- `classifier.py`, `metadata.py`, `orchestrator.py`, `workers/` y `synthesizer.py`: un agente cada uno.
- `departments.py`: departamentos y responsables oficiales del CONTEXT.

La persistencia no está aquí: la recibe de `app.rfp.store`. Lo ejecuta un worker de Celery (`app/tasks/rfp.py`).
"""
