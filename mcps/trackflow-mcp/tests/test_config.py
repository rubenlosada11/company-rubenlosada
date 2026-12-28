"""Configuración: el servidor no arranca con valores ausentes o inseguros."""

import pytest
from trackflow_mcp.auth import ResourceAuth
from trackflow_mcp.config import ConfigError, Settings

from tests.support.idp import FakeIdp

ENV = {
    "MCP_SERVER_URL": "https://mcp.example.com/mcp",
    "MCP_OAUTH_ISSUER": "https://auth.example.com/realms/trackflow",
    "TRACKFLOW_API_EMAIL": "servicio@trackflow.test",
    "TRACKFLOW_API_PASSWORD": "clave-secreta",
}


def test_defaults_are_local():
    settings = Settings.from_env({**ENV, "MCP_SERVER_URL": ""})
    assert (settings.host, settings.server_url) == ("127.0.0.1", "http://127.0.0.1:8100/mcp")
    assert settings.api_url == "http://127.0.0.1:8000" and settings.allowed_origins == ()
    assert "clave-secreta" not in repr(settings)


@pytest.mark.parametrize("name", ["MCP_OAUTH_ISSUER", "TRACKFLOW_API_EMAIL", "TRACKFLOW_API_PASSWORD"])
def test_required_variables(name):
    with pytest.raises(ConfigError, match=name):
        Settings.from_env({**ENV, name: " "})


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("MCP_SERVER_URL", "http://mcp.example.com/mcp"),  # sin TLS fuera de este equipo
        ("MCP_SERVER_URL", "https://mcp.example.com"),
        ("MCP_SERVER_URL", "https://mcp.example.com/mcp?x=1"),
        ("MCP_OAUTH_ISSUER", "http://auth.example.com"),
        ("MCP_OAUTH_ISSUER", "auth.example.com"),
        ("TRACKFLOW_API_URL", "ftp://api"),
        ("TRACKFLOW_API_URL", "http://usuario:clave@api"),
        ("TRACKFLOW_API_URL", "http://api/v1"),
        ("MCP_SERVER_PORT", "0"),
        ("MCP_SERVER_PORT", "ocho"),
    ],
)
def test_invalid_values_stop_the_server(name, value):
    with pytest.raises(ConfigError, match=name):
        Settings.from_env({**ENV, name: value})


def _settings(issuer: str) -> Settings:
    return Settings("http://127.0.0.1:1/mcp", issuer, "http://api.test", "a@b.test", "x")


def test_without_the_identity_provider_the_server_does_not_start():
    with pytest.raises(ConfigError, match="configuración OIDC"):
        ResourceAuth(_settings("http://127.0.0.1:9"))


def test_the_provider_must_be_the_configured_issuer():
    idp = FakeIdp(audience="x")
    try:
        with pytest.raises(ConfigError, match="se identifica como"):
            ResourceAuth(_settings(idp.issuer.replace("127.0.0.1", "localhost")))
    finally:
        idp.close()
