"""Agente de soporte con LangGraph (Parte 1). Diseño: `docs/agent/langgraph-agent.md`.

- `state.py`: estado mínimo y tipado del grafo.
- `nodes.py`: un nodo por responsabilidad; recuperación y generación llaman a `data/pipelines/rag.py`.
- `graph.py`: routing condicional, construcción y `compile()`.
- `tracing.py`: trace de cada ejecución a partir de los eventos nativos de LangGraph.
- `trace_store.py`: tabla `agent_traces` y su consulta por consola.
- `service.py`: el agente compilado (uno por proceso) que usa la API.
"""
