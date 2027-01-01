"""Agente de soporte con LangGraph. Diseño: `docs/agent/langgraph-agent.md` y, la memoria, `docs/agent/agent-memory.md`.

- `state.py`: estado mínimo y tipado del grafo.
- `nodes.py`: un nodo por responsabilidad; recuperación y generación llaman a `data/pipelines/rag.py`.
- `routing.py`: qué fuentes necesita la pregunta (*tool calling* del modelo de generación).
- `incidents_tool.py` e `inventory_tool.py`: consultas de solo lectura; `tools.py`, su contrato común, y `mcp_client.py`,
  el cliente del servidor MCP (`mcps/trackflow-mcp`) que usan. El agente no tiene otra vía a los gestores.
- `answers.py`: redacta los datos operativos y compone la respuesta final.
- `memory/`: memoria del usuario, siempre con su autorización: proponer, decidir, guardar, recordar y auditar.
- `graph.py`: routing condicional, construcción y `compile()`.
- `tracing.py`: trace de cada ejecución a partir de los eventos nativos de LangGraph.
- `trace_store.py`: tabla `agent_traces` y su consulta por consola.
- `service.py`: el agente compilado (uno por proceso) que usa la API.
"""
