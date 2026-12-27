"""Grafo del agente: routing condicional, construcción y compilación.

    START → receive_question ─┬─ válida ───→ retrieve_context ─┬─ con contexto ─→ generate_response ───→ END
                              │                                ├─ sin contexto ─→ no_context_response ─→ END
                              │                                └─ error ────────────────────────────────→ END
                              └─ inválida ─→ handle_invalid_question ─→ END
"""

from typing import Any, Literal

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.agent import nodes
from app.agent.state import AgentState


class AgentBuildError(RuntimeError):
    """El grafo no se puede construir: es un error de programación y la API no debe arrancar con él."""


def route_after_receive(state: AgentState) -> Literal["retrieve_context", "handle_invalid_question"]:
    return "handle_invalid_question" if state.get("error") else "retrieve_context"


def route_after_retrieval(state: AgentState) -> Literal["generate_response", "no_context_response", "__end__"]:
    if state.get("error"):
        return END
    return "generate_response" if state.get("context") else "no_context_response"


def build_graph(rag: Any, checkpointer: BaseCheckpointSaver) -> CompiledStateGraph:
    """Grafo compilado. `compile()` comprueba que todas las aristas llevan a nodos que existen."""
    try:
        graph = StateGraph(AgentState)
        graph.add_node("receive_question", nodes.make_receive_question(rag))
        graph.add_node("handle_invalid_question", nodes.make_handle_invalid_question(rag))
        graph.add_node("retrieve_context", nodes.make_retrieve_context(rag))
        graph.add_node("generate_response", nodes.make_generate_response(rag))
        graph.add_node("no_context_response", nodes.make_no_context_response(rag))

        graph.add_edge(START, "receive_question")
        graph.add_conditional_edges(
            "receive_question", route_after_receive, ["retrieve_context", "handle_invalid_question"]
        )
        graph.add_conditional_edges(
            "retrieve_context", route_after_retrieval, ["generate_response", "no_context_response", END]
        )
        graph.add_edge("handle_invalid_question", END)
        graph.add_edge("generate_response", END)
        graph.add_edge("no_context_response", END)
        return graph.compile(checkpointer=checkpointer)
    except Exception as error:
        raise AgentBuildError(f"No se ha podido construir el grafo del agente: {error}") from error
