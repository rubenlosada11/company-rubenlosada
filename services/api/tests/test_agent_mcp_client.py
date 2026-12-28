"""Cliente MCP del agente: configuración, OAuth, sesión, clasificación de fallos y ausencia de otra vía a los gestores."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest
from app.agent import mcp_client
from app.agent.mcp_client import FAILURES, McpSettings, McpTools
from app.security import ConfigError

from tests.mcp_double import SETTINGS, McpDouble, broken, refusing

ENV = {
    "TRACKFLOW_MCP_URL": SETTINGS.url,
    "MCP_OAUTH_TOKEN_URL": SETTINGS.token_url,
    "MCP_CLIENT_ID": SETTINGS.client_id,
    "MCP_CLIENT_SECRET": SETTINGS.client_secret,
}


@pytest.fixture
def configure(monkeypatch):
    def _configure(**changes):
        for name, value in {**ENV, **changes}.items():
            monkeypatch.setenv(name, value)

    return _configure


# --- Configuración -----------------------------------------------------------------------------------------------------


def test_settings_come_from_the_environment_and_hide_the_secret(configure):
    configure()
    assert McpSettings.from_env() == SETTINGS
    assert SETTINGS.client_secret not in repr(McpSettings.from_env())


def test_without_configuration_the_agent_says_so_without_any_request(configure):
    configure(**dict.fromkeys(ENV, ""))
    settings = McpSettings.from_env()
    assert settings is None
    (response,) = McpTools(settings).call([("get_incident", {"incident_id": 7})])
    assert (response.outcome, response.data) == ("not_configured", None)


@pytest.mark.parametrize("missing", ENV)
def test_an_incomplete_configuration_is_an_error_that_does_not_show_values(configure, missing):
    configure(**{missing: " "})
    with pytest.raises(ConfigError, match=missing) as error:
        McpSettings.from_env()
    assert SETTINGS.client_secret not in str(error.value)


@pytest.mark.parametrize("name", ["TRACKFLOW_MCP_URL", "MCP_OAUTH_TOKEN_URL"])
@pytest.mark.parametrize(
    "url",
    [
        "127.0.0.1:8100/mcp",
        "ftp://127.0.0.1/mcp",
        "http://",
        "http://mcp.example/mcp",  # el token viajaría sin cifrar
        "https://usuario:clave@mcp.example/mcp",
        "https://mcp.example/mcp?x=1",
        "https://mcp.example:99999/mcp",
    ],
)
def test_unsafe_urls_are_rejected(configure, name, url):
    configure(**{name: url})
    with pytest.raises(ConfigError, match=name):
        McpSettings.from_env()


@pytest.mark.parametrize("url", ["https://mcp.example/mcp", "http://localhost:8100/mcp", "http://[::1]:8100/mcp"])
def test_safe_urls_are_accepted(configure, url):
    configure(TRACKFLOW_MCP_URL=url)
    assert McpSettings.from_env().url == url


def test_the_api_does_not_start_with_a_broken_configuration(configure):
    from app.main import app
    from fastapi.testclient import TestClient

    configure(TRACKFLOW_MCP_URL="no-es-una-url")
    with pytest.raises(ConfigError), TestClient(app):
        pass


# --- OAuth -------------------------------------------------------------------------------------------------------------


def test_the_token_is_requested_for_this_server_with_read_scopes_only():
    double = McpDouble({"get_incident": lambda arguments: {"id": 7}})
    double.client().call([("get_incident", {"incident_id": 7})])
    assert double.token_requests == [
        {
            "grant_type": "client_credentials",
            "scope": "incidents:read inventory:read",
            "resource": SETTINGS.url,
            "basic": f"{SETTINGS.client_id}:{SETTINGS.client_secret}",
        }
    ]


def test_each_credential_only_travels_to_its_server():
    double = McpDouble({"get_incident": lambda arguments: {"id": 7}})
    double.client().call([("get_incident", {"incident_id": 7})])
    for request in double.requests:
        kind = request.headers["authorization"].split()[0]
        assert (kind, request.url.host) in {("Basic", "idp.test"), ("Bearer", "127.0.0.1")}
        assert SETTINGS.client_secret.encode() not in request.content


def test_the_token_is_reused_until_it_expires(monkeypatch):
    double = McpDouble({"get_incident": lambda arguments: {"id": 7}})
    tools = double.client()
    call = [("get_incident", {"incident_id": 7})]
    tools.call(call), tools.call(call)
    assert len(double.token_requests) == 1
    now = time.monotonic()
    monkeypatch.setattr(mcp_client.time, "monotonic", lambda: now + 280)  # le quedan 20 s de los 300
    assert tools.call(call)[0].outcome == "success"
    assert len(double.token_requests) == 2


def test_a_rejected_cached_token_is_renewed_once():
    double = McpDouble({"get_incident": lambda arguments: {"id": 7}})
    tools = double.client()
    tools.call([("get_incident", {"incident_id": 7})])
    double.valid_tokens = {"otro"}  # p. ej. el emisor ha cambiado su clave
    assert tools.call([("get_incident", {"incident_id": 7})])[0].outcome == "success"
    assert len(double.token_requests) == 2


def test_a_new_token_that_is_rejected_is_not_requested_again():
    double = McpDouble({}, fault=httpx.Response(401), on="initialize")
    (response,) = double.client().call([("get_incident", {"incident_id": 7})])
    assert (response.outcome, response.error_code) == ("authentication_error", "mcp_http_401")
    assert len(double.token_requests) == 1


# --- Sesión y descubrimiento -------------------------------------------------------------------------------------------


def _methods(double):
    return [json.loads(r.content)["method"] for r in double.requests if r.url.host == "127.0.0.1"]


def test_several_calls_share_one_session_and_keep_their_order():
    double = McpDouble({"get_incident": lambda arguments: {"id": arguments["incident_id"]}})
    responses = double.client().call([("get_incident", {"incident_id": n}) for n in (3, 1, 2)])
    assert [response.data["id"] for response in responses] == [3, 1, 2]
    assert all(response.duration_ms >= 0 for response in responses)
    assert _methods(double) == ["initialize", "notifications/initialized", "tools/list"] + ["tools/call"] * 3


def test_a_tool_that_the_server_does_not_offer_is_not_called():
    double = McpDouble({"get_incident": lambda arguments: {"id": 7}})
    responses = double.client().call([("otra", {}), ("get_incident", {"incident_id": 7})])
    assert [(r.outcome, r.error_code) for r in responses] == [("http_error", "mcp_tool_not_offered"), ("success", None)]
    assert [name for name, _ in double.calls] == ["get_incident"]


def test_the_answers_received_before_a_cut_are_kept():
    double = McpDouble({"get_incident": lambda arguments: {"id": arguments["incident_id"]}})

    def cut_after_first(arguments):
        double.fault = httpx.ConnectError
        return {"id": arguments["incident_id"]}

    double.tools["get_incident"] = cut_after_first
    responses = double.client().call([("get_incident", {"incident_id": n}) for n in (1, 2, 3)])
    assert [response.outcome for response in responses] == ["success", "connection_error", "connection_error"]


def test_simultaneous_questions_do_not_mix():
    tools = McpDouble({"get_incident": lambda arguments: {"id": arguments["incident_id"]}}).client()
    with ThreadPoolExecutor(8) as pool:
        ids = list(pool.map(lambda n: tools.call([("get_incident", {"incident_id": n})])[0].data["id"], range(1, 21)))
    assert ids == list(range(1, 21))


# --- Fallos ------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "outcome", "code"),
    [
        ("incident_not_found: no existe", "not_found", "incident_not_found"),
        ("product_not_found: no existe", "not_found", "product_not_found"),
        ("backend_timeout: x", "timeout", "backend_timeout"),
        ("backend_unavailable: x", "connection_error", "backend_unavailable"),
        ("backend_auth_error: x", "authentication_error", "backend_auth_error"),
        ("insufficient_scope: x", "authentication_error", "insufficient_scope"),
        ("backend_error: x", "http_error", "backend_error"),
        ("invalid_arguments: x", "http_error", "invalid_arguments"),
        ("Pedido de Persona Ficticia", "http_error", "unknown_error"),  # un texto libre nunca llega al trace
    ],
)
def test_the_errors_of_the_tools_are_told_apart(text, outcome, code):
    (response,) = refusing(text).call([("get_incident", {"incident_id": 7})])
    assert (response.outcome, response.error_code, response.data) == (outcome, code, None)


OK_WITHOUT_JSON = httpx.Response(200, content=b"<html>", headers={"content-type": "text/html"})
BROKEN_JSON = httpx.Response(200, content=b"{", headers={"content-type": "application/json"})


@pytest.mark.parametrize("on", ["initialize", "tools/list", "tools/call"])
@pytest.mark.parametrize(
    ("fault", "outcome", "code"),
    [
        (httpx.ReadTimeout, "timeout", "mcp_timeout"),
        (httpx.ConnectTimeout, "timeout", "mcp_timeout"),
        (httpx.ConnectError, "connection_error", "mcp_unreachable"),
        (httpx.Response(401), "authentication_error", "mcp_http_401"),
        (httpx.Response(403), "authentication_error", "mcp_http_403"),
        (httpx.Response(500), "http_error", "mcp_http_500"),
        (httpx.Response(404), "http_error", "mcp_protocol_error"),
        (httpx.Response(302, headers={"location": "https://otro.test/mcp"}), "http_error", "mcp_http_302"),
        (OK_WITHOUT_JSON, "invalid_response", "mcp_invalid_response"),
        (BROKEN_JSON, "invalid_response", "mcp_invalid_response"),
    ],
)
def test_a_failure_of_the_connection_is_classified_at_once(fault, outcome, code, on):
    start = time.perf_counter()
    (response,) = broken(fault, on).call([("get_incident", {"incident_id": 7})])
    assert (response.outcome, response.error_code, response.data) == (outcome, code, None)
    assert outcome in FAILURES and time.perf_counter() - start < mcp_client.TIMEOUT_SECONDS / 2


@pytest.mark.parametrize(
    ("fault", "outcome", "code"),
    [
        (httpx.Response(401, json={"error": "invalid_client"}), "authentication_error", "oauth_http_401"),
        (httpx.Response(400, json={"error": "invalid_scope"}), "authentication_error", "oauth_http_400"),
        (httpx.Response(503), "http_error", "oauth_http_503"),
        (httpx.Response(200, json={"token": "x"}), "authentication_error", "oauth_invalid_response"),
        (httpx.Response(200, content=b"<html>"), "authentication_error", "oauth_invalid_response"),
        (httpx.ConnectError, "connection_error", "mcp_unreachable"),
        (httpx.ReadTimeout, "timeout", "mcp_timeout"),
    ],
)
def test_without_a_token_nothing_is_sent_to_the_server(fault, outcome, code):
    double = McpDouble({"get_incident": dict}, fault=fault, on="token")
    (response,) = double.client().call([("get_incident", {"incident_id": 7})])
    assert (response.outcome, response.error_code) == (outcome, code)
    assert _methods(double) == []


def test_there_is_a_total_time_limit(monkeypatch):
    monkeypatch.setattr(mcp_client, "TIMEOUT_SECONDS", 0.3)

    class Slow(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            import asyncio

            await asyncio.sleep(30)

    start = time.perf_counter()
    responses = McpTools(SETTINGS, Slow()).call([("get_incident", {"incident_id": 7})] * 2)
    assert [response.outcome for response in responses] == ["timeout", "timeout"]
    assert time.perf_counter() - start < 5


def test_a_bug_is_not_disguised_as_a_failure_of_the_source():
    def bug(arguments):
        raise ZeroDivisionError

    with pytest.raises(ExceptionGroup):
        McpDouble({"get_incident": bug}).client().call([("get_incident", {"incident_id": 7})])


def test_failures_are_logged_without_secrets_arguments_or_messages(caplog):
    caplog.set_level("DEBUG")
    refusing("backend_error: dato interno").call([("list_incidents", {"status": "open"})])
    assert "tool MCP list_incidents: http_error (backend_error)" in caplog.text
    own = "\n".join(record.getMessage() for record in caplog.records if record.name.startswith("trackflow"))
    assert "dato interno" not in own and "status" not in own
    assert SETTINGS.client_secret not in caplog.text and "token-1" not in caplog.text


# --- Una sola vía ------------------------------------------------------------------------------------------------------


def test_the_agent_has_no_direct_access_to_the_managers():
    """Ni rutas de los gestores, ni sus bases, ni otro cliente HTTP: solo `mcp_client.py` abre conexiones."""
    sources = {path.name: path.read_text(encoding="utf-8") for path in Path(mcp_client.__file__).parent.glob("*.py")}
    for name, source in sources.items():
        for forbidden in ("/api/incidents", "/inventory", "incidents_table", "app.services", "TRACKFLOW_API"):
            assert forbidden not in source, f"{name}: {forbidden}"
        assert "import httpx" not in source or name == "mcp_client.py", name


def test_the_agent_only_names_reading_tools():
    double = McpDouble({})
    from app.agent.incidents_tool import IncidentQuery, lookup_incidents
    from app.agent.inventory_tool import StockQuery, lookup_stock

    requested = []
    double.call = lambda calls: requested.extend(calls) or [mcp_client.McpResponse("timeout", 0.0)] * len(calls)
    lookup_incidents([IncidentQuery(incident_id=7), IncidentQuery(status="open", branch="central")], double)
    lookup_stock([StockQuery(product_id=3), StockQuery(sku="X", warehouse="LA")], double)
    assert requested == [
        ("get_incident", {"incident_id": 7}),
        ("list_incidents", {"status": "open", "branch": "central", "limit": 5}),
        ("get_inventory_product", {"sku_id": 3}),
        ("list_inventory_products", {}),
    ]
