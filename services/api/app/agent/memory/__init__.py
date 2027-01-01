"""Memoria persistente del agente, siempre con autorización del usuario. Diseño: `docs/agent/agent-memory.md`.

Reglas de negocio: `CONTEXT-memory.es.md`. Una propuesta nunca es una escritura: solo `commit_memory()` guarda un recuerdo
y exige la decisión explícita del usuario sobre esa propuesta.

- `models.py`: categorías, propuesta, decisión, recuerdo y registro de auditoría.
- `text.py` y `policy.py`: qué se puede recordar, durante cuánto tiempo y con qué clave. Sin modelo: son reglas fijas.
- `store.py`: interfaz `MemoryStore`. `sql_store.py`: su implementación en la base de `DATABASE_URL`.
- `structured.py`: llamadas al modelo con *Structured Outputs*.
- `evaluation.py`: autoevaluación (¿hay algo que merezca recordarse?). `decisions.py`: qué ha decidido el usuario.
- `nodes.py`: los nodos del grafo que usan todo lo anterior. `messages.py`: lo que lee el usuario.

Es independiente del RAG: nada de aquí escribe en Qdrant ni en la documentación de la empresa.
"""
