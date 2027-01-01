"""Estado del grafo: solo lo que un nodo necesita de otro.

No guarda historial de mensajes ni el identificador de la ejecución (va en la configuración de LangGraph como
`thread_id`), ni datos de observabilidad (van en el trace, `tracing.py`), ni el token del servidor MCP (`mcp_client.py`), ni
quién pregunta (`AgentContext`, en `memory/nodes.py`).
"""

from typing import Any, Literal, TypedDict

from app.agent.guardrails.models import GuardState
from app.agent.memory.nodes import MemoryTurn
from app.agent.routing import Plan
from app.agent.tools import ToolResult

ErrorCode = Literal[
    "invalid_question",
    "not_configured",
    "guard_failed",
    "decision_failed",
    "routing_failed",
    "retrieval_failed",
    "generation_failed",
]


class AgentState(TypedDict, total=False):
    # Si el mensaje responde también a una propuesta de memoria, `resolve_proposal` deja aquí solo lo demás.
    question: str
    # Fuentes que hay que consultar, decididas por `select_sources`.
    plan: Plan | None
    # Una entrada por consulta a un gestor, en el orden en que se han hecho. También las fallidas.
    tool_results: list[ToolResult]
    # Chunks tal como los devuelve `retrieve()`: es justo lo que espera `generate_answer(question, context)`.
    context: list[dict[str, Any]]
    # Con datos operativos, `generate_response` deja aquí la parte documental y `compose_response` la completa.
    response: str | None
    # La parte documental de una respuesta compuesta. Es lo único de la respuesta que ve la autoevaluación.
    documentation: str | None
    # Lo que pasa con la memoria en esta pregunta. No existe si no se sabe quién pregunta.
    memory: MemoryTurn
    # Qué es el mensaje y qué guardrails han actuado. Lo decide `guard_input` antes que cualquier otro nodo.
    guard: GuardState | None
    # Código controlado, nunca el mensaje de la excepción (que solo va al log del servidor).
    error: ErrorCode | None
