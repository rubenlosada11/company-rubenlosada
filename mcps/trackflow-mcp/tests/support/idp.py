"""Emisor OIDC mínimo, **solo para tests**: discovery, JWKS y `client_credentials`, con una clave RSA de usar y tirar.

Permite fabricar los tokens que un proveedor real nunca emitiría (caducados, con otra firma, sin `exp`…). La prueba con
un proveedor real, Keycloak, está en el README.
"""

import base64
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

KEY_ID = "clave-de-pruebas"


class FakeIdp:
    def __init__(self, audience: str) -> None:
        self.audience = audience
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        # client_id → (secreto, scopes que puede pedir)
        self.clients: dict[str, tuple[str, set[str]]] = {}
        self.jwks_requests = 0
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.issuer = f"http://127.0.0.1:{self._server.server_address[1]}"
        self.token_url = f"{self.issuer}/token"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def token(self, scope: str = "", *, key: Any = None, remove: tuple[str, ...] = (), **claims: Any) -> str:
        now = int(time.time())
        payload = {
            "iss": self.issuer,
            "aud": self.audience,
            "sub": "usuario-de-pruebas",
            "client_id": "cliente-de-pruebas",
            "iat": now,
            "exp": now + 300,
            "scope": scope,
            **claims,
        }
        payload = {name: value for name, value in payload.items() if name not in remove}
        return jwt.encode(payload, key or self.private_key, algorithm="RS256", headers={"kid": KEY_ID})

    def _documents(self) -> dict[str, dict[str, Any]]:
        jwk = jwt.algorithms.RSAAlgorithm.to_jwk(self.private_key.public_key(), as_dict=True)
        return {
            "/.well-known/openid-configuration": {
                "issuer": self.issuer,
                "authorization_endpoint": f"{self.issuer}/authorize",
                "token_endpoint": self.token_url,
                "jwks_uri": f"{self.issuer}/jwks",
                "response_types_supported": ["code"],
                "grant_types_supported": ["authorization_code", "client_credentials"],
                "code_challenge_methods_supported": ["S256"],
            },
            "/jwks": {"keys": [{**jwk, "kid": KEY_ID, "use": "sig", "alg": "RS256"}]},
        }

    def _client_credentials(self, authorization: str, form: dict[str, list[str]]) -> tuple[int, dict[str, Any]]:
        try:
            client_id, secret = base64.b64decode(authorization.removeprefix("Basic ")).decode().split(":", 1)
        except ValueError:
            return 401, {"error": "invalid_client"}
        expected, allowed = self.clients.get(client_id, (None, set()))
        if secret != expected:
            return 401, {"error": "invalid_client"}
        requested = form.get("scope", [""])[0].split()
        if not set(requested) <= allowed:
            return 400, {"error": "invalid_scope"}
        token = self.token(" ".join(requested), client_id=client_id)
        return 200, {"access_token": token, "token_type": "Bearer", "expires_in": 300}

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        idp = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                idp.jwks_requests += self.path == "/jwks"
                document = idp._documents().get(self.path)
                self._reply(200 if document else 404, document or {})

            def do_POST(self) -> None:
                form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
                self._reply(*idp._client_credentials(self.headers.get("Authorization", ""), form))

            def _reply(self, status: int, body: dict[str, Any]) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args: Any) -> None:
                pass

        return Handler
