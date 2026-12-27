"""Agente de soporte con LangGraph: `POST /agent/query`. Diseño: `docs/agent/langgraph-agent.md`.

El router solo valida el contrato HTTP, ejecuta el grafo compilado (`app/agent/service.py`) y traduce su resultado a
HTTP. No recupera ni genera. `POST /knowledge/query` sigue funcionando igual para el backoffice.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.agent.service import AgentUnavailable, get_agent
from app.dependencies import get_current_user

router = APIRouter(prefix="/agent", tags=["agent"])

MAX_QUESTION_CHARS = 1000

AGENT_UNAVAILABLE = "El agente de soporte no está disponible en este momento. Inténtalo de nuevo más tarde."
AGENT_NOT_CONFIGURED = "El agente de soporte no está configurado en este servidor."


class AgentQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Sin longitud mínima: decidir que una pregunta vacía no es válida es cosa del grafo (y queda en su trace).
    question: Annotated[
        str,
        StringConstraints(strip_whitespace=True, max_length=MAX_QUESTION_CHARS),
        Field(description="Pregunta en lenguaje natural sobre SLA, devoluciones, transportistas o almacenamiento."),
    ]


class AgentAnswer(BaseModel):
    answer: str = Field(description="Respuesta del agente.")
    status: Literal["answered", "no_context"] = Field(
        description="`answered`: redactada a partir de la documentación. `no_context`: la documentación no la cubre."
    )
    trace_id: str = Field(description="Identificador de la ejecución y de su trace.")
    trace_stored: bool = Field(description="`false` si el trace no se ha podido guardar (la respuesta es válida).")


@router.post(
    "/query",
    response_model=AgentAnswer,
    dependencies=[Depends(get_current_user)],
    summary="Pregunta al agente de soporte",
    description=(
        "Ejecuta el grafo de LangGraph: valida la pregunta, recupera documentación interna y redacta la respuesta, o "
        "reconoce que la documentación no la cubre (`status: no_context`). Cada ejecución guarda un trace."
    ),
    responses={
        401: {"description": "Sin token o token no válido"},
        422: {"description": "Pregunta vacía, demasiado larga o cuerpo con otros campos"},
        503: {"description": "Base de conocimiento, modelo o configuración no disponibles"},
    },
)
def agent_query(body: AgentQuery) -> AgentAnswer:
    try:
        run = get_agent().ask(body.question)
    except AgentUnavailable:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=AGENT_UNAVAILABLE) from None
    if run.status == "invalid_question":
        raise HTTPException(422, detail=run.answer)
    if run.status == "error":
        detail = AGENT_NOT_CONFIGURED if run.error == "not_configured" else AGENT_UNAVAILABLE
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=detail)
    return AgentAnswer(answer=run.answer, status=run.status, trace_id=run.trace_id, trace_stored=run.trace_stored)
