"""Estado del grafo: solo lo que un nodo necesita de otro.

No guarda historial de mensajes ni el identificador de la ejecución (va en la configuración de LangGraph como
`thread_id`) ni datos de observabilidad (van en el trace, `tracing.py`).
"""

from typing import Any, Literal, TypedDict

ErrorCode = Literal["invalid_question", "not_configured", "retrieval_failed", "generation_failed"]


class AgentState(TypedDict, total=False):
    question: str
    # Chunks tal como los devuelve `retrieve()`: es justo lo que espera `generate_answer(question, context)`.
    context: list[dict[str, Any]]
    response: str | None
    # Código controlado, nunca el mensaje de la excepción (que solo va al log del servidor).
    error: ErrorCode | None
