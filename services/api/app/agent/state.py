"""Estado del grafo: solo lo que un nodo necesita de otro.

No guarda historial de mensajes ni el identificador de la ejecución (va en la configuración de LangGraph como
`thread_id`), ni el token de quien pregunta (va en el contexto de ejecución, `AgentContext`), ni datos de observabilidad
(van en el trace, `tracing.py`).
"""

from dataclasses import dataclass, field
from typing import Any, Literal, TypedDict

from app.agent.routing import Plan
from app.agent.tools import ToolResult

ErrorCode = Literal[
    "invalid_question", "not_configured", "routing_failed", "retrieval_failed", "generation_failed"
]


class AgentState(TypedDict, total=False):
    question: str
    # Fuentes que hay que consultar, decididas por `select_sources`.
    plan: Plan | None
    # Una entrada por consulta a un gestor, en el orden en que se han hecho. También las fallidas.
    tool_results: list[ToolResult]
    # Chunks tal como los devuelve `retrieve()`: es justo lo que espera `generate_answer(question, context)`.
    context: list[dict[str, Any]]
    # Con datos operativos, `generate_response` deja aquí la parte documental y `compose_response` la completa.
    response: str | None
    # Código controlado, nunca el mensaje de la excepción (que solo va al log del servidor).
    error: ErrorCode | None


@dataclass(frozen=True)
class AgentContext:
    """Datos de la petición que los nodos necesitan y que no deben quedar en los checkpoints ni en el trace."""

    # Bearer token de quien pregunta, para consultar los gestores con sus permisos.
    access_token: str | None = field(default=None, repr=False)
