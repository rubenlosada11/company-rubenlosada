"""Base de conocimiento RAG para el equipo Comercial (Hito 7): `POST /knowledge/query`.

El router solo valida la pregunta y llama a `query()` de `data/pipelines/rag.py`: la recuperación (Qdrant) y la
generación (LLM) viven allí, sin duplicarse aquí. La respuesta HTTP contiene únicamente `answer`, el texto redactado
por el modelo de generación: nunca chunks, payloads ni puntuaciones de similitud (que solo van al log del servidor).
Diseño: `docs/rag/rag-design.md`.

La importación del pipeline es perezosa, como en `app/reporting/runner.py`: la API arranca aunque `data/` no esté en
el despliegue (la imagen de producción solo lleva `services/api/`), y entonces el endpoint responde 503.
"""

import importlib
import logging
import sys
from pathlib import Path
from types import ModuleType
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.dependencies import get_current_user

logger = logging.getLogger("trackflow.api")

router = APIRouter(prefix="/knowledge", tags=["knowledge"])

# services/api/app/routes/knowledge.py → raíz del monorepo.
REPO_ROOT = Path(__file__).resolve().parents[4]
PIPELINE_MODULE = "data.pipelines.rag"

MAX_QUESTION_CHARS = 1000

KNOWLEDGE_UNAVAILABLE = "El asistente de conocimiento no está disponible en este momento. Inténtalo de nuevo más tarde."
KNOWLEDGE_NOT_CONFIGURED = "El asistente de conocimiento no está configurado en este servidor."


class KnowledgeQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_QUESTION_CHARS),
        Field(description="Pregunta en lenguaje natural sobre SLA, devoluciones, transportistas o almacenamiento."),
    ]


class KnowledgeAnswer(BaseModel):
    answer: str = Field(description="Respuesta redactada por el modelo de generación a partir de la documentación.")


def load_rag_pipeline() -> ModuleType | None:
    """Módulo `data.pipelines.rag`, o `None` si no está en este despliegue (falta `data/` o una dependencia)."""
    if str(REPO_ROOT) not in sys.path:
        sys.path.append(str(REPO_ROOT))
    try:
        return importlib.import_module(PIPELINE_MODULE)
    except ModuleNotFoundError as error:
        logger.error("Base de conocimiento no disponible: no se encuentra el módulo %s", error.name)
        return None


@router.post(
    "/query",
    response_model=KnowledgeAnswer,
    dependencies=[Depends(get_current_user)],
    summary="Pregunta a la base de conocimiento comercial",
    description=(
        "Responde preguntas del equipo Comercial (SLA de entrega, devoluciones, cobertura de transportistas y tarifas "
        "de almacenamiento) con una respuesta **generada por el modelo** a partir de la documentación interna "
        "recuperada en Qdrant. Si nada en la documentación es suficientemente parecido a la pregunta, la respuesta lo "
        "dice en lugar de inventar. Solo devuelve `answer`."
    ),
    responses={
        401: {"description": "Sin token o token no válido"},
        422: {"description": "Pregunta vacía, demasiado larga o cuerpo con otros campos"},
        503: {"description": "Base de conocimiento, modelo o configuración no disponibles"},
    },
)
def knowledge_query(body: KnowledgeQuery) -> KnowledgeAnswer:
    pipeline = load_rag_pipeline()
    if pipeline is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=KNOWLEDGE_UNAVAILABLE)
    try:
        answer = pipeline.query(body.question)
    except pipeline.RagConfigError as error:
        # El mensaje solo nombra variables que faltan, nunca sus valores.
        logger.error("Base de conocimiento sin configurar: %s", error)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=KNOWLEDGE_NOT_CONFIGURED) from None
    except pipeline.RagError as error:
        logger.error("Base de conocimiento: %s (%s)", error, type(error).__name__)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=KNOWLEDGE_UNAVAILABLE) from None
    if not isinstance(answer, str) or not answer.strip():
        logger.error("Base de conocimiento: query() no devolvió texto")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=KNOWLEDGE_UNAVAILABLE)
    return KnowledgeAnswer(answer=answer)
