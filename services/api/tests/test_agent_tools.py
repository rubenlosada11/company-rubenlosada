"""Tools del agente: cliente HTTP de solo lectura, incidencias, inventario, enrutamiento y redacción.

Los fallos de red se simulan con `httpx2.MockTransport`; las consultas correctas van contra las rutas reales de la API
(`TestClient`), con las bases temporales de `conftest.py`.
"""

import json
from types import SimpleNamespace

import httpx2
import openai
import pytest
from app.agent import answers, routing
from app.agent.incidents_tool import IncidentQuery, lookup_incidents
from app.agent.inventory_tool import StockQuery, lookup_stock, matches_text
from app.agent.operational_api import FAILURES, TIMEOUT_SECONDS, OperationalApi, get_api_url
from app.agent.routing import RoutingError, SourceRouter, build_plan
from app.incident_models import Branch, IncidentCategory, IncidentOrigin, IncidentStatus
from app.security import ConfigError
from pydantic import ValidationError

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


def mock_api(handler) -> OperationalApi:
    return OperationalApi(httpx2.Client(base_url="http://api.test", transport=httpx2.MockTransport(handler)))


def respond(status=200, body=None, **kwargs):
    kwargs = kwargs or {"json": body}
    return mock_api(lambda request: httpx2.Response(status, **kwargs))


def failing(error):
    def handler(request):
        raise error("detalle interno", request=request)

    return mock_api(handler)


FAULTS = [
    (failing(httpx2.ReadTimeout), "timeout"),
    (failing(httpx2.ConnectTimeout), "timeout"),
    (failing(httpx2.ConnectError), "connection_error"),
    (respond(500, {"detail": "Error interno del servidor."}), "http_error"),
    (respond(422, {"detail": []}), "http_error"),
    (respond(302, headers={"location": "http://otro.test"}), "http_error"),
    (respond(401, {"detail": "Token no válido."}), "authentication_error"),
    (respond(403, {"detail": "Sin permiso"}), "authentication_error"),
    (respond(200, content=b"<html>no es JSON</html>"), "invalid_response"),
    (respond(200, {"inesperado": True}), "invalid_response"),
    # 404 de una ruta que no existe (URL mal configurada): no significa que la incidencia no exista.
    (respond(404, {"detail": "Not Found"}), "http_error"),
]


# --- Cliente HTTP ------------------------------------------------------------------------------------------------------


def test_the_client_has_an_explicit_timeout_and_does_not_follow_redirects(monkeypatch):
    monkeypatch.delenv("TRACKFLOW_API_URL", raising=False)
    client = OperationalApi()._client
    assert TIMEOUT_SECONDS == 5.0
    assert client.timeout == httpx2.Timeout(5.0)
    assert client.follow_redirects is False and client.trust_env is False
    assert str(client.base_url).rstrip("/") == "http://127.0.0.1:8000"


@pytest.mark.parametrize("url", ["127.0.0.1:8000", "ftp://api", "http://", "http://usuario:clave@api", "http://api?x=1"])
def test_an_invalid_api_url_is_a_configuration_error(monkeypatch, url):
    monkeypatch.setenv("TRACKFLOW_API_URL", url)
    with pytest.raises(ConfigError, match="TRACKFLOW_API_URL"):
        get_api_url()


def test_the_api_does_not_start_with_an_invalid_url(monkeypatch):
    from app.main import app
    from fastapi.testclient import TestClient

    monkeypatch.setenv("TRACKFLOW_API_URL", "no-es-una-url")
    with pytest.raises(ConfigError), TestClient(app):
        pass


def test_every_request_is_a_get_with_the_token_of_the_user():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx2.Response(200, json=[] if request.url.path.endswith("s") else INCIDENT)

    api = mock_api(handler)
    lookup_incidents(IncidentQuery(incident_id=7), api, "token-de-ana")
    lookup_incidents(IncidentQuery(status="open", branch="central"), api, "token-de-ana")
    lookup_stock(StockQuery(sku="X"), api, "token-de-ana")
    lookup_stock(StockQuery(product_id=3), api, "token-de-ana")
    assert [(request.method, request.url.raw_path.decode()) for request in requests] == [
        ("GET", "/api/incidents/7"),
        ("GET", "/api/incidents?status=open&branch=central"),
        ("GET", "/inventory/products"),
        ("GET", "/inventory/products/3"),
    ]
    assert {request.headers["authorization"] for request in requests} == {"Bearer token-de-ana"}
    assert all(not request.content for request in requests)


def test_the_client_can_only_read():
    assert [name for name in vars(OperationalApi) if not name.startswith("_")] == ["get"]


def test_failures_are_logged_without_the_token_or_the_body(caplog):
    lookup_incidents(IncidentQuery(incident_id=7), respond(500, {"detail": "dato interno"}), "token-secreto")
    assert "/api/incidents/7: http_error" in caplog.text
    assert "token-secreto" not in caplog.text and "dato interno" not in caplog.text


# --- Tool de incidencias -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("api", "outcome"), FAULTS)
@pytest.mark.parametrize("query", [IncidentQuery(incident_id=7), IncidentQuery(status="open")])
def test_an_incident_failure_is_classified_and_has_no_data(api, outcome, query):
    result = lookup_incidents(query, api, "t")
    assert (result["outcome"], result["items"]) == (outcome, [])
    assert outcome in FAILURES
    text = answers.render_result(result)
    assert text.startswith("No he podido confirmar") and "detalle interno" not in text
    assert not any(label in text for label in answers.STATUS_LABELS.values())


def test_an_incident_is_returned_without_its_free_text():
    result = lookup_incidents(IncidentQuery(incident_id=7), respond(200, INCIDENT), "t")
    assert (result["outcome"], result["http_status"], result["arguments"]) == ("success", 200, {"incident_id": 7})
    assert result["items"] == [{k: v for k, v in INCIDENT.items() if k not in ("title", "description")}]


@pytest.mark.parametrize("change", [{"status": "cerrada"}, {"id": 8}, {"created_at": None}, {"branch": "madrid"}])
def test_an_answer_that_breaks_the_contract_is_rejected(change):
    result = lookup_incidents(IncidentQuery(incident_id=7), respond(200, {**INCIDENT, **change}), "t")
    assert result["outcome"] == "invalid_response"


def test_a_list_that_ignores_the_filters_is_rejected():
    result = lookup_incidents(IncidentQuery(status="open"), respond(200, [INCIDENT]), "t")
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


def test_the_real_routes_answer_the_tool(client):
    first, second = _create(client), _create(client, category="carrier_issue")
    client.patch(f"/api/incidents/{second}/status", json={"status": "in_progress"})
    api = OperationalApi(client)
    one = lookup_incidents(IncidentQuery(incident_id=second), api, None)
    assert (one["outcome"], one["items"][0]["status"]) == ("success", "in_progress")
    assert [item["id"] for item in lookup_incidents(IncidentQuery(status="open"), api, None)["items"]] == [first]
    missing = lookup_incidents(IncidentQuery(incident_id=482), api, None)
    assert (missing["outcome"], missing["http_status"]) == ("not_found", 404)
    assert answers.render_result(missing) == "No he encontrado ninguna incidencia con el número 482."


def test_the_real_routes_reject_the_tool_without_a_token(anon_client):
    result = lookup_incidents(IncidentQuery(incident_id=1), OperationalApi(anon_client), None)
    assert (result["outcome"], result["http_status"]) == ("authentication_error", 401)
    assert "permisos de acceso al gestor de incidencias" in answers.render_result(result)


# --- Tool de inventario ------------------------------------------------------------------------------------------------


@pytest.fixture
def stocked(client):
    """Los SKUs y movimientos del briefing, cargados con el seed del Hito 5."""
    from app.database import get_engine
    from app.seed_inventory import seed_inventory
    from sqlmodel import Session

    with Session(get_engine()) as session:
        seed_inventory(session, "00000000-0000-4000-8000-000000000000")
    return OperationalApi(client)


def _skus(result):
    return [item["sku"] for item in result["items"]]


def test_stock_by_sku_is_per_warehouse_and_never_added(stocked):
    result = lookup_stock(StockQuery(sku="clt snk w 42"), stocked, None)
    assert _skus(result) == ["CLT-SNK-W-42"]
    assert result["items"][0]["stock_by_warehouse"] == {"LA": 53, "ZGZ": 0}
    text = answers.render_result(result)
    assert "Los Ángeles: **53 unidades** · Zaragoza: **0 unidades**" in text


def test_stock_of_one_warehouse_only_shows_that_warehouse(stocked):
    result = lookup_stock(StockQuery(product="zapatillas", warehouse="ZGZ"), stocked, None)
    assert _skus(result) == ["CLT-SNK-W-42-Z"]
    text = answers.render_result(result)
    assert "Zaragoza: **28 unidades**" in text and "Los Ángeles" not in text


def test_a_product_without_stock_in_the_warehouse_says_zero(stocked):
    result = lookup_stock(StockQuery(sku="TEC-EAR-001", warehouse="ZGZ"), stocked, None)
    assert "Zaragoza: **0 unidades**" in answers.render_result(result)


def test_product_by_id_and_unknown_products(stocked):
    assert _skus(lookup_stock(StockQuery(product_id=3), stocked, None)) == ["TEC-EAR-001"]
    for query in (StockQuery(product_id=999), StockQuery(sku="NO-EXISTE"), StockQuery(product="lavadora")):
        result = lookup_stock(query, stocked, None)
        assert result["outcome"] == "not_found"
        assert answers.render_result(result) == "No he encontrado ese producto en el inventario."


@pytest.mark.parametrize(("api", "outcome"), FAULTS)
@pytest.mark.parametrize("query", [StockQuery(sku="CLT-SNK-W-42"), StockQuery(product_id=1)])
def test_an_inventory_failure_is_classified_and_has_no_figures(api, outcome, query):
    result = lookup_stock(query, api, "t")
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
    assert set(routing.FUNCTIONS) == {"search_documentation", "get_incidents", "get_stock", "ask_for_missing_data"}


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


def test_long_lists_are_counted_by_code_and_cut():
    incidents = [{**INCIDENT, "id": n} for n in range(1, 9)]
    result = lookup_incidents(IncidentQuery(status="in_progress"), respond(200, incidents), "t")
    text = answers.render_result(result)
    assert "Hay **8 incidencias** (estado: en curso)." in text and "Las 5 más recientes:" in text
    assert text.count("\n- ") == 5


def test_an_empty_list_is_an_answer_not_an_error():
    result = lookup_incidents(IncidentQuery(status="open"), respond(200, []), "t")
    assert answers.render_result(result) == "No hay ninguna incidencia registrada (estado: abierta)."


def test_the_composed_answer_separates_the_sources():
    results = [
        lookup_incidents(IncidentQuery(incident_id=7), respond(200, INCIDENT), "t"),
        lookup_stock(StockQuery(sku="X"), failing(httpx2.ReadTimeout), "t"),
    ]
    text = answers.compose(results, "Son 30 días.", None, truncated=True)
    titles = ["**Según el gestor de incidencias**", "**Según el inventario**", "**Según la documentación**"]
    assert [text.index(title) for title in titles] == sorted(text.index(title) for title in titles)
    assert "La incidencia 7 está **en curso**." in text and "no ha respondido a tiempo" in text
    assert text.endswith(answers.TRUNCATED)
