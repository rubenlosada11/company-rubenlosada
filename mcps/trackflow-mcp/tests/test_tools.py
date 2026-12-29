"""Tools, adaptador a la API, solo lectura del inventario y registro de invocaciones."""

import asyncio
import json

import httpx2
import pytest
from analisis_incidencias import gestor
from trackflow_mcp.api import ALLOWED_ROUTES, TrackFlowApi, check_route
from trackflow_mcp.config import Settings
from trackflow_mcp.errors import InventoryReadOnly, ToolFailure
from trackflow_mcp.scopes import TOOL_SCOPES

from tests.conftest import INCIDENT, PRODUCT, SERVICE_PASSWORD, SERVICE_TOKEN
from tests.test_auth import ARGUMENTS


@pytest.fixture
def tools(mcp) -> dict[str, dict]:
    listed = mcp.rpc("tools/list", token=mcp.idp.token()).json()["result"]["tools"]
    return {tool["name"]: tool for tool in listed}


# --- Discovery ---------------------------------------------------------------------------------------------------------


def test_every_tool_documents_itself(tools):
    for name, tool in tools.items():
        assert f"`{TOOL_SCOPES[name].value}`" in tool["description"]
        assert tool["title"] and tool["outputSchema"]["properties"]
        schema = tool["inputSchema"]
        assert schema["additionalProperties"] is False
        assert all(field.get("description") for field in schema.get("properties", {}).values())


def test_the_accepted_values_are_the_ones_of_the_company(tools):
    schema = tools["create_incident"]["inputSchema"]
    assert set(schema["required"]) == {"title", "description", "category", "origin", "branch"}
    assert schema["properties"]["category"]["enum"] == list(gestor.CATEGORIAS)
    assert schema["properties"]["origin"]["enum"] == list(gestor.ORIGENES)
    assert schema["properties"]["branch"]["enum"] == list(gestor.SEDES)
    assert schema["properties"]["title"]["maxLength"] == gestor.LONGITUD_MAX_TITULO
    assert tools["update_incident_status"]["inputSchema"]["properties"]["status"]["enum"] == list(gestor.ESTADOS)


def test_the_hints_do_not_promise_more_than_the_tools_do(tools):
    writers = {name for name, tool in tools.items() if not tool["annotations"]["readOnlyHint"]}
    assert writers == {"create_incident", "update_incident_status"}
    for name in ("get_inventory_product", "list_inventory_products"):
        assert "SOLO LECTURA" in tools[name]["description"]


# --- Incidencias -------------------------------------------------------------------------------------------------------


def test_get_incident_does_not_expose_free_text(mcp):
    data = mcp.data("get_incident", {"incident_id": 7})
    assert data == {name: value for name, value in INCIDENT.items() if name not in ("title", "description")}
    assert mcp.api.calls == [("GET", "/api/incidents/7")]


def test_list_incidents_counts_all_and_returns_up_to_the_limit(mcp):
    mcp.api.on("GET", "/api/incidents", body=[{**INCIDENT, "id": n} for n in range(30, 0, -1)])
    data = mcp.data("list_incidents", {"status": "open", "branch": "zaragoza_office", "limit": 2})
    assert (data["total"], [item["id"] for item in data["incidents"]]) == (30, [30, 29])
    assert dict(mcp.api.requests[-1].url.params) == {"status": "open", "branch": "zaragoza_office"}


def test_create_incident_sends_exactly_the_fields_of_the_api(mcp):
    data = mcp.data("create_incident", ARGUMENTS["create_incident"])
    assert (data["id"], data["status"]) == (7, "open")
    assert json.loads(mcp.api.requests[-1].content) == ARGUMENTS["create_incident"]


def test_the_status_only_changes_through_its_own_endpoint(mcp):
    data = mcp.data("update_incident_status", {"incident_id": 7, "status": "in_progress"})
    assert data["status"] == "in_progress"
    assert mcp.api.calls == [("PATCH", "/api/incidents/7/status")]
    assert json.loads(mcp.api.requests[-1].content) == {"status": "in_progress"}
    for method, path in [("PATCH", "/api/incidents/7"), ("PUT", "/api/incidents/7"), ("DELETE", "/api/incidents/7")]:
        with pytest.raises(ToolFailure, match="operation_not_allowed"):
            check_route(method, path)


def test_an_invalid_transition_explains_why(mcp):
    detail = [{"field": "status", "loc": ["body", "status"], "msg": "No se puede pasar de open a resolved."}]
    mcp.api.on("PATCH", "/api/incidents/7/status", 400, {"detail": detail})
    text = mcp.error("update_incident_status", {"incident_id": 7, "status": "resolved"})
    assert text == "invalid_transition: status: No se puede pasar de open a resolved."


@pytest.mark.parametrize(
    ("tool", "arguments", "code"),
    [
        ("get_incident", {"incident_id": 482}, "incident_not_found"),
        ("update_incident_status", {"incident_id": 482, "status": "discarded"}, "incident_not_found"),
        ("get_inventory_product", {"sku_id": 482}, "product_not_found"),
    ],
)
def test_what_does_not_exist_is_not_found(mcp, tool, arguments, code):
    assert mcp.error(tool, arguments).startswith(f"{code}: ")


@pytest.mark.parametrize(
    ("tool", "arguments", "field"),
    [
        ("get_incident", {}, "incident_id"),
        ("get_incident", {"incident_id": 0}, "incident_id"),
        ("get_incident", {"incident_id": "7/status"}, "incident_id"),
        ("get_incident", {"incident_id": "../../inventory/products/2"}, "incident_id"),
        ("list_incidents", {"status": "cerrada"}, "status"),
        ("list_incidents", {"limit": 101}, "limit"),
        ("create_incident", {**ARGUMENTS["create_incident"], "title": "x" * 121}, "title"),
        ("create_incident", {**ARGUMENTS["create_incident"], "status": "resolved"}, "status"),
        ("update_incident_status", {"incident_id": 7, "status": "closed"}, "status"),
        ("list_inventory_products", {"warehouse": "MAD"}, "warehouse"),
        ("get_inventory_product", {"sku_id": 2, "current_stock": 99}, "current_stock"),
    ],
)
def test_invalid_arguments_never_reach_the_api(mcp, tool, arguments, field):
    text = mcp.error(tool, arguments)
    assert text.startswith("invalid_arguments: ") and field in text
    assert mcp.api.requests == []


# --- Fallos de la API --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        ({"status": 500, "body": {"detail": "detalle interno"}}, "backend_error"),
        ({"status": 302}, "backend_error"),
        ({"status": 403, "body": {"detail": "detalle interno"}}, "backend_auth_error"),
        ({"status": 401, "body": {"detail": "detalle interno"}}, "backend_auth_error"),
        ({"status": 200, "body": {"inesperado": True}}, "backend_error"),
        ({"status": 200, "body": {**INCIDENT, "id": 8}}, "backend_error"),
        ({"status": 200, "body": {**INCIDENT, "status": "cerrada"}}, "backend_error"),
        ({"error": httpx2.ReadTimeout}, "backend_timeout"),
        ({"error": httpx2.ConnectError}, "backend_unavailable"),
        ({"error": httpx2.ReadError}, "backend_unavailable"),
    ],
)
def test_a_failure_of_the_api_has_its_own_code_and_no_internal_details(mcp, answer, code):
    mcp.api.on("GET", "/api/incidents/7", **answer)
    text = mcp.error("get_incident", {"incident_id": 7})
    assert text.startswith(f"{code}: ") and "interno" not in text


@pytest.mark.parametrize(
    ("error", "sure"), [(httpx2.ConnectError, True), (httpx2.ReadTimeout, False), (httpx2.ReadError, False)]
)
def test_a_failed_write_never_says_that_it_was_done(mcp, error, sure):
    mcp.api.on("POST", "/api/incidents", error=error)
    text = mcp.error("create_incident", ARGUMENTS["create_incident"])
    assert ("No se ha hecho nada" in text) is sure and ("No se sabe" in text) is not sure
    assert mcp.api.calls == [("POST", "/api/incidents")]  # sin reintento: duplicaría la incidencia


def test_an_unexpected_error_is_masked(mcp, monkeypatch, audit_log):
    async def broken(*args, **kwargs):
        raise RuntimeError("detalle interno")

    monkeypatch.setattr(TrackFlowApi, "request", broken)
    text = mcp.error("get_incident", {"incident_id": 7})
    assert "detalle interno" not in text
    assert audit_log()[-1]["error_code"] == "internal_error"


# --- Cuenta de servicio ------------------------------------------------------------------------------------------------


def test_the_oauth_token_of_the_client_is_never_forwarded(mcp):
    token = mcp.idp.token("incidents:read")
    mcp.rpc("tools/call", {"name": "get_incident", "arguments": {"incident_id": 7}}, token)
    assert mcp.api.requests
    for request in mcp.api.requests:
        assert token not in str(request.headers) and token.encode() not in request.content
    assert mcp.api.requests[-1].headers["authorization"] == f"Bearer {SERVICE_TOKEN}"


def _settings() -> Settings:
    return Settings("http://127.0.0.1:1/mcp", "http://127.0.0.1:2", "http://api.test", "a@b.test", SERVICE_PASSWORD)


def test_an_expired_session_logs_in_again_once():
    tokens = iter(["primero", "segundo"])
    seen = []

    def handler(request):
        if request.url.path == "/auth/login":
            return httpx2.Response(200, json={"access_token": next(tokens)})
        seen.append(request.headers["authorization"])
        return httpx2.Response(401 if seen[-1] == "Bearer primero" else 200, json=[])

    async def run():
        api = TrackFlowApi(_settings(), httpx2.MockTransport(handler))
        return [(await api.request("GET", "/api/incidents")).status_code for _ in range(2)]

    assert asyncio.run(run()) == [200, 200]
    assert seen == ["Bearer primero", "Bearer segundo", "Bearer segundo"]


def test_a_rejected_service_account_is_a_controlled_error():
    async def run():
        api = TrackFlowApi(_settings(), httpx2.MockTransport(lambda request: httpx2.Response(401, json={})))
        await api.request("GET", "/api/incidents")

    with pytest.raises(ToolFailure, match="backend_auth_error") as error:
        asyncio.run(run())
    assert SERVICE_PASSWORD not in str(error.value)


# --- Inventario: solo lectura ------------------------------------------------------------------------------------------


def test_the_inventory_is_read_with_the_real_fields(mcp):
    assert mcp.data("get_inventory_product", {"sku_id": 2}) == PRODUCT
    assert mcp.data("list_inventory_products", {"warehouse": "ZGZ"}) == {"total": 1, "products": [PRODUCT]}
    assert dict(mcp.api.requests[-1].url.params) == {"warehouse": "ZGZ"}


WRITES = [
    ("POST", "/inventory/products"),
    ("PUT", "/inventory/products/2"),
    ("PATCH", "/inventory/products/2"),
    ("DELETE", "/inventory/products/2"),
    ("POST", "/inventory/orders/inbound"),
    ("POST", "/inventory/orders/outbound"),
    ("POST", "/api/incidents/../../inventory/orders/inbound"),
    ("post", "/INVENTORY/products"),
    ("BORRAR", "/inventory/products/2"),
]


@pytest.mark.parametrize(("method", "path"), WRITES)
def test_a_write_on_the_inventory_is_rejected_before_the_network(method, path):
    """Con el mismo cliente que usan las tools: es lo que le pasaría a una tool futura que intentase escribir."""
    sent = []

    def network(request):
        sent.append((request.method, request.url.path))
        return httpx2.Response(200, json={"access_token": "t"})

    async def run():
        await TrackFlowApi(_settings(), httpx2.MockTransport(network)).request(method, path, json={"quantity": 5})

    with pytest.raises(InventoryReadOnly) as error:
        asyncio.run(run())
    assert str(error.value).startswith("inventory_read_only: ") and "solo lectura" in str(error.value)
    assert sent == [("POST", "/auth/login")]  # solo el login; ninguna petición al inventario


def _hosts_contacted(path):
    hosts = []

    def network(request):
        hosts.append(request.url.host)
        return httpx2.Response(200, json={"access_token": "t"})

    async def run():
        await TrackFlowApi(_settings(), httpx2.MockTransport(network)).request("GET", path)

    try:
        asyncio.run(run())
    except ToolFailure as failure:
        return hosts, failure.code
    return hosts, None


@pytest.mark.parametrize("path", ["https://otro.example/api/incidents", "http://api.test:81/api/incidents", "//inventory/x"])
def test_a_route_to_another_server_is_rejected(path):
    assert _hosts_contacted(path) == (["api.test"], "operation_not_allowed")  # solo el login


def test_a_host_without_scheme_is_ignored_and_the_request_stays_in_the_api():
    hosts, _ = _hosts_contacted("//otro.example/api/incidents")
    assert set(hosts) == {"api.test"}


def test_the_allowlist_has_no_write_on_the_inventory():
    assert {method for method, path in ALLOWED_ROUTES if "inventory" in path} == {"GET"}
    assert [(m, p) for m, p in ALLOWED_ROUTES if m != "GET"] == [
        ("POST", "/auth/login"),
        ("POST", "/api/incidents"),
        ("PATCH", r"/api/incidents/\d+/status"),
    ]


@pytest.mark.parametrize("path", ["/inventory/orders", "/users", "/api/incidents/summary", "/inventory/products/2/x"])
def test_reads_that_are_not_needed_are_not_allowed_either(path):
    with pytest.raises(ToolFailure, match="operation_not_allowed"):
        check_route("GET", path)


@pytest.mark.parametrize("tool", ["update_inventory_product", "create_stock_entry", "set_stock"])
def test_a_client_that_tries_to_write_on_the_inventory_gets_an_explanation(mcp, tool):
    text = mcp.error(tool, {"sku_id": 2, "quantity": 5})
    assert text.startswith("unknown_tool: ") and "solo lectura" in text
    assert mcp.api.requests == []


# --- Registro ----------------------------------------------------------------------------------------------------------


def test_every_invocation_leaves_one_line(mcp, audit_log):
    mcp.data("get_incident", {"incident_id": 7})
    mcp.error("get_incident", {"incident_id": 482})
    mcp.error("get_incident", {"incident_id": 0})
    mcp.call("create_incident", ARGUMENTS["create_incident"], scope="incidents:read")
    mcp.rpc("tools/call", {"name": "get_incident", "arguments": {"incident_id": 7}})
    entries = audit_log()
    assert [(e.get("tool"), e.get("client_id"), e["outcome"], e.get("error_code"), e.get("http_status")) for e in entries] == [
        ("get_incident", "cliente-de-pruebas", "ok", None, None),
        ("get_incident", "cliente-de-pruebas", "error", "incident_not_found", None),
        ("get_incident", "cliente-de-pruebas", "error", "invalid_arguments", None),
        ("create_incident", "cliente-de-pruebas", "denied", "missing_required_scopes", 403),
        ("get_incident", None, "denied", "missing_auth_header", 401),
    ]
    assert all(entry["timestamp"].endswith("+00:00") and entry["duration_ms"] >= 0 for entry in entries)


def test_the_logs_have_no_secrets_nor_the_content_of_the_incidents(mcp, caplog):
    caplog.set_level("DEBUG")
    secret_text = "Datos personales de Persona Ficticia"
    token = mcp.idp.token("incidents:write")
    arguments = {**ARGUMENTS["create_incident"], "title": secret_text, "description": secret_text}
    mcp.rpc("tools/call", {"name": "create_incident", "arguments": arguments}, token)
    mcp.rpc("tools/call", {"name": "create_incident", "arguments": {**arguments, "category": secret_text}}, token)
    mcp.rpc("tools/call", {"name": f"tool-{secret_text}", "arguments": {}})
    expired = mcp.idp.token("incidents:write", exp=1)
    mcp.rpc("tools/list", token=expired)
    own = "\n".join(r.getMessage() + (r.exc_text or "") for r in caplog.records if not r.name.startswith("asyncio"))
    assert "create_incident" in own
    for secret in (token, expired, SERVICE_TOKEN, SERVICE_PASSWORD, secret_text, INCIDENT["title"]):
        assert secret not in own
