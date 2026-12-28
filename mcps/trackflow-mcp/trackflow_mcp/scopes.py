"""Catálogo de permisos: el scope que exige cada tool. Es la única fuente; una tool que no esté aquí no se publica."""

from enum import StrEnum


class Scope(StrEnum):
    INCIDENTS_READ = "incidents:read"
    INCIDENTS_WRITE = "incidents:write"
    INCIDENTS_MANAGE = "incidents:manage"
    INVENTORY_READ = "inventory:read"


TOOL_SCOPES: dict[str, Scope] = {
    "get_incident": Scope.INCIDENTS_READ,
    "list_incidents": Scope.INCIDENTS_READ,
    "create_incident": Scope.INCIDENTS_WRITE,
    "update_incident_status": Scope.INCIDENTS_MANAGE,
    "get_inventory_product": Scope.INVENTORY_READ,
    "list_inventory_products": Scope.INVENTORY_READ,
}
