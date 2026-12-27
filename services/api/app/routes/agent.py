"""Agente de soporte con LangGraph: `POST /agent/query`. Diseño: `docs/agent/langgraph-agent.md`.

El router solo valida el contrato HTTP, ejecuta el grafo compilado (`app/agent/service.py`) y traduce su resultado a
HTTP. No recupera ni genera. El token de la petición se reenvía a los gestores: el agente consulta con los permisos de
quien pregunta. `POST /knowledge/query` sigue funcionando igual para el backoffice.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.agent.service import AgentUnavailable, get_agent
from app.dependencies import get_current_user, oauth2_scheme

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
        Field(
            description=(
                "Pregunta en lenguaje natural sobre SLA, devoluciones, transportistas o almacenamiento, sobre "
                "incidencias o sobre el stock de un producto."
            )
        ),
    ]


class AgentAnswer(BaseModel):
    answer: str = Field(description="Respuesta del agente.")
    status: Literal["answered", "partial", "not_found", "unavailable", "needs_details", "no_context"] = Field(
        description=(
            "`answered`: respondida con la documentación, el gestor de incidencias o el inventario. `partial`: solo una "
            "parte. `not_found`: la incidencia o el producto no existen. `unavailable`: no se ha podido consultar la "
            "fuente. `needs_details`: falta el número de la incidencia o el producto. `no_context`: la documentación "
            "no la cubre. `answer` lo explica en todos los casos."
        )
    )
    trace_id: str = Field(description="Identificador de la ejecución y de su trace.")
    trace_stored: bool = Field(description="`false` si el trace no se ha podido guardar (la respuesta es válida).")


@router.post(
    "/query",
    response_model=AgentAnswer,
    dependencies=[Depends(get_current_user)],
    summary="Pregunta al agente de soporte",
    description=(
        "Ejecuta el grafo de LangGraph: valida la pregunta, decide qué fuentes necesita (documentación interna, gestor de "
        "incidencias, inventario o varias), las consulta y responde, o dice qué no ha podido confirmar. Los gestores se "
        "consultan solo en lectura y con los permisos de quien pregunta. Cada ejecución guarda un trace."
    ),
    responses={
        401: {"description": "Sin token o token no válido"},
        422: {"description": "Pregunta vacía, demasiado larga o cuerpo con otros campos"},
        503: {"description": "Base de conocimiento, modelo o configuración no disponibles"},
    },
)
def agent_query(body: AgentQuery, token: Annotated[str, Depends(oauth2_scheme)]) -> AgentAnswer:
    try:
        run = get_agent().ask(body.question, access_token=token)
    except AgentUnavailable:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=AGENT_UNAVAILABLE) from None
    if run.status == "invalid_question":
        raise HTTPException(422, detail=run.answer)
    if run.status == "error":
        detail = AGENT_NOT_CONFIGURED if run.error == "not_configured" else AGENT_UNAVAILABLE
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=detail)
    return AgentAnswer(answer=run.answer, status=run.status, trace_id=run.trace_id, trace_stored=run.trace_stored)
