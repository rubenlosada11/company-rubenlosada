"""Solicitudes de propuesta (RFP): tickets, persistencia y ficheros (Hito 9, Parte 1).

Reglas de negocio: `CONTEXT-agentic-workflows.es.md`. Diseño: `docs/agentic-workflows/rfp-intake.md`.

- `contracts.py`: lo que se guarda y se intercambia (clasificación, metadatos, análisis por departamento y *handoff*).
- `tables.py`: modelos SQLModel y motor. `store.py`: lecturas de la API y escrituras de la API y del worker.
- `files.py`: validación y guardado de los PDF.
- `schemas.py`: respuestas HTTP. `runner.py`: carga perezosa del grafo.

El grafo y los agentes no están aquí sino en `data/pipelines/rfp_intake/`, que importa estos contratos.
"""
