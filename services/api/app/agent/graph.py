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
"""

from typing import Any, Literal

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.agent import nodes
from app.agent.operational_api import OperationalApi
from app.agent.state import AgentContext, AgentState

Source = Literal["check_incidents", "check_stock", "retrieve_context", "compose_response"]


class AgentBuildError(RuntimeError):
    """El grafo no se puede construir: es un error de programación y la API no debe arrancar con él."""


def route_after_receive(state: AgentState) -> Literal["select_sources", "handle_invalid_question"]:
    return "handle_invalid_question" if state.get("error") else "select_sources"


def _next_source(state: AgentState, done: tuple[str, ...] = ()) -> Source:
    plan = state["plan"]
    if plan["incidents"] and "incidents" not in done:
        return "check_incidents"
    if plan["inventory"] and "inventory" not in done:
        return "check_stock"
    return "retrieve_context" if plan["documentation"] else "compose_response"


def route_after_selection(state: AgentState) -> Source | Literal["ask_for_details", "__end__"]:
    if state.get("error"):
        return END
    plan = state["plan"]
    if plan["missing"] and not (plan["incidents"] or plan["inventory"] or plan["documentation"]):
        return "ask_for_details"
    return _next_source(state)


def route_after_incidents(state: AgentState) -> Source:
    return _next_source(state, done=("incidents",))


def route_after_stock(state: AgentState) -> Source:
    return _next_source(state, done=("incidents", "inventory"))


def route_after_retrieval(
    state: AgentState,
) -> Literal["generate_response", "no_context_response", "compose_response", "__end__"]:
    if state.get("error"):
        # Los datos operativos ya consultados no se pierden porque falle la documentación.
        return "compose_response" if nodes.is_composed(state) else END
    return "generate_response" if state.get("context") else "no_context_response"


def route_after_documentation(state: AgentState) -> Literal["compose_response", "__end__"]:
    return "compose_response" if nodes.is_composed(state) else END


def build_graph(
    rag: Any, router: nodes.Router, api: OperationalApi, checkpointer: BaseCheckpointSaver
) -> CompiledStateGraph:
    """Grafo compilado. `compile()` comprueba que todas las aristas llevan a nodos que existen."""
    try:
        graph = StateGraph(AgentState, context_schema=AgentContext)
        graph.add_node("receive_question", nodes.make_receive_question(rag))
        graph.add_node("handle_invalid_question", nodes.make_handle_invalid_question(rag))
        graph.add_node("select_sources", nodes.make_select_sources(rag, router))
        graph.add_node("ask_for_details", nodes.ask_for_details)
        graph.add_node("check_incidents", nodes.make_check_incidents(api))
        graph.add_node("check_stock", nodes.make_check_stock(api))
        graph.add_node("retrieve_context", nodes.make_retrieve_context(rag))
        graph.add_node("generate_response", nodes.make_generate_response(rag))
        graph.add_node("no_context_response", nodes.make_no_context_response(rag))
        graph.add_node("compose_response", nodes.compose_response)

        graph.add_edge(START, "receive_question")
        graph.add_conditional_edges(
            "receive_question", route_after_receive, ["select_sources", "handle_invalid_question"]
        )
        graph.add_conditional_edges(
            "select_sources",
            route_after_selection,
            ["check_incidents", "check_stock", "retrieve_context", "compose_response", "ask_for_details", END],
        )
        graph.add_conditional_edges(
            "check_incidents", route_after_incidents, ["check_stock", "retrieve_context", "compose_response"]
        )
        graph.add_conditional_edges("check_stock", route_after_stock, ["retrieve_context", "compose_response"])
        graph.add_conditional_edges(
            "retrieve_context",
            route_after_retrieval,
            ["generate_response", "no_context_response", "compose_response", END],
        )
        graph.add_conditional_edges("generate_response", route_after_documentation, ["compose_response", END])
        graph.add_conditional_edges("no_context_response", route_after_documentation, ["compose_response", END])
        graph.add_edge("handle_invalid_question", END)
        graph.add_edge("ask_for_details", END)
        graph.add_edge("compose_response", END)
        return graph.compile(checkpointer=checkpointer)
    except Exception as error:
        raise AgentBuildError(f"No se ha podido construir el grafo del agente: {error}") from error
