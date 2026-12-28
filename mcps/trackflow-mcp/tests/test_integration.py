"""Servidor MCP completo con la API real de TrackFlow (datos temporales) y un cliente MCP de verdad.

Tarda unos 20 s: arranca la API en otro proceso, con el entorno de `services/api` (`uv sync` allí la primera vez).
"""

import asyncio

import httpx2
import pytest
from fastmcp import Client
from fastmcp.client.auth import BearerAuth
from fastmcp.client.transports import StreamableHttpTransport
from trackflow_mcp.scopes import TOOL_SCOPES

from tests.conftest import ALL_SCOPES
from tests.support.running import real_api, running_mcp


@pytest.fixture(scope="module")
def stack():
    with real_api() as api, running_mcp(api["url"], api["email"], api["password"]) as (settings, idp):
        yield api, settings, idp


def _api_get(api, path):
    return httpx2.get(api["url"] + path, headers={"Authorization": f"Bearer {api['token']}"}).json()


def _run(stack, steps, scope=ALL_SCOPES):
    _, settings, idp = stack

    async def run():
        async with Client(StreamableHttpTransport(settings.server_url, auth=BearerAuth(idp.token(scope)))) as client:
            return await steps(client)

    return asyncio.run(run())


def test_discovery_with_a_real_client(stack):
    tools = _run(stack, lambda client: client.list_tools(), scope="")
    assert {tool.name for tool in tools} == set(TOOL_SCOPES)


def test_the_life_cycle_of_an_incident(stack):
    async def steps(client):
        async def call(tool, **arguments):
            result = await client.call_tool(tool, arguments, raise_on_error=False)
            return result.content[0].text if result.is_error else result.structured_content

        new = {"title": "Prueba", "description": "Creada por un test", "category": "other", "origin": "internal", "branch": "central"}
        created = await call("create_incident", **new)
        key = {"incident_id": created["id"]}
        return created, [
            await call("update_incident_status", **key, status="resolved"),
            await call("update_incident_status", **key, status="in_progress"),
            await call("update_incident_status", **key, status="resolved"),
            await call("update_incident_status", **key, status="open"),
            await call("get_incident", **key),
            await call("get_incident", incident_id=999_999),
        ]

    created, (skipped, progress, resolved, reopened, final, missing) = _run(stack, steps)
    assert created["status"] == "open"
    assert skipped.startswith("invalid_transition: ") and "in_progress" in skipped
    assert (progress["status"], resolved["status"], final["status"]) == ("in_progress", "resolved", "resolved")
    assert reopened.startswith("invalid_transition: ") and missing.startswith("incident_not_found: ")
    # Contrastado con la API, sin pasar por el servidor MCP.
    stored = _api_get(stack[0], f"/api/incidents/{created['id']}")
    assert (stored["title"], stored["status"]) == ("Prueba", "resolved")


def test_the_figures_are_the_ones_of_the_api(stack):
    async def steps(client):
        listed = await client.call_tool("list_incidents", {"status": "discarded", "limit": 100})
        products = await client.call_tool("list_inventory_products", {})
        return listed.structured_content, products.structured_content

    listed, products = _run(stack, steps)
    assert listed["total"] == len(_api_get(stack[0], "/api/incidents?status=discarded")) > 0
    assert products["products"] == _api_get(stack[0], "/inventory/products")
    assert products["total"] > 0


def test_the_inventory_does_not_change_whatever_the_client_tries(stack):
    before = _api_get(stack[0], "/inventory/products")

    async def steps(client):
        attempts = [
            ("update_inventory_product", {"sku_id": 1, "current_stock": 0}),
            ("get_inventory_product", {"sku_id": 1, "current_stock": 0}),
            ("list_inventory_products", {"warehouse": "LA", "method": "DELETE"}),
        ]
        return [await client.call_tool(*attempt, raise_on_error=False) for attempt in attempts]

    assert all(result.is_error for result in _run(stack, steps))
    assert _api_get(stack[0], "/inventory/products") == before
