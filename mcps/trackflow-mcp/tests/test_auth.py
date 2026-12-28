"""Autenticación y permisos, por HTTP contra el servidor en marcha. Los tokens los firma un emisor de pruebas."""

import base64
import json
import time

import httpx2
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from trackflow_mcp.scopes import TOOL_SCOPES, Scope

from tests.conftest import ALL_SCOPES

OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)

ARGUMENTS = {
    "get_incident": {"incident_id": 7},
    "list_incidents": {},
    "create_incident": {
        "title": "T",
        "description": "D",
        "category": "other",
        "origin": "internal",
        "branch": "central",
    },
    "update_incident_status": {"incident_id": 7, "status": "in_progress"},
    "get_inventory_product": {"sku_id": 2},
    "list_inventory_products": {},
}


def _hs256(idp) -> str:
    """Token firmado con la clave PÚBLICA como si fuera un secreto (confusión de algoritmos)."""
    claims = jwt.decode(idp.token(ALL_SCOPES), options={"verify_signature": False})
    return jwt.encode(claims, "x" * 40, algorithm="HS256", headers={"kid": "clave-de-pruebas"})


def _unsigned(idp) -> str:
    claims = jwt.decode(idp.token(ALL_SCOPES), options={"verify_signature": False})
    return jwt.encode(claims, None, algorithm="none", headers={"kid": "clave-de-pruebas"})


INVALID_TOKENS = {
    "sin token": (lambda idp: None, "missing_auth_header"),
    "malformado": (lambda idp: "no-es-un-jwt", "invalid_token"),
    "caducado": (lambda idp: idp.token(ALL_SCOPES, exp=int(time.time()) - 30), "invalid_token"),
    "sin caducidad": (lambda idp: idp.token(ALL_SCOPES, remove=("exp",)), "invalid_token"),
    "todavía no válido": (lambda idp: idp.token(ALL_SCOPES, nbf=int(time.time()) + 60), "invalid_token"),
    "otro emisor": (lambda idp: idp.token(ALL_SCOPES, iss="https://otro.example"), "invalid_issuer"),
    "otra audiencia": (lambda idp: idp.token(ALL_SCOPES, aud="https://otro.example/mcp"), "invalid_audience"),
    "sin audiencia": (lambda idp: idp.token(ALL_SCOPES, remove=("aud",)), "invalid_audience"),
    "otra firma": (lambda idp: idp.token(ALL_SCOPES, key=OTHER_KEY), "invalid_token"),
    "HS256": (_hs256, "invalid_token"),
    "sin firmar": (_unsigned, "invalid_token"),
}


@pytest.mark.parametrize("case", INVALID_TOKENS)
@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}),
        ("tools/list", {}),
        ("tools/call", {"name": "get_incident", "arguments": {"incident_id": 7}}),
        ("tools/call", {"name": "create_incident", "arguments": ARGUMENTS["create_incident"]}),
    ],
)
def test_without_a_valid_token_nothing_can_be_discovered_or_executed(mcp, case, method, params):
    make, code = INVALID_TOKENS[case]
    response = mcp.rpc(method, params, make(mcp.idp))
    assert (response.status_code, response.json()["error"]) == (401, code)
    challenge = response.headers["www-authenticate"]
    assert challenge.startswith("Bearer ") and f'resource_metadata="{mcp.origin}/.well-known/' in challenge
    assert "get_incident" not in response.text
    assert mcp.api.requests == []


@pytest.mark.parametrize("header", ["Basic dXNlcjpwYXNz", "Bearer", "token-suelto"])
def test_other_authorization_schemes_are_rejected(mcp, header):
    assert mcp.rpc("tools/list", Authorization=header).status_code == 401


@pytest.mark.parametrize("path", ["/", "/otra", "/mcp/otra", "/docs"])
def test_every_other_path_also_requires_a_token(mcp, path):
    assert httpx2.get(mcp.origin + path).status_code == 401


def test_a_valid_token_discovers_the_tools(mcp):
    response = mcp.rpc("tools/list", token=mcp.idp.token())
    assert response.status_code == 200
    assert {tool["name"] for tool in response.json()["result"]["tools"]} == set(TOOL_SCOPES)


@pytest.mark.parametrize("tool", TOOL_SCOPES)
def test_each_tool_works_with_only_its_scope(mcp, tool):
    result = mcp.result(tool, ARGUMENTS[tool], scope=TOOL_SCOPES[tool].value)
    assert not result["isError"] and mcp.api.calls


@pytest.mark.parametrize("tool", TOOL_SCOPES)
def test_each_tool_is_403_with_all_the_other_scopes(mcp, tool):
    """Los permisos son individuales: tener todos los demás no sirve."""
    others = " ".join(scope for scope in Scope if scope != TOOL_SCOPES[tool])
    for scope in ("", others):
        response = mcp.call(tool, ARGUMENTS[tool], scope=scope)
        assert (response.status_code, response.json()["error"]) == (403, "missing_required_scopes")
        assert response.json()["missing_scopes"] == [TOOL_SCOPES[tool].value]
    assert mcp.api.requests == []


def test_a_403_tells_the_client_which_scope_to_ask_for(mcp):
    """RFC 6750 §3.1 y especificación de MCP: con esto un cliente estándar sabe que el token vale y qué le falta."""
    response = mcp.call("create_incident", ARGUMENTS["create_incident"], scope="incidents:read otro:scope")
    challenges = response.headers.get_list("www-authenticate")
    assert challenges == [
        'Bearer error="insufficient_scope", error_description="Requires the incidents:write scope", '
        'scope="incidents:read incidents:write", '
        f'resource_metadata="{mcp.origin}/.well-known/oauth-protected-resource/mcp"'
    ]


@pytest.mark.parametrize("scope", ["incidents", "incidents:*", "INCIDENTS:READ", "incidents:read:all", "admin"])
def test_a_similar_scope_does_not_count(mcp, scope):
    assert mcp.call("get_incident", ARGUMENTS["get_incident"], scope=scope).status_code == 403


def test_the_token_can_carry_its_scopes_as_a_list(mcp):
    token = mcp.idp.token(scope=["incidents:read"])
    params = {"name": "get_incident", "arguments": {"incident_id": 7}}
    assert mcp.rpc("tools/call", params, token).status_code == 200


def _raw(mcp, body: str, scope: str) -> httpx2.Response:
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "Authorization": f"Bearer {mcp.idp.token(scope)}",
    }
    return httpx2.post(mcp.url, content=body, headers=headers)


def test_a_request_built_to_confuse_the_guard_does_not_execute_the_tool(mcp):
    """Lotes y claves duplicadas: la segunda comprobación, dentro de MCP, no depende de cómo se lea el cuerpo."""
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "create_incident", "arguments": ARGUMENTS["create_incident"]}}
    text = json.dumps(call)
    bodies = [
        json.dumps([call]),
        text.replace('"name": "create_incident"', '"name": "get_incident", "name": "create_incident"'),
        text.replace('"name": "create_incident"', '"name": "create_incident", "name": "get_incident"'),
        text.replace('"method": "tools/call"', '"method": "tools/list", "method": "tools/call"'),
    ]
    for body in bodies:
        _raw(mcp, body, "incidents:read")
    assert ("POST", "/api/incidents") not in mcp.api.calls


def test_the_inner_check_rejects_a_tool_without_its_scope(mcp, monkeypatch):
    """Segunda barrera, con la primera anulada."""
    monkeypatch.setattr("trackflow_mcp.auth._called_tool", lambda body: None)
    text = mcp.error("create_incident", ARGUMENTS["create_incident"], scope="incidents:read")
    assert text == "insufficient_scope: esta tool requiere el scope incidents:write."
    assert mcp.api.requests == []


def test_each_request_is_authorized_with_its_own_token(mcp):
    """Sin sesiones: el permiso de una petición no se queda para la siguiente."""
    assert mcp.call("get_incident", ARGUMENTS["get_incident"], scope="incidents:read").status_code == 200
    assert mcp.call("get_incident", ARGUMENTS["get_incident"], scope="inventory:read").status_code == 403
    assert "mcp-session-id" not in mcp.rpc("tools/list", token=mcp.idp.token()).headers


def test_the_signing_keys_are_cached_and_foreign_tokens_do_not_download_them(mcp):
    mcp.call("list_incidents")
    before = mcp.idp.jwks_requests
    for _ in range(5):
        mcp.call("list_incidents")
        mcp.rpc("tools/list", token=mcp.idp.token(iss="https://otro.example"))
        mcp.rpc("tools/list", token=mcp.idp.token(key=OTHER_KEY))
    assert mcp.idp.jwks_requests == before


@pytest.mark.parametrize("body", ["[" * 30_000 + "]" * 30_000, '{"a":' * 10_000 + "1" + "}" * 10_000])
def test_a_deeply_nested_body_does_not_break_the_guard(mcp, body):
    """El intérprete de JSON de Python falla con `RecursionError`, que no es un `ValueError`."""
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    assert httpx2.post(mcp.url, content=body, headers=headers).status_code == 401
    assert _raw(mcp, body, "incidents:read").status_code == 400


def test_a_token_with_deeply_nested_claims_is_rejected(mcp):
    header, claims = (
        base64.urlsafe_b64encode(part.encode()).rstrip(b"=").decode()
        for part in ('{"alg":"RS256","typ":"JWT"}', '{"iss":' + "[" * 20_000 + "]" * 20_000 + "}")
    )
    response = httpx2.post(mcp.url, json={}, headers={"Authorization": f"Bearer {header}.{claims}.AAAA"})
    assert response.status_code == 401


def test_a_body_that_is_too_large_is_rejected(mcp):
    response = mcp.call("create_incident", {**ARGUMENTS["create_incident"], "description": "x" * 70_000})
    assert response.status_code == 413 and mcp.api.requests == []


def test_the_protected_resource_metadata_is_public_and_complete(mcp):
    response = httpx2.get(f"{mcp.origin}/.well-known/oauth-protected-resource/mcp")
    assert response.status_code == 200
    assert response.json() == {
        "resource": mcp.url,
        "resource_name": "TrackFlow MCP",
        "authorization_servers": [mcp.idp.issuer],
        "scopes_supported": [scope.value for scope in Scope],
        "bearer_methods_supported": ["header"],
    }


def test_health_is_public_and_says_nothing_else(mcp):
    response = httpx2.get(f"{mcp.origin}/health")
    assert (response.status_code, response.json()) == (200, {"status": "ok"})


def test_a_request_for_another_host_is_rejected(mcp):
    response = mcp.rpc("tools/list", token=mcp.idp.token(), Host="atacante.example")
    assert response.status_code in (400, 403, 421)
    response = mcp.rpc("tools/list", token=mcp.idp.token(), Origin="https://atacante.example")
    assert response.status_code == 403
