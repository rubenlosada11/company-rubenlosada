"""Nodos del agente. Cada uno recibe el estado y devuelve solo las claves que cambia.

`rag` es el módulo `data.pipelines.rag`: los nodos llaman a sus `retrieve()` y `generate_answer()` por separado y nunca
a `query()`, que volvería a recuperar. Se pasa como argumento porque se importa en diferido (`app/rag_pipeline.py`) y
para poder sustituirlo en los tests. Lo mismo con el router (`routing.py`) y el cliente MCP (`mcp_client.py`).

Un fallo de un gestor no es un error del grafo: queda en `tool_results` y `compose_response` lo explica. Un fallo
previsto del RAG (`RagError`) o del router se convierte en un código en `error` y el grafo termina de forma controlada.
Cualquier otra excepción es un bug: se propaga (la API responde 500) y queda en el trace.
"""

import logging
from collections.abc import Callable
from functools import partial
from typing import Any

from app.agent import answers
from app.agent.guardrails.isolation import clean_context, clean_results
from app.agent.guardrails.models import Category, Verdict
from app.agent.guardrails.nodes import decided, with_events
from app.agent.guardrails.prompts import documentary_messages
from app.agent.incidents_tool import IncidentQuery, lookup_incidents
from app.agent.inventory_tool import StockQuery, lookup_stock
from app.agent.mcp_client import McpTools
from app.agent.routing import Plan, RoutingError
from app.agent.state import AgentState, ErrorCode

logger = logging.getLogger("trackflow.agent")

Node = Callable[..., AgentState]
Router = Callable[[str], Plan]

# El límite de `retrieve()` y `generate_answer()` (`MAX_QUESTION_CHARS`).
MAX_DOCUMENTATION_QUESTION = 1000

INVALID_QUESTION_ANSWER = "No he recibido una pregunta válida. Escríbela con un máximo de {max_chars} caracteres."


def make_receive_question(rag: Any) -> Node:
    def receive_question(state: AgentState) -> AgentState:
        """Valida y normaliza la pregunta e inicializa el resto del estado (también si el hilo ya se había usado)."""
        raw = state.get("question")
        question = raw.strip() if isinstance(raw, str) else ""
        valid = 0 < len(question) <= rag.MAX_QUESTION_CHARS
        return {
            "question": question,
            "plan": None,
            "tool_results": [],
            "context": [],
            "response": None,
            "error": None if valid else "invalid_question",
        }

    return receive_question


def make_handle_invalid_question(rag: Any) -> Node:
    def handle_invalid_question(state: AgentState) -> AgentState:
        return {
            "response": INVALID_QUESTION_ANSWER.format(max_chars=rag.MAX_QUESTION_CHARS),
            "guard": decided(Verdict(Category.INVALID, "too_long" if state["question"] else "empty")),
        }

    return handle_invalid_question


def _failure(rag: Any, error: Exception, node: str, code: ErrorCode) -> AgentState:
    # Los mensajes de RagError no llevan claves ni la pregunta (data/process/rag.py).
    logger.error("Agente: fallo en %s: %s (%s)", node, error, type(error).__name__)
    return {"error": "not_configured" if isinstance(error, rag.RagConfigError) else code}


def make_select_sources(rag: Any, router: Router) -> Node:
    def select_sources(state: AgentState) -> AgentState:
        """Decide qué fuentes necesita la pregunta. Sin decisión no se responde: no se prueba con otra fuente."""
        try:
            return {"plan": router(state["question"])}
        except (RoutingError, rag.RagError) as error:
            return _failure(rag, error, "select_sources", "routing_failed")

    return select_sources


def acknowledge_statement(state: AgentState) -> AgentState:
    """El mensaje no pide nada. Si habla de algo que ya se recuerda, se muestra."""
    recalled = recalled_memories(state)
    return {"response": answers.compose([], None, None, memories=recalled) if recalled else answers.NOTHING_ASKED}


def ask_for_details(state: AgentState) -> AgentState:
    """Falta el dato que identifica lo que se quiere consultar: se pide, no se adivina."""
    return {"response": answers.MISSING_DATA[state["plan"]["missing"]]}


def make_check_incidents(mcp: McpTools) -> Node:
    def check_incidents(state: AgentState) -> AgentState:
        queries = [IncidentQuery.model_validate(arguments) for arguments in state["plan"]["incidents"]]
        return {"tool_results": state["tool_results"] + lookup_incidents(queries, mcp)}

    return check_incidents


def make_check_stock(mcp: McpTools) -> Node:
    def check_stock(state: AgentState) -> AgentState:
        queries = [StockQuery.model_validate(arguments) for arguments in state["plan"]["inventory"]]
        results, events = clean_results(lookup_stock(queries, mcp))
        return {"tool_results": state["tool_results"] + results, **with_events(state.get("guard"), events)}

    return check_stock


def documentation_question(state: AgentState) -> str:
    """Pregunta para el RAG. Sin datos operativos, la original.

    Con ellos, solo su parte documental (si no, el RAG respondería que no conoce el estado) y el tipo de las
    incidencias encontradas: la documentación habla de paquetes perdidos o devoluciones, no de la incidencia 12.
    """
    plan = state["plan"]
    if not has_operational_part(state) or not plan["documentation_query"]:
        return state["question"]
    categories = {
        answers.CATEGORY_LABELS[result["items"][0]["category"]].lower()
        for result in state["tool_results"]
        if result["outcome"] == "success" and "incident_id" in result["arguments"]
    }
    suffix = f" (tipo de incidencia: {', '.join(sorted(categories))})" if categories else ""
    return plan["documentation_query"][: MAX_DOCUMENTATION_QUESTION - len(suffix)] + suffix


def has_operational_part(state: AgentState) -> bool:
    plan = state["plan"]
    return bool(plan["incidents"] or plan["inventory"] or plan["missing"])


def recalled_memories(state: AgentState) -> list[dict[str, Any]]:
    """Recuerdos del usuario que vienen al caso. Nunca se pasan al RAG ni al router: solo se muestran."""
    memory = state.get("memory")
    return memory["recalled"] if memory else []


def is_composed(state: AgentState) -> bool:
    """La respuesta tiene algo más que documentación: la termina `compose_response`."""
    return has_operational_part(state) or bool(recalled_memories(state))


def documentary_part(state: AgentState) -> str | None:
    """Lo que la respuesta ha sacado de la documentación. Sin datos del gestor de incidencias ni del inventario."""
    plan = state.get("plan")
    if not plan or not plan["documentation"] or not state.get("context") or state.get("error"):
        return None
    return state.get("documentation") if is_composed(state) else state.get("response")


def make_retrieve_context(rag: Any) -> Node:
    def retrieve_context(state: AgentState) -> AgentState:
        """Recupera los chunks relevantes. El umbral de similitud es el calibrado de `retrieve()`."""
        try:
            context, events = clean_context(rag.retrieve(documentation_question(state)))
        except rag.RagError as error:
            return _failure(rag, error, "retrieve_context", "retrieval_failed")
        return {"context": context, **with_events(state.get("guard"), events)}

    return retrieve_context


def make_generate_response(rag: Any) -> Node:
    build = partial(documentary_messages, titles=rag.SOURCE_TITLES)

    def generate_response(state: AgentState) -> AgentState:
        """Redacta la respuesta con el contexto ya recuperado y el prompt del agente, no el del equipo Comercial."""
        try:
            return {"response": rag.generate_answer(documentation_question(state), state["context"], build=build)}
        except rag.RagError as error:
            return _failure(rag, error, "generate_response", "generation_failed")

    return generate_response


def make_no_context_response(rag: Any) -> Node:
    def no_context_response(state: AgentState) -> AgentState:
        """Reconoce que la documentación no cubre la pregunta, sin llamar al modelo."""
        return {"response": rag.NO_CONTEXT_ANSWER}

    return no_context_response


def compose_response(state: AgentState) -> AgentState:
    """Une los datos operativos con la parte documental, si la hay, sin mezclar de dónde sale cada cosa."""
    plan = state["plan"]
    documentation = state["response"]
    recalled = recalled_memories(state)
    if plan["documentation"] and state.get("error"):
        documentation = answers.DOCUMENTATION_UNAVAILABLE
    elif plan["documentation"] and not state["context"] and recalled:
        # La respuesta habitual sin contexto dice que no hay información, y aquí sí la hay: la del recuerdo.
        documentation = answers.DOCUMENTATION_SILENT
    response = answers.compose(
        state["tool_results"], documentation, plan["missing"], plan["truncated"], memories=recalled
    )
    return {"response": response, "documentation": documentation}
