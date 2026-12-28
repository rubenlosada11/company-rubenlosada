import json
import logging
from collections.abc import Callable
from typing import Any

import httpx2
import pytest

from tests.support.idp import FakeIdp
from tests.support.running import running_mcp

ALL_SCOPES = "incidents:read incidents:write incidents:manage inventory:read"
SERVICE_TOKEN = "token-de-la-cuenta-de-servicio"
SERVICE_PASSWORD = "clave-de-servicio"

INCIDENT = {
    "id": 7,
    "title": "Pedido de Persona Ficticia",
    "description": "Texto libre con datos de un cliente",
    "category": "lost_parcel",
    "origin": "customer",
    "branch": "zaragoza_office",
    "status": "open",
    "created_at": "2026-01-05T10:00:00Z",
    "updated_at": "2026-01-06T11:30:00Z",
}
PRODUCT = {
    "id": 2,
    "name": "Producto Ficticio",
    "sku": "FIC-001",
    "client_name": "Marca Ficticia",
    "category": "fashion",
    "warehouse": "ZGZ",
    "current_stock": 28,
    "stock_by_warehouse": {"LA": 0, "ZGZ": 28},
}


class FakeApi:
    """La API de TrackFlow vista desde la red: guarda cada petición que sale del servidor MCP."""

    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.answers: dict[tuple[str, str], Any] = {}
        self.logins = 0

    @property
    def calls(self) -> list[tuple[str, str]]:
        """Peticiones de negocio (sin el login)."""
        return [(r.method, r.url.path) for r in self.requests if r.url.path != "/auth/login"]

    def on(self, method: str, path: str, status: int = 200, body: Any = None, error: type | None = None) -> None:
        self.answers[method, path] = error or (status, body)

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if request.url.path == "/auth/login" and ("POST", "/auth/login") not in self.answers:
            self.logins += 1
            return httpx2.Response(200, json={"access_token": SERVICE_TOKEN, "token_type": "bearer", "expires_in": 1800})
        answer = self.answers.get((request.method, request.url.path), (404, {"detail": "Not Found"}))
        if isinstance(answer, type):
            raise answer("detalle interno", request=request)
        return httpx2.Response(answer[0], json=answer[1])


class Mcp:
    """Cliente HTTP crudo: los tests de seguridad tienen que ver los códigos y las cabeceras, no lo que interpreta un SDK."""

    def __init__(self, url: str, idp: FakeIdp, api: FakeApi) -> None:
        self.url, self.idp, self.api = url, idp, api
        self.origin = url.removesuffix("/mcp")

    def rpc(self, method: str, params: dict | None = None, token: str | None = None, **headers: str) -> httpx2.Response:
        headers = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-11-25", **headers}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
        return httpx2.post(self.url, json=body, headers=headers, timeout=20)

    def call(self, tool: str, arguments: dict | None = None, scope: str = ALL_SCOPES) -> httpx2.Response:
        return self.rpc("tools/call", {"name": tool, "arguments": arguments or {}}, self.idp.token(scope))

    def result(self, tool: str, arguments: dict | None = None, scope: str = ALL_SCOPES) -> dict:
        response = self.call(tool, arguments, scope)
        assert response.status_code == 200, response.text
        return response.json()["result"]

    def data(self, tool: str, arguments: dict | None = None) -> dict:
        result = self.result(tool, arguments)
        assert not result["isError"], result
        return result["structuredContent"]

    def error(self, tool: str, arguments: dict | None = None, scope: str = ALL_SCOPES) -> str:
        """Texto del error de la tool. Un fallo nunca trae datos."""
        result = self.result(tool, arguments, scope)
        assert result["isError"] and "structuredContent" not in result
        return result["content"][0]["text"]


@pytest.fixture(scope="session")
def _server():
    """Un servidor para todos los tests. Cada uno recibe una API simulada nueva (`mcp`)."""
    current: dict[str, Callable] = {}
    transport = httpx2.MockTransport(lambda request: current["api"](request))
    with running_mcp("http://api.test", "servicio@trackflow.test", SERVICE_PASSWORD, transport) as (settings, idp):
        yield settings, idp, current


@pytest.fixture
def mcp(_server) -> Mcp:
    settings, idp, current = _server
    current["api"] = api = FakeApi()
    api.on("GET", "/api/incidents/7", body=INCIDENT)
    api.on("GET", "/api/incidents", body=[INCIDENT])
    api.on("POST", "/api/incidents", 201, INCIDENT)
    api.on("PATCH", "/api/incidents/7/status", body={**INCIDENT, "status": "in_progress"})
    api.on("GET", "/inventory/products", body=[PRODUCT])
    api.on("GET", "/inventory/products/2", body=PRODUCT)
    return Mcp(settings.server_url, idp, api)


@pytest.fixture
def audit_log(caplog) -> Callable[[], list[dict]]:
    caplog.set_level(logging.INFO, logger="trackflow.mcp.audit")
    return lambda: [json.loads(r.getMessage()) for r in caplog.records if r.name == "trackflow.mcp.audit"]
