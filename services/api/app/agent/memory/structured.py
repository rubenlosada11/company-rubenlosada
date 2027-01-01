"""Llamadas al modelo de generación con *Structured Outputs*: la respuesta cumple un esquema Pydantic o es un error.

Usa el cliente del gateway y el modelo que ya tiene configurados el RAG (`rag`), como el enrutador. Sin reintentos por el
mismo motivo que él: el gateway admite 40 peticiones por minuto y, al superarlas, pide esperar 60 s.
"""

from typing import Any, TypeVar

import openai
from pydantic import BaseModel, ValidationError

MODEL_TIMEOUT_SECONDS = 20.0
# Incluye lo que el modelo razona antes de responder (entre 200 y 450 tokens medidos); el JSON ocupa unos 150.
MAX_TOKENS = 1500

Schema = TypeVar("Schema", bound=BaseModel)


class MemoryModelError(RuntimeError):
    """El modelo no está disponible. No se sabe nada: no se decide nada."""


class InvalidModelOutput(MemoryModelError):
    """El modelo ha respondido, pero no con el esquema pedido."""


def data_block(name: str, content: str) -> str:
    """Datos delimitados. Sin «<» ni «>» dentro, un texto no puede cerrar su bloque y hacerse pasar por instrucciones."""
    return f"<{name}>\n{content.replace('<', '‹').replace('>', '›')}\n</{name}>"


def ask_model(rag: Any, system: str, user: str, schema: type[Schema], *, max_retries: int = 0) -> Schema:
    try:
        settings = rag.load_settings()
        client = rag.get_llm_client(settings).with_options(timeout=MODEL_TIMEOUT_SECONDS, max_retries=max_retries)
        completion = client.chat.completions.parse(
            model=settings.generation_model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            response_format=schema,
            temperature=0,
            max_tokens=MAX_TOKENS,
        )
    except rag.RagError as error:
        raise MemoryModelError(type(error).__name__) from None
    except openai.APIError as error:
        raise MemoryModelError(f"el gateway ha fallado: {type(error).__name__}") from None
    except (openai.OpenAIError, ValidationError) as error:  # cortada, filtrada o con otro formato
        raise InvalidModelOutput(type(error).__name__) from None
    choices = getattr(completion, "choices", None) or []
    parsed = choices[0].message.parsed if choices and choices[0].message else None
    if parsed is None:
        raise InvalidModelOutput("respuesta vacía")
    return parsed
