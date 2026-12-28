"""Contrato común de las consultas del agente: lo que cada una deja en el estado del grafo."""

from typing import Any, Literal, TypedDict

from app.agent.mcp_client import McpResponse, Outcome

ToolName = Literal["incidents", "inventory"]

# Consultas de cada tool por pregunta: acota lo que puede tardar una respuesta con la fuente caída.
MAX_QUERIES = 3
# Registros que se escriben en la respuesta.
MAX_LISTED = 5


class ToolResult(TypedDict):
    tool: ToolName
    # Argumentos de la consulta (sin los que no se han indicado).
    arguments: dict[str, Any]
    outcome: Outcome
    error_code: str | None
    duration_ms: float
    # Registros que cumplen la consulta. Puede ser mayor que `len(items)`.
    total: int
    # Registros validados de la fuente. Vacío si `outcome` no es `success`.
    items: list[dict[str, Any]]


def tool_result(
    tool: ToolName,
    arguments: dict[str, Any],
    response: McpResponse,
    items: list[dict[str, Any]] | None = None,
    total: int | None = None,
    outcome: Outcome | None = None,
) -> ToolResult:
    """`outcome` sustituye al de la respuesta cuando su contenido no es válido o no contiene lo buscado."""
    final = outcome or response.outcome
    items = (items or []) if final == "success" else []
    return {
        "tool": tool,
        "arguments": arguments,
        "outcome": final,
        "error_code": response.error_code,
        "duration_ms": response.duration_ms,
        "total": len(items) if total is None else total,
        "items": items,
    }
