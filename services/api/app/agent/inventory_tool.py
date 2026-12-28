"""Tool del inventario: `GET /inventory/products` y `GET /inventory/products/{id}` (solo lectura).

Contexto: `CONTEXT-gestor-inventario.es.md`. El stock es por SKU y por almacén (regla 6): las cifras de Los Ángeles y
Zaragoza nunca se suman. La API no busca por código ni por nombre: se filtra aquí el listado completo.
"""

import re
import unicodedata
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from app.agent.operational_api import OperationalApi
from app.agent.tools import ToolResult, tool_result
from app.inventory_schemas import SKURead, Warehouse

PATH = "/inventory/products"


class StockQuery(BaseModel):
    """Entrada: un producto por id, código de SKU o texto, y el almacén que interesa (opcional)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    product_id: int | None = Field(default=None, gt=0)
    sku: str | None = Field(default=None, max_length=64)
    product: str | None = Field(default=None, max_length=120)
    warehouse: Warehouse | None = None


# Salida: el mismo esquema con el que responde la API (`current_stock` y `stock_by_warehouse`, calculados).
_products = TypeAdapter(list[SKURead])


def normalize_code(code: str) -> str:
    """`clt snk w 42` y `CLT-SNK-W-42` son el mismo código."""
    return re.sub(r"[^a-z0-9]", "", code.casefold())


def _words(text: str) -> list[str]:
    plain = unicodedata.normalize("NFKD", text.casefold()).encode("ascii", "ignore").decode()
    return re.findall(r"[a-z0-9]+", plain)


_STOPWORDS = frozenset({"de", "del", "la", "las", "el", "los", "y", "para", "con", "en"})


def matches_text(text: str, product: dict[str, Any]) -> bool:
    """Todas las palabras del texto empiezan alguna palabra del nombre o de la marca (admite el plural)."""
    target = _words(f"{product['name']} {product['client_name']}")
    wanted = [word for word in _words(text) if word not in _STOPWORDS]

    def found(word: str) -> bool:
        stems = {word, word.removesuffix("s"), word.removesuffix("es")}
        return any(candidate.startswith(stem) for stem in stems if len(stem) > 1 for candidate in target) or (
            word in target
        )

    return bool(wanted) and all(found(word) for word in wanted)


def _select(items: list[dict[str, Any]], query: StockQuery) -> list[dict[str, Any]]:
    if query.sku:
        return [item for item in items if normalize_code(item["sku"]) == normalize_code(query.sku)]
    if query.product:
        items = [item for item in items if matches_text(query.product, item)]
    if query.warehouse:
        # Los que están registrados o tienen movimientos en ese almacén. Si ninguno, se muestran con su stock (0) allí.
        code = query.warehouse.value
        there = [item for item in items if item["warehouse"] == code or item["stock_by_warehouse"][code]]
        return there or items
    return items


def lookup_stock(query: StockQuery, api: OperationalApi, token: str | None) -> ToolResult:
    arguments = query.model_dump(mode="json", exclude_none=True)
    if query.product_id is not None:
        response = api.get(f"{PATH}/{query.product_id}", token, resource_id=query.product_id)
        payload = [response.body]
    else:
        response = api.get(PATH, token)
        payload = response.body
    if response.outcome != "success":
        return tool_result("inventory", arguments, response)
    try:
        items = [item.model_dump(mode="json") for item in _products.validate_python(payload)]
    except ValidationError:
        return tool_result("inventory", arguments, response, outcome="invalid_response")
    if query.product_id is not None:
        if items[0]["id"] != query.product_id:
            return tool_result("inventory", arguments, response, outcome="invalid_response")
        return tool_result("inventory", arguments, response, items)
    selected = _select(items, query)
    if not selected and (query.sku or query.product):
        return tool_result("inventory", arguments, response, outcome="not_found")
    return tool_result("inventory", arguments, response, selected)
