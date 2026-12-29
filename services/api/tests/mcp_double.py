"""Doble del servidor MCP y de su emisor OAuth, para los tests del agente.

Sustituye solo la red (`httpx.MockTransport`): habla JSON-RPC, así que el SDK de MCP y `langchain-mcp-adapters` son los
reales. El servidor de verdad se prueba en `mcps/trackflow-mcp/tests` y, con el agente, en `scripts/record_agent_runs.py`.
"""

import base64
import json
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs

import httpx
from app.agent.mcp_client import McpSettings, McpTools

SETTINGS = McpSettings("http://127.0.0.1:8100/mcp", "https://idp.test/token", "agente", "secreto-del-agente")

Tool = Callable[[dict[str, Any]], dict[str, Any]]


class ToolFailure(Exception):
    """La tool responde `isError: true` con este texto (`código: explicación`)."""


class McpDouble:
    def __init__(self, tools: dict[str, Tool] | None = None, *, fault: Any = None, on: str = "tools/call") -> None:
        """`fault`: respuesta o excepción de red al recibir el método `on` (`token`: al pedir el token)."""
        self.tools = tools or {}
        self.fault, self.on = fault, on
        self.token_requests: list[dict[str, str]] = []
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.requests: list[httpx.Request] = []
        self.valid_tokens: set[str] = set()

    def client(self, settings: McpSettings = SETTINGS) -> McpTools:
        return McpTools(settings, httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if str(request.url) == SETTINGS.token_url:
            return self._token(request)
        assert str(request.url) == SETTINGS.url, f"petición a otra dirección: {request.url}"
        if request.headers["authorization"].removeprefix("Bearer ") not in self.valid_tokens:
            return httpx.Response(401, json={"error": "invalid_token"})
        message = json.loads(request.content)
        if message["method"] == self.on and self.fault is not None:
            return self._fail(request)
        if message["method"] == "notifications/initialized":
            return httpx.Response(202)
        result = self._result(message["method"], message.get("params") or {})
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": message["id"], "result": result})

    def _fail(self, request: httpx.Request) -> httpx.Response:
        if isinstance(self.fault, httpx.Response):
            return self.fault
        raise self.fault("detalle interno", request=request)

    def _token(self, request: httpx.Request) -> httpx.Response:
        form = {name: values[0] for name, values in parse_qs(request.content.decode()).items()}
        basic = base64.b64decode(request.headers["authorization"].removeprefix("Basic ")).decode()
        self.token_requests.append({**form, "basic": basic})
        if self.on == "token":
            return self._fail(request)
        token = f"token-{len(self.token_requests)}"
        self.valid_tokens = {token}
        return httpx.Response(200, json={"access_token": token, "token_type": "Bearer", "expires_in": 300})

    def _result(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if method == "initialize":
            return {
                "protocolVersion": params["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "doble", "version": "1"},
            }
        if method == "tools/list":
            return {"tools": [{"name": name, "inputSchema": {"type": "object"}} for name in self.tools]}
        assert method == "tools/call", method
        self.calls.append((params["name"], params["arguments"]))
        try:
            data = self.tools[params["name"]](params["arguments"])
        except ToolFailure as failure:
            return {"content": [{"type": "text", "text": str(failure)}], "isError": True}
        return {"content": [{"type": "text", "text": json.dumps(data)}], "structuredContent": data, "isError": False}


def answering(data: Any) -> McpTools:
    """Todas las tools que usa el agente responden `data`."""
    names = ("get_incident", "list_incidents", "get_inventory_product", "list_inventory_products")
    return McpDouble(dict.fromkeys(names, lambda arguments: data)).client()


def refusing(text: str) -> McpTools:
    """Todas las tools responden con ese error."""

    def refuse(arguments: dict[str, Any]) -> dict[str, Any]:
        raise ToolFailure(text)

    names = ("get_incident", "list_incidents", "get_inventory_product", "list_inventory_products")
    return McpDouble(dict.fromkeys(names, refuse)).client()


def broken(fault: Any, on: str = "tools/call") -> McpTools:
    return McpDouble({"get_incident": dict}, fault=fault, on=on).client()


def over_the_api(client: Any) -> McpDouble:
    """Las cuatro tools de lectura sobre las rutas reales de la API (`TestClient`), con la forma del servidor MCP."""

    def fetch(path: str, missing: str, **params: Any) -> Any:
        response = client.get(path, params=params)
        if response.status_code == 404:
            raise ToolFailure(f"{missing}: no existe")
        assert response.status_code == 200, response.status_code
        return response.json()

    def list_incidents(arguments: dict[str, Any]) -> dict[str, Any]:
        limit = arguments.pop("limit")
        items = fetch("/api/incidents", "-", **arguments)
        return {"total": len(items), "incidents": items[:limit]}

    def list_products(arguments: dict[str, Any]) -> dict[str, Any]:
        items = fetch("/inventory/products", "-", **arguments)
        return {"total": len(items), "products": items}

    return McpDouble(
        {
            "get_incident": lambda a: fetch(f"/api/incidents/{a['incident_id']}", "incident_not_found"),
            "list_incidents": list_incidents,
            "get_inventory_product": lambda a: fetch(f"/inventory/products/{a['sku_id']}", "product_not_found"),
            "list_inventory_products": list_products,
        }
    )
