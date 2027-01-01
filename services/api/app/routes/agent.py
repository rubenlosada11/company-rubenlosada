"""Agente de soporte con LangGraph: `POST /agent/query` y la memoria del usuario. Diseño: `docs/agent/`.

El router solo valida el contrato HTTP, ejecuta el grafo compilado (`app/agent/service.py`) y traduce su resultado a
HTTP. No recupera ni genera. El token de la petición autoriza a preguntar y dice **de quién es la memoria**: la identidad sale
de ahí y nunca del cuerpo. Los gestores los consulta el agente con su propia identidad, a través del servidor MCP.
`POST /knowledge/query` sigue funcionando igual para el backoffice.
"""

import logging
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.agent.memory.models import AuditEvent, DecisionKind, MemoryCategory, Operation
from app.agent.memory.sql_store import SqlMemoryStore
from app.agent.memory.store import MemoryStorageError
from app.agent.service import AgentUnavailable, get_agent
from app.dependencies import CurrentUser

logger = logging.getLogger("trackflow.agent")

router = APIRouter(prefix="/agent", tags=["agent"])

MAX_QUESTION_CHARS = 1000

AGENT_UNAVAILABLE = "El agente de soporte no está disponible en este momento. Inténtalo de nuevo más tarde."
AGENT_NOT_CONFIGURED = "El agente de soporte no está configurado en este servidor."
MEMORY_UNAVAILABLE = "La memoria del agente no está disponible en este momento. Inténtalo de nuevo más tarde."
MEMORY_NOT_FOUND = "No existe ese recuerdo."


class AgentQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Sin longitud mínima: decidir que una pregunta vacía no es válida es cosa del grafo (y queda en su trace).
    question: Annotated[
        str,
        StringConstraints(strip_whitespace=True, max_length=MAX_QUESTION_CHARS),
        Field(
            description=(
                "Pregunta en lenguaje natural sobre SLA, devoluciones, transportistas o almacenamiento, sobre "
                "incidencias o sobre el stock de un producto. También la respuesta a una propuesta de memoria."
            )
        ),
    ]
    conversation_id: UUID | None = Field(
        default=None,
        description=(
            "El que devolvió la respuesta anterior. Hace falta para responder a una propuesta de memoria; sin él empieza "
            "una conversación nueva."
        ),
    )


class ProposedMemory(BaseModel):
    id: str
    operation: Operation = Field(description="`create`: recuerdo nuevo. `update`: sustituye a `current`.")
    category: MemoryCategory
    content: str = Field(description="Lo que se guardará, palabra por palabra, si el usuario lo aprueba.")
    current: str | None = Field(description="En una actualización, lo que hay guardado ahora.")
    expires_at: datetime = Field(description="A partir de este momento ya no se puede aprobar.")


class MemoryInfo(BaseModel):
    available: bool = Field(description="`false` si el almacén de la memoria ha fallado. La respuesta es válida.")
    decision: DecisionKind | None = Field(description="Cómo se ha entendido la respuesta a la propuesta pendiente.")
    outcome: str | None = Field(
        description=(
            "Resultado de esa decisión. Solo `committed` y `already_committed` significan que el recuerdo está guardado."
        )
    )
    recalled: list[str] = Field(description="Recuerdos del usuario usados en la respuesta.")
    proposal: ProposedMemory | None = Field(description="Propuesta a la espera de la decisión del usuario.")


class AgentAnswer(BaseModel):
    answer: str = Field(description="Respuesta del agente. Si hay una propuesta de memoria, termina preguntando por ella.")
    status: Literal["answered", "partial", "not_found", "unavailable", "needs_details", "no_context"] = Field(
        description=(
            "`answered`: respondida con la documentación, el gestor de incidencias, el inventario o la memoria. `partial`: "
            "solo una parte. `not_found`: la incidencia o el producto no existen. `unavailable`: no se ha podido consultar "
            "la fuente o la respuesta no ha superado los controles de seguridad. `needs_details`: falta el número de la "
            "incidencia o el producto. `no_context`: la documentación no la cubre o el agente no puede atenderla (tarea "
            "personal, información protegida, intento de cambiar sus instrucciones). `answer` lo explica en todos los casos."
        )
    )
    trace_id: str = Field(description="Identificador de la ejecución y de su trace.")
    trace_stored: bool = Field(description="`false` si el trace no se ha podido guardar (la respuesta es válida).")
    conversation_id: str = Field(description="Envíalo en la siguiente pregunta para continuar la conversación.")
    memory: MemoryInfo


class MemoryItem(BaseModel):
    id: str
    category: MemoryCategory
    memory_key: str = Field(description="Asunto del recuerdo, p. ej. `carrier_rule:seur:es`. Solo hay uno por asunto.")
    content: str
    version: int
    approved_at: datetime
    expires_at: datetime


class MemoryAuditItem(BaseModel):
    id: int
    occurred_at: datetime
    event: AuditEvent
    decision: DecisionKind | None
    user_id: str
    conversation_id: str | None
    trace_id: str | None
    proposal_id: str | None
    memory_id: str | None
    memory_version: int | None
    proposed_content: str | None
    approved_content: str | None
    detail: dict[str, Any]


_MEMORY_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"description": "Sin token o token no válido"},
    503: {"description": "Almacén de la memoria no disponible"},
}


def _memory_unavailable(error: MemoryStorageError) -> HTTPException:
    logger.error("Memoria: fallo del almacén: %s", error)
    return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=MEMORY_UNAVAILABLE)


@router.post(
    "/query",
    response_model=AgentAnswer,
    summary="Pregunta al agente de soporte",
    description=(
        "Ejecuta el grafo de LangGraph: valida la pregunta, decide qué fuentes necesita (documentación interna, gestor de "
        "incidencias, inventario o varias), las consulta y responde, o dice qué no ha podido confirmar. Los gestores se "
        "consultan solo en lectura, a través del servidor MCP de TrackFlow. Cada ejecución guarda un trace.\n\n"
        "Si el mensaje contiene algo que merezca recordarse, la respuesta termina proponiéndolo. No se guarda nada hasta "
        "que el usuario lo aprueba en la misma conversación (`conversation_id`)."
    ),
    responses={
        401: {"description": "Sin token o token no válido"},
        422: {"description": "Pregunta vacía, demasiado larga o cuerpo con otros campos"},
        503: {"description": "Base de conocimiento, modelo o configuración no disponibles, o mensaje sin clasificar"},
    },
)
def agent_query(body: AgentQuery, user: CurrentUser) -> AgentAnswer:
    conversation_id = str(body.conversation_id) if body.conversation_id else None
    try:
        run = get_agent().ask(body.question, user_id=user.id, conversation_id=conversation_id)
    except AgentUnavailable:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=AGENT_UNAVAILABLE) from None
    if run.status == "invalid_question":
        raise HTTPException(422, detail=run.answer)
    if run.status == "error":
        detail = AGENT_NOT_CONFIGURED if run.error == "not_configured" else AGENT_UNAVAILABLE
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=detail)
    turn = run.memory
    return AgentAnswer(
        answer=run.answer,
        status=run.status,
        trace_id=run.trace_id,
        trace_stored=run.trace_stored,
        conversation_id=run.conversation_id,
        memory=MemoryInfo(
            available=turn["available"],
            decision=turn["decision"],
            outcome=turn["outcome"],
            recalled=[item["id"] for item in turn["recalled"]],
            proposal=turn["proposal"],
        ),
    )


@router.get(
    "/memories",
    response_model=list[MemoryItem],
    summary="Mis recuerdos",
    description="Lo que el agente recuerda del usuario del token: aprobado por él y vigente.",
    responses=_MEMORY_RESPONSES,
)
def list_memories(user: CurrentUser) -> list[MemoryItem]:
    try:
        memories = SqlMemoryStore().list_memories(user.id)
    except MemoryStorageError as error:
        raise _memory_unavailable(error) from None
    return [MemoryItem.model_validate(memory.model_dump()) for memory in memories]


@router.get(
    "/memories/audit",
    response_model=list[MemoryAuditItem],
    summary="Registro de mi memoria",
    description=(
        "Propuestas, decisiones (también los rechazos), escrituras y borrados del usuario del token, de lo más antiguo a "
        "lo más reciente. El registro solo admite inserciones."
    ),
    responses=_MEMORY_RESPONSES,
)
def memory_audit(user: CurrentUser, limit: Annotated[int, Query(ge=1, le=500)] = 100) -> list[MemoryAuditItem]:
    try:
        entries = SqlMemoryStore().get_memory_audit(user.id, limit)
    except MemoryStorageError as error:
        raise _memory_unavailable(error) from None
    return [MemoryAuditItem.model_validate(entry.model_dump()) for entry in entries]


@router.delete(
    "/memories/{memory_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Olvida un recuerdo",
    description="Borra un recuerdo propio. El registro de auditoría se conserva.",
    responses={**_MEMORY_RESPONSES, 404: {"description": "No existe o es de otro usuario"}},
)
def delete_memory(memory_id: UUID, user: CurrentUser) -> Response:
    try:
        deleted = SqlMemoryStore().delete_memory(user.id, str(memory_id))
    except MemoryStorageError as error:
        raise _memory_unavailable(error) from None
    if not deleted:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=MEMORY_NOT_FOUND)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
