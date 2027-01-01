"""Grafo del agente: routing condicional, construcción y compilación.

    START → receive_question ─┬─ inválida → handle_invalid_question → END
                              └─ válida ──→ select_sources ─┬─ error ────────→ END
                                                            ├─ falta un dato → ask_for_details → END
                                                            └─ fuentes ──────→ (las que haga falta, en este orden)

    check_incidents → check_stock → retrieve_context ─┬─ con contexto → generate_response ───┐
                                                      └─ sin contexto → no_context_response ─┤
                                                                                             ▼
                              solo documentación → END      con datos operativos → compose_response → END

Los datos operativos van antes que la documentación porque el tipo de la incidencia encontrada mejora la búsqueda.

Si se sabe quién pregunta, la memoria (`memory/nodes.py`) rodea ese mismo recorrido:

    receive_question → resolve_proposal ─┬─ solo respondía a la propuesta ──────────────────────┐
                                         └─ hay algo más → recall_memories → select_sources …   │
                                                                                                ▼
                           … cualquier final con respuesta → self_evaluate → finalize_response → END
"""

from typing import Any, Literal

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.agent import nodes
from app.agent.mcp_client import McpTools
from app.agent.memory import nodes as memory_nodes
from app.agent.state import AgentState

Source = Literal["check_incidents", "check_stock", "retrieve_context", "compose_response"]
Finish = Literal["self_evaluate", "finalize_response", "__end__"]


class AgentBuildError(RuntimeError):
    """El grafo no se puede construir: es un error de programación y la API no debe arrancar con él."""


def route_after_receive(
    state: AgentState,
) -> Literal["resolve_proposal", "select_sources", "handle_invalid_question"]:
    if state.get("error"):
        return "handle_invalid_question"
    return "resolve_proposal" if state.get("memory") else "select_sources"


def route_after_proposal(state: AgentState) -> Literal["recall_memories", "finalize_response", "__end__"]:
    if state.get("error"):
        return END
    return "finalize_response" if state["memory"]["decision_only"] else "recall_memories"


def route_to_finish(state: AgentState) -> Finish:
    """El final de cualquier recorrido. Sin memoria, el de siempre."""
    turn = state.get("memory")
    if not turn:
        return END
    if state.get("error") and not state.get("response"):
        # Lo que se ha hecho con la propuesta hay que decirlo, aunque el resto del mensaje no se pueda responder.
        return "finalize_response" if turn["outcome"] and turn["notice"] else END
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


def route_after_documentation(state: AgentState) -> Finish | Literal["compose_response"]:
    return "compose_response" if nodes.is_composed(state) else route_to_finish(state)


def build_graph(
    rag: Any,
    router: nodes.Router,
    mcp: McpTools,
    checkpointer: BaseCheckpointSaver,
    memory: memory_nodes.AgentMemory,
) -> CompiledStateGraph:
    """Grafo compilado. `compile()` comprueba que todas las aristas llevan a nodos que existen."""
    finish = ["self_evaluate", "finalize_response", END]
    try:
        graph = StateGraph(AgentState, context_schema=memory_nodes.AgentContext)
        graph.add_node("receive_question", nodes.make_receive_question(rag))
        graph.add_node("handle_invalid_question", nodes.make_handle_invalid_question(rag))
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
            "receive_question",
            route_after_receive,
            ["resolve_proposal", "select_sources", "handle_invalid_question"],
        )
        graph.add_conditional_edges(
            "resolve_proposal", route_after_proposal, ["recall_memories", "finalize_response", END]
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
        graph.add_conditional_edges("generate_response", route_after_documentation, ["compose_response", *finish])
        graph.add_conditional_edges("no_context_response", route_after_documentation, ["compose_response", *finish])
        graph.add_edge("handle_invalid_question", END)
        for last in ("ask_for_details", "acknowledge_statement", "compose_response"):
            graph.add_conditional_edges(last, route_to_finish, finish)
        graph.add_edge("self_evaluate", "finalize_response")
        graph.add_edge("finalize_response", END)
        return graph.compile(checkpointer=checkpointer)
    except Exception as error:
        raise AgentBuildError(f"No se ha podido construir el grafo del agente: {error}") from error
