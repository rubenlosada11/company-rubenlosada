"""Errores que recibe el cliente MCP: `código: explicación`.

El código es estable y permite distinguir la causa sin interpretar el texto. Llegan como resultado de la tool con
`isError: true`. La falta de autenticación (401) y de permisos (403) se rechaza antes, en HTTP (`auth.py`).
"""

import logging
from typing import Literal

from fastmcp.exceptions import ToolError

ErrorCode = Literal[
    "invalid_arguments",
    "incident_not_found",
    "product_not_found",
    "invalid_transition",
    "inventory_read_only",
    "operation_not_allowed",
    "unknown_tool",
    "insufficient_scope",
    "backend_timeout",
    "backend_unavailable",
    "backend_auth_error",
    "backend_error",
    "internal_error",
]


class ToolFailure(ToolError):
    def __init__(self, code: ErrorCode, message: str) -> None:
        # Fallo previsto y ya registrado en `audit.py`: que FastMCP no lo repita como error.
        super().__init__(f"{code}: {message}", log_level=logging.DEBUG)
        self.code = code
        self.message = message


class InventoryReadOnly(ToolFailure):
    """Intento de modificar el inventario. La petición no llega a salir de este servidor."""

    def __init__(self, method: str, path: str) -> None:
        super().__init__(
            "inventory_read_only",
            f"el inventario es de solo lectura en este servidor: {method} {path} no se ha enviado. El stock se calcula "
            "con las entradas y salidas que se registran en el backoffice de TrackFlow.",
        )
