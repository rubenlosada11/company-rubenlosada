"""Grafo del agente: routing condicional, construcción y compilación.

    START → receive_question ─┬─ inválida → handle_invalid_question → END
                              └─ válida ──→ guard_input ─┬─ error ─────→ END
                                                         ├─ rechazada ─→ refuse_request → END
                                                         ├─ informal ──→ answer_casually ──────────────┐
                                                         └─ de soporte → select_sources                │
                                                                                                       │
    select_sources ─┬─ error ────────→ END                                                             │
                    ├─ falta un dato → ask_for_details ────────────────────────────────────────────────┤
                    └─ fuentes ──────→ (las que haga falta, en este orden)                             │

    check_incidents → check_stock → retrieve_context ─┬─ con contexto → generate_response ───┐
                                                      └─ sin contexto → no_context_response ─┤         │
                                                                                             ▼         │
                     solo documentación ─────────────┐      con datos operativos → compose_response    │
                                                     ▼                                    │            │
                                               guard_output ←─────────────────────────────┴────────────┘ → END

Los datos operativos van antes que la documentación porque el tipo de la incidencia encontrada mejora la búsqueda.

`guard_input` y `guard_output` (`guardrails/nodes.py`) están en todos los recorridos: nada llega a la memoria, al router, al RAG
ni a una herramienta sin pasar por el primero, y ninguna respuesta con datos o texto del modelo sale sin pasar por el segundo.

Si se sabe quién pregunta, la memoria (`memory/nodes.py`) rodea ese mismo recorrido:

    guard_input → resolve_proposal ─┬─ solo respondía a la propuesta ─────────────────────────────┐
                                    ├─ informal → answer_casually …                               │
                                    └─ hay algo más → recall_memories → select_sources …          │
                                                                                                  ▼
              … cualquier final con respuesta → guard_output → self_evaluate → finalize_response → END

Un mensaje rechazado no toca la memoria: una propuesta pendiente sigue pendiente. Una respuesta informal o sustituida por
`guard_output` no se evalúa para proponer recuerdos.
"""

from typing import Any, Literal

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.agent import nodes
from app.agent.guardrails import nodes as guard_nodes
from app.agent.guardrails.models import Category, refused
from app.agent.mcp_client import McpTools
from app.agent.memory import nodes as memory_nodes
from app.agent.state import AgentState

Source = Literal["check_incidents", "check_stock", "retrieve_context", "compose_response"]
Finish = Literal["self_evaluate", "finalize_response", "__end__"]


class AgentBuildError(RuntimeError):
    """El grafo no se puede construir: es un error de programación y la API no debe arrancar con él."""


def _is_casual(state: AgentState) -> bool:
    guard = state.get("guard")
    return guard is not None and guard["category"] == Category.CASUAL


def route_after_receive(state: AgentState) -> Literal["guard_input", "handle_invalid_question"]:
    return "handle_invalid_question" if state.get("error") else "guard_input"


def route_after_guard(
    state: AgentState,
) -> Literal["refuse_request", "resolve_proposal", "answer_casually", "select_sources", "__end__"]:
    if state.get("error"):
        return END
    if refused(state["guard"]):
        return "refuse_request"
    if state.get("memory"):
        return "resolve_proposal"
    return "answer_casually" if _is_casual(state) else "select_sources"


def route_after_proposal(
    state: AgentState,
) -> Literal["recall_memories", "answer_casually", "finalize_response", "__end__"]:
    if state.get("error"):
        return END
    if state["memory"]["decision_only"]:
        return "finalize_response"
    return "answer_casually" if _is_casual(state) else "recall_memories"


def route_to_output(state: AgentState) -> Finish | Literal["guard_output"]:
    """Toda respuesta pasa por el control de salida. Si no la hay, no hay nada que controlar."""
    return route_to_finish(state) if state.get("error") and not state.get("response") else "guard_output"


def route_to_finish(state: AgentState) -> Finish:
    """El final de cualquier recorrido. Sin memoria, el de siempre."""
    turn = state.get("memory")
    if not turn:
        return END
    if state.get("error") and not state.get("response"):
        # Lo que se ha hecho con la propuesta hay que decirlo, aunque el resto del mensaje no se pueda responder.
        return "finalize_response" if turn["outcome"] and turn["notice"] else END
    guard = state.get("guard")
    if _is_casual(state) or (guard and guard["replaced"]):
        return "finalize_response"
    return "self_evaluate" if memory_nodes.has_more_to_evaluate(turn) else "finalize_response"


def _next_source(state: AgentState, done: tuple[str, ...] = ()) -> Source:
    plan = state["plan"]
    if plan["incidents"] and "incidents" not in done:
        return "check_incidents"
    if plan["inventory"] and "inventory" not in done:
        return "check_stock"
    return "retrieve_context" if plan["documentation"] else "compose_response"


def route_after_selection(
    state: AgentState,
) -> Source | Finish | Literal["ask_for_details", "acknowledge_statement"]:
    if state.get("error"):
        return route_to_finish(state)
    plan = state["plan"]
    if not (plan["incidents"] or plan["inventory"] or plan["documentation"]):
        return "ask_for_details" if plan["missing"] else "acknowledge_statement"
    return _next_source(state)


def route_after_incidents(state: AgentState) -> Source:
    return _next_source(state, done=("incidents",))


def route_after_stock(state: AgentState) -> Source:
    return _next_source(state, done=("incidents", "inventory"))


def route_after_retrieval(
    state: AgentState,
) -> Finish | Literal["generate_response", "no_context_response", "compose_response"]:
    if state.get("error"):
        # Los datos operativos ya consultados no se pierden porque falle la documentación.
        return "compose_response" if nodes.is_composed(state) else route_to_finish(state)
    return "generate_response" if state.get("context") else "no_context_response"


def route_after_documentation(state: AgentState) -> Finish | Literal["compose_response", "guard_output"]:
    return "compose_response" if nodes.is_composed(state) else route_to_output(state)


def build_graph(
    rag: Any,
    router: nodes.Router,
    mcp: McpTools,
    checkpointer: BaseCheckpointSaver,
    memory: memory_nodes.AgentMemory,
    guard: guard_nodes.AgentGuard,
) -> CompiledStateGraph:
    """Grafo compilado. `compile()` comprueba que todas las aristas llevan a nodos que existen."""
    finish = ["self_evaluate", "finalize_response", END]
    try:
        graph = StateGraph(AgentState, context_schema=memory_nodes.AgentContext)
        graph.add_node("receive_question", nodes.make_receive_question(rag))
        graph.add_node("handle_invalid_question", nodes.make_handle_invalid_question(rag))
        graph.add_node("guard_input", guard_nodes.make_guard_input(guard))
        graph.add_node("refuse_request", guard_nodes.refuse_request)
        graph.add_node("answer_casually", guard_nodes.make_answer_casually(guard))
        graph.add_node("guard_output", guard_nodes.make_guard_output(nodes.documentary_part))
        graph.add_node("select_sources", nodes.make_select_sources(rag, router))
        graph.add_node("acknowledge_statement", nodes.acknowledge_statement)
        graph.add_node("ask_for_details", nodes.ask_for_details)
        graph.add_node("check_incidents", nodes.make_check_incidents(mcp))
        graph.add_node("check_stock", nodes.make_check_stock(mcp))
        graph.add_node("retrieve_context", nodes.make_retrieve_context(rag))
        graph.add_node("generate_response", nodes.make_generate_response(rag))
        graph.add_node("no_context_response", nodes.make_no_context_response(rag))
        graph.add_node("compose_response", nodes.compose_response)
        graph.add_node("resolve_proposal", memory_nodes.make_resolve_proposal(memory))
        graph.add_node("recall_memories", memory_nodes.make_recall_memories(memory))
        graph.add_node("self_evaluate", memory_nodes.make_self_evaluate(memory, nodes.documentary_part))
        graph.add_node("finalize_response", memory_nodes.finalize_response)

        graph.add_edge(START, "receive_question")
        graph.add_conditional_edges(
            "receive_question", route_after_receive, ["guard_input", "handle_invalid_question"]
        )
        graph.add_conditional_edges(
            "guard_input",
            route_after_guard,
            ["refuse_request", "resolve_proposal", "answer_casually", "select_sources", END],
        )
        graph.add_conditional_edges(
            "resolve_proposal",
            route_after_proposal,
            ["recall_memories", "answer_casually", "finalize_response", END],
        )
        graph.add_edge("recall_memories", "select_sources")
        graph.add_conditional_edges(
            "select_sources",
            route_after_selection,
            [
                "check_incidents",
                "check_stock",
                "retrieve_context",
                "compose_response",
                "ask_for_details",
                "acknowledge_statement",
                "finalize_response",
                END,
            ],
        )
        graph.add_conditional_edges(
            "check_incidents", route_after_incidents, ["check_stock", "retrieve_context", "compose_response"]
        )
        graph.add_conditional_edges("check_stock", route_after_stock, ["retrieve_context", "compose_response"])
        graph.add_conditional_edges(
            "retrieve_context",
            route_after_retrieval,
            ["generate_response", "no_context_response", "compose_response", "finalize_response", END],
        )
        for written in ("generate_response", "no_context_response"):
            graph.add_conditional_edges(
                written, route_after_documentation, ["compose_response", "guard_output", "finalize_response", END]
            )
        graph.add_edge("handle_invalid_question", END)
        graph.add_edge("refuse_request", END)
        for last in ("ask_for_details", "acknowledge_statement", "compose_response", "answer_casually"):
            graph.add_edge(last, "guard_output")
        graph.add_conditional_edges("guard_output", route_to_finish, finish)
        graph.add_edge("self_evaluate", "finalize_response")
        graph.add_edge("finalize_response", END)
        return graph.compile(checkpointer=checkpointer)
    except Exception as error:
        raise AgentBuildError(f"No se ha podido construir el grafo del agente: {error}") from error
