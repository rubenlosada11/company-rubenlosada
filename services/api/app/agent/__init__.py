"""Agente de soporte con LangGraph (Partes 1 y 2). Diseño: `docs/agent/langgraph-agent.md`.

- `state.py`: estado mínimo y tipado del grafo.
- `nodes.py`: un nodo por responsabilidad; recuperación y generación llaman a `data/pipelines/rag.py`.
- `routing.py`: qué fuentes necesita la pregunta (*tool calling* del modelo de generación).
- `incidents_tool.py` e `inventory_tool.py`: tools de solo lectura; `tools.py`, su contrato común, y `operational_api.py`,
  el cliente HTTP (solo GET, con timeout) que usan.
- `answers.py`: redacta los datos operativos y compone la respuesta final.
- `graph.py`: routing condicional, construcción y `compile()`.
- `tracing.py`: trace de cada ejecución a partir de los eventos nativos de LangGraph.
- `trace_store.py`: tabla `agent_traces` y su consulta por consola.
- `service.py`: el agente compilado (uno por proceso) que usa la API.
"""
