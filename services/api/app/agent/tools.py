"""Contrato común de las tools del agente: lo que cada una deja en el estado del grafo."""

from typing import Any, Literal, TypedDict

from app.agent.operational_api import ApiResponse, Outcome

ToolName = Literal["incidents", "inventory"]

# Consultas de cada tool por pregunta: acota lo que puede tardar una respuesta con la fuente caída.
MAX_QUERIES = 3


class ToolResult(TypedDict):
    tool: ToolName
    # Argumentos de la consulta (sin los que no se han indicado).
    arguments: dict[str, Any]
    outcome: Outcome
    http_status: int | None
    duration_ms: float
    # Registros validados de la fuente. Vacío si `outcome` no es `success`.
    items: list[dict[str, Any]]


def tool_result(
    tool: ToolName,
    arguments: dict[str, Any],
    response: ApiResponse,
    items: list[dict[str, Any]] | None = None,
    outcome: Outcome | None = None,
) -> ToolResult:
    """`outcome` sustituye al de la respuesta HTTP cuando su contenido no es válido o no contiene lo buscado."""
    final = outcome or response.outcome
    return {
        "tool": tool,
        "arguments": arguments,
        "outcome": final,
        "http_status": response.http_status,
        "duration_ms": response.duration_ms,
        "items": (items or []) if final == "success" else [],
    }
