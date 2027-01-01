"""Consultas del agente: incidencias, inventario, enrutamiento y redacción.

Las consultas correctas llegan a las rutas reales de la API (`TestClient`), con las bases temporales de `conftest.py`, a
través del doble del servidor MCP (`mcp_double.py`). El cliente MCP se prueba en `test_agent_mcp_client.py`.
"""

import json
from types import SimpleNamespace

import httpx
import httpx2
import openai
import pytest
from app.agent import answers, routing
from app.agent.incidents_tool import IncidentQuery, lookup_incidents
from app.agent.inventory_tool import StockQuery, lookup_stock, matches_text
from app.agent.mcp_client import FAILURES, McpTools
from app.agent.routing import RoutingError, SourceRouter, build_plan
from app.incident_models import Branch, IncidentCategory, IncidentOrigin, IncidentStatus
from pydantic import ValidationError

from tests.mcp_double import answering, broken, over_the_api, refusing

INCIDENT = {
    "id": 7,
    "title": "Pedido de Persona Ficticia",
    "description": "Texto libre con datos de un cliente",
    "category": "lost_parcel",
    "origin": "customer",
    "branch": "zaragoza_office",
    "status": "in_progress",
    "created_at": "2026-01-05T10:00:00Z",
    "updated_at": "2026-01-06T11:30:00Z",
}


FAULTS = [
    (broken(httpx.ReadTimeout, "initialize"), "timeout"),
    (broken(httpx.ConnectError, "initialize"), "connection_error"),
    (broken(httpx.Response(500), "initialize"), "http_error"),
    (broken(httpx.Response(403), "initialize"), "authentication_error"),
    (refusing("backend_unavailable: detalle interno"), "connection_error"),
    (refusing("backend_error: detalle interno"), "http_error"),
    (answering({"inesperado": True}), "invalid_response"),
    (McpTools(None), "not_configured"),
]


def one_incident(query, mcp):
    (result,) = lookup_incidents([query], mcp)
    return result


def one_stock(query, mcp):
    (result,) = lookup_stock([query], mcp)
    return result


# --- Incidencias -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("mcp", "outcome"), FAULTS)
@pytest.mark.parametrize("query", [IncidentQuery(incident_id=7), IncidentQuery(status="open")])
def test_an_incident_failure_is_classified_and_has_no_data(mcp, outcome, query):
    result = one_incident(query, mcp)
    assert (result["outcome"], result["total"], result["items"]) == (outcome, 0, [])
    assert outcome in FAILURES
    text = answers.render_result(result)
    assert text.startswith("No he podido confirmar") and "detalle interno" not in text
    assert not any(label in text for label in answers.STATUS_LABELS.values())


def test_an_incident_is_returned_without_its_free_text():
    result = one_incident(IncidentQuery(incident_id=7), answering(INCIDENT))
    assert (result["outcome"], result["error_code"], result["arguments"]) == ("success", None, {"incident_id": 7})
    assert result["items"] == [{k: v for k, v in INCIDENT.items() if k not in ("title", "description")}]


@pytest.mark.parametrize("change", [{"status": "cerrada"}, {"id": 8}, {"created_at": None}, {"branch": "madrid"}])
def test_an_answer_that_breaks_the_contract_is_rejected(change):
    result = one_incident(IncidentQuery(incident_id=7), answering({**INCIDENT, **change}))
    assert result["outcome"] == "invalid_response"


@pytest.mark.parametrize(
    "page",
    [
        {"total": 1, "incidents": [INCIDENT]},  # está en curso, no abierta: no se han aplicado los filtros
        {"total": 3, "incidents": []},  # dice que hay tres y no trae ninguna
        {"total": -1, "incidents": []},
    ],
)
def test_a_list_that_does_not_answer_the_query_is_rejected(page):
    result = one_incident(IncidentQuery(status="open"), answering(page))
    assert result["outcome"] == "invalid_response"


@pytest.mark.parametrize("arguments", [{"incident_id": 0}, {"incident_id": -1}, {"status": "cerrada"}, {"title": "x"}])
def test_the_input_contract_rejects_invalid_arguments(arguments):
    with pytest.raises(ValidationError):
        IncidentQuery.model_validate(arguments)


def test_the_incident_number_wins_over_the_filters():
    query = IncidentQuery(incident_id=7, status="open", origin="customer")
    assert query.model_dump(exclude_none=True) == {"incident_id": 7}


def _create(client, **changes):
    body = {"title": "T", "description": "D", "category": "lost_parcel", "origin": "customer", "branch": "la_office"}
    res = client.post("/api/incidents", json={**body, **changes})
    assert res.status_code == 201
    return res.json()["id"]


def test_the_real_routes_answer_the_query(client):
    first, second = _create(client), _create(client, category="carrier_issue")
    client.patch(f"/api/incidents/{second}/status", json={"status": "in_progress"})
    mcp = over_the_api(client).client()
    one = one_incident(IncidentQuery(incident_id=second), mcp)
    assert (one["outcome"], one["items"][0]["status"]) == ("success", "in_progress")
    assert [item["id"] for item in one_incident(IncidentQuery(status="open"), mcp)["items"]] == [first]
    missing = one_incident(IncidentQuery(incident_id=482), mcp)
    assert (missing["outcome"], missing["error_code"]) == ("not_found", "incident_not_found")
    assert answers.render_result(missing) == "No he encontrado ninguna incidencia con el número 482."


def test_a_failure_of_permissions_says_so():
    result = one_incident(IncidentQuery(incident_id=1), refusing("insufficient_scope: x"))
    assert result["outcome"] == "authentication_error"
    assert "permisos de acceso al gestor de incidencias" in answers.render_result(result)


# --- Inventario ------------------------------------------------------------------------------------------------


@pytest.fixture
def stocked(client):
    """Los SKUs y movimientos del briefing, cargados con el seed del Hito 5."""
    from app.database import get_engine
    from app.seed_inventory import seed_inventory
    from sqlmodel import Session

    with Session(get_engine()) as session:
        seed_inventory(session, "00000000-0000-4000-8000-000000000000")
    return over_the_api(client).client()


def _skus(result):
    return [item["sku"] for item in result["items"]]


def test_stock_by_sku_is_per_warehouse_and_never_added(stocked):
    result = one_stock(StockQuery(sku="clt snk w 42"), stocked)
    assert _skus(result) == ["CLT-SNK-W-42"]
    assert result["items"][0]["stock_by_warehouse"] == {"LA": 53, "ZGZ": 0}
    text = answers.render_result(result)
    assert "Los Ángeles: **53 unidades** · Zaragoza: **0 unidades**" in text


def test_stock_of_one_warehouse_only_shows_that_warehouse(stocked):
    result = one_stock(StockQuery(product="zapatillas", warehouse="ZGZ"), stocked)
    assert _skus(result) == ["CLT-SNK-W-42-Z"]
    text = answers.render_result(result)
    assert "Zaragoza: **28 unidades**" in text and "Los Ángeles" not in text


def test_a_product_without_stock_in_the_warehouse_says_zero(stocked):
    result = one_stock(StockQuery(sku="TEC-EAR-001", warehouse="ZGZ"), stocked)
    assert "Zaragoza: **0 unidades**" in answers.render_result(result)


def test_product_by_id_and_unknown_products(stocked):
    assert _skus(one_stock(StockQuery(product_id=3), stocked)) == ["TEC-EAR-001"]
    for query in (StockQuery(product_id=999), StockQuery(sku="NO-EXISTE"), StockQuery(product="lavadora")):
        result = one_stock(query, stocked)
        assert result["outcome"] == "not_found"
        assert answers.render_result(result) == "No he encontrado ese producto en el inventario."


@pytest.mark.parametrize(("mcp", "outcome"), FAULTS)
@pytest.mark.parametrize("query", [StockQuery(sku="CLT-SNK-W-42"), StockQuery(product_id=1)])
def test_an_inventory_failure_is_classified_and_has_no_figures(mcp, outcome, query):
    result = one_stock(query, mcp)
    assert (result["outcome"], result["items"]) == (outcome, [])
    text = answers.render_result(result)
    assert text.startswith("No he podido confirmar el stock") and "unidades" not in text


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("zapatillas", True),
        ("Zapatilla blanca", True),
        ("zapatillas de PureStep", True),
        ("clasicas talla 42", True),
        ("zapatillas negras", False),
        ("talla 4", False),
        ("de la", False),
        ("s", False),
    ],
)
def test_matches_text(text, found):
    product = {"name": "Zapatilla blanca clásica - Talla 42", "client_name": "PureStep Footwear"}
    assert matches_text(text, product) is found


# --- Enrutamiento ------------------------------------------------------------------------------------------------------


def call(name, **arguments):
    return name, json.dumps(arguments)


def test_plan_for_several_sources():
    question = "¿Qué procedimiento aplica a la incidencia 482, cómo está y cuánto queda del SKU CLT-SNK-W-42?"
    plan = build_plan(
        [
            call("search_documentation", query="¿Qué procedimiento se sigue?"),
            call("get_incidents", incident_ids=[482], status="open"),
            call("get_stock", skus=["CLT-SNK-W-42"]),
        ],
        question,
    )
    assert plan == {
        "documentation": True,
        "documentation_query": "¿Qué procedimiento se sigue?",
        "incidents": [{"incident_id": 482}],
        "inventory": [{"sku": "CLT-SNK-W-42"}],
        "missing": None,
        "truncated": False,
    }


@pytest.mark.parametrize(
    ("calls", "missing"),
    [
        ([call("get_incidents", incident_ids=[482])], "incident_id"),
        ([call("get_incidents", incident_ids=[12])], "incident_id"),  # «TRF-000012» no es la incidencia 12
        ([call("get_stock", skus=["CLT-SNK-W-42"])], "product"),
        ([call("get_stock", product_ids=[99])], "product"),
        ([call("ask_for_missing_data", missing="incident_id")], "incident_id"),
    ],
)
def test_identifiers_that_are_not_in_the_question_are_never_looked_up(calls, missing):
    plan = build_plan(calls, "¿Cómo va mi incidencia TRF-000012?")
    assert (plan["incidents"], plan["inventory"], plan["missing"]) == ([], [], missing)


def test_an_invented_number_does_not_hide_the_one_that_was_written():
    plan = build_plan([call("get_incidents", incident_ids=[8, 15])], "¿Cómo está la 8?")
    assert (plan["incidents"], plan["missing"]) == ([{"incident_id": 8}], "incident_id")


@pytest.mark.parametrize(
    ("arguments", "queries"),
    [
        ({"skus": ["ABC-1", "ABC-2"], "warehouse": "LA"}, [{"sku": s, "warehouse": "LA"} for s in ("ABC-1", "ABC-2")]),
        ({"skus": ["ABC-1"], "products": ["zapatilla"]}, [{"sku": "ABC-1"}]),
        ({"products": ["zapatilla", "sérum"]}, [{"product": "zapatilla"}, {"product": "sérum"}]),
        ({"product_ids": [3]}, [{"product_id": 3}]),
        ({"warehouse": "ZGZ"}, [{"warehouse": "ZGZ"}]),
    ],
)
def test_stock_queries(arguments, queries):
    plan = build_plan([call("get_stock", **arguments)], "Zapatilla ABC-1, sérum ABC-2 y producto 3")
    assert (plan["inventory"], plan["missing"]) == (queries, None)


def test_without_calls_the_documentation_decides():
    assert build_plan([], "Hola")["documentation"] is True


def test_repeated_and_excess_queries():
    question = "¿Cómo están la 1, la 2, la 3 y la 4?"
    plan = build_plan([call("get_incidents", incident_ids=[1, 1, 2]), call("get_incidents", incident_ids=[3, 4])], question)
    assert [query["incident_id"] for query in plan["incidents"]] == [1, 2, 3]
    assert plan["truncated"] is True


@pytest.mark.parametrize(
    "calls",
    [
        [("delete_incident", "{}")],
        [("get_incidents", "{no es json")],
        [("get_incidents", "[1]")],
        [call("get_incidents", status="cerrada")],
        [call("get_stock", warehouse="MAD")],
        [call("get_stock", products=["x" * 121])],
    ],
)
def test_a_decision_that_cannot_be_understood_is_an_error(calls):
    with pytest.raises(RoutingError) as error:
        build_plan(calls, "¿?")
    assert "cerrada" not in str(error.value) and "MAD" not in str(error.value)


def test_the_functions_offered_to_the_model_only_read():
    assert set(routing.FUNCTIONS) == {
        "search_documentation",
        "get_incidents",
        "get_stock",
        "ask_for_missing_data",
        "no_request",
    }


def test_a_message_that_asks_for_nothing_has_an_empty_plan():
    nothing = build_plan([call("no_request")], "Gracias, resuelto")
    assert not any(nothing.values())
    both = build_plan([call("no_request"), call("search_documentation", query="q")], "SEUR ya no va. ¿Y MRW?")
    assert both["documentation"] is True


class FakeGateway:
    """Cliente del SDK de OpenAI: guarda la petición y devuelve (o lanza) lo indicado."""

    def __init__(self, result):
        self.result, self.options, self.request = result, None, None
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def with_options(self, **options):
        self.options = options
        return self

    def _create(self, **request):
        self.request = request
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def router_with(gateway):
    rag = SimpleNamespace(
        load_settings=lambda: SimpleNamespace(generation_model="modelo"), get_llm_client=lambda settings: gateway
    )
    return SourceRouter(rag)


def test_the_router_uses_native_tool_calling_without_silent_waits():
    function = SimpleNamespace(name="get_incidents", arguments='{"incident_ids": [35]}')
    message = SimpleNamespace(tool_calls=[SimpleNamespace(type="function", function=function)])
    gateway = FakeGateway(SimpleNamespace(choices=[SimpleNamespace(message=message)]))
    assert router_with(gateway)("¿Qué categoría tiene el ticket 35?")["incidents"] == [{"incident_id": 35}]
    assert gateway.options == {"timeout": 20.0, "max_retries": 0}
    assert gateway.request["tools"] == routing.TOOLS and gateway.request["model"] == "modelo"


@pytest.mark.parametrize(
    "result",
    [
        openai.APITimeoutError(request=httpx2.Request("POST", "http://gateway.test")),
        openai.APIConnectionError(request=httpx2.Request("POST", "http://gateway.test")),
        SimpleNamespace(choices=[]),
    ],
)
def test_a_gateway_failure_is_a_routing_error(result):
    with pytest.raises(RoutingError):
        router_with(FakeGateway(result))("¿?")


# --- Redacción ---------------------------------------------------------------------------------------------------------


def test_every_value_of_the_api_has_a_label():
    assert set(answers.STATUS_LABELS) == set(IncidentStatus)
    assert set(answers.CATEGORY_LABELS) == set(IncidentCategory)
    assert set(answers.ORIGIN_LABELS) == set(IncidentOrigin)
    assert set(answers.BRANCH_LABELS) == set(Branch)


def test_long_lists_are_counted_and_cut():
    incidents = [{**INCIDENT, "id": n} for n in range(1, 6)]
    result = one_incident(IncidentQuery(status="in_progress"), answering({"total": 8, "incidents": incidents}))
    assert (result["total"], len(result["items"])) == (8, 5)
    text = answers.render_result(result)
    assert "Hay **8 incidencias** (estado: en curso)." in text and "Las 5 más recientes:" in text
    assert text.count("\n- ") == 5


def test_an_empty_list_is_an_answer_not_an_error():
    result = one_incident(IncidentQuery(status="open"), answering({"total": 0, "incidents": []}))
    assert answers.render_result(result) == "No hay ninguna incidencia registrada (estado: abierta)."


def test_the_composed_answer_separates_the_sources():
    results = [
        one_incident(IncidentQuery(incident_id=7), answering(INCIDENT)),
        one_stock(StockQuery(sku="X"), broken(httpx.ReadTimeout, "initialize")),
    ]
    text = answers.compose(results, "Son 30 días.", None, truncated=True)
    titles = ["**Según el gestor de incidencias**", "**Según el inventario**", "**Según la documentación**"]
    assert [text.index(title) for title in titles] == sorted(text.index(title) for title in titles)
    assert "La incidencia 7 está **en curso**." in text and "no ha respondido a tiempo" in text
    assert text.endswith(answers.TRUNCATED)
