"""Nodos del agente. Cada uno recibe el estado y devuelve solo las claves que cambia.

`rag` es el módulo `data.pipelines.rag`: los nodos llaman a sus `retrieve()` y `generate_answer()` por separado y nunca
a `query()`, que volvería a recuperar. Se pasa como argumento porque se importa en diferido (`app/rag_pipeline.py`) y
para poder sustituirlo en los tests.

Un fallo previsto del RAG (`RagError`) se convierte en un código en `error` y el grafo termina de forma controlada.
Cualquier otra excepción es un bug: se propaga (la API responde 500) y queda en el trace.
"""

import logging
from collections.abc import Callable
from typing import Any

from app.agent.state import AgentState, ErrorCode

logger = logging.getLogger("trackflow.agent")

Node = Callable[[AgentState], AgentState]

INVALID_QUESTION_ANSWER = "No he recibido una pregunta válida. Escríbela con un máximo de {max_chars} caracteres."


def make_receive_question(rag: Any) -> Node:
    def receive_question(state: AgentState) -> AgentState:
        """Valida y normaliza la pregunta e inicializa el resto del estado (también si el hilo ya se había usado)."""
        raw = state.get("question")
        question = raw.strip() if isinstance(raw, str) else ""
        valid = 0 < len(question) <= rag.MAX_QUESTION_CHARS
        return {
            "question": question,
            "context": [],
            "response": None,
            "error": None if valid else "invalid_question",
        }

    return receive_question


def make_handle_invalid_question(rag: Any) -> Node:
    def handle_invalid_question(state: AgentState) -> AgentState:
        return {"response": INVALID_QUESTION_ANSWER.format(max_chars=rag.MAX_QUESTION_CHARS)}

    return handle_invalid_question


def _failure(rag: Any, error: Exception, node: str, code: ErrorCode) -> AgentState:
    # Los mensajes de RagError no llevan claves ni la pregunta (data/process/rag.py).
    logger.error("Agente: fallo en %s: %s (%s)", node, error, type(error).__name__)
    return {"error": "not_configured" if isinstance(error, rag.RagConfigError) else code}


def make_retrieve_context(rag: Any) -> Node:
    def retrieve_context(state: AgentState) -> AgentState:
        """Recupera los chunks relevantes. El umbral de similitud es el calibrado de `retrieve()`."""
        try:
            return {"context": rag.retrieve(state["question"])}
        except rag.RagError as error:
            return _failure(rag, error, "retrieve_context", "retrieval_failed")

    return retrieve_context


def make_generate_response(rag: Any) -> Node:
    def generate_response(state: AgentState) -> AgentState:
        """Redacta la respuesta con el contexto ya recuperado."""
        try:
            return {"response": rag.generate_answer(state["question"], state["context"])}
        except rag.RagError as error:
            return _failure(rag, error, "generate_response", "generation_failed")

    return generate_response


def make_no_context_response(rag: Any) -> Node:
    def no_context_response(state: AgentState) -> AgentState:
        """Reconoce que la documentación no cubre la pregunta, sin llamar al modelo."""
        return {"response": rag.NO_CONTEXT_ANSWER}

    return no_context_response
