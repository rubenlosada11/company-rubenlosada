"""Guardrails del agente (Hito 8, Parte 2 · SEC-114). Diseño: `docs/agent/agent-guardrails.md`.

Reglas de negocio: `CONTEXT-harnessing.es.md`. Cada capa funciona sola: que una falle no abre las demás.

- `models.py`: categorías, eventos y lo que se guarda en el estado del grafo.
- `rules.py`: reglas fijas sobre el texto, sin modelo. También las usa `isolation.py` con el contenido externo.
- `classifier.py`: clasificación de la entrada. Primero las reglas; lo que no bloquean lo decide el modelo.
- `prompts.py`: instrucciones de sistema, de aplicación y mensajes con los datos no confiables en JSON.
- `isolation.py`: limpia los fragmentos del RAG y los textos libres del servidor MCP.
- `output_guard.py`: revisa la respuesta antes de devolverla, sin modelo.
- `messages.py`: rechazos y reconducciones, escritos por código.
- `nodes.py`: los nodos del grafo que usan todo lo anterior.
- `summary.py`: contadores de activaciones, por consola.
"""
