"""Tools del inventario (`/inventory`). Solo lectura: lo garantiza `api.py`, no este fichero."""

from typing import Annotated

from fastmcp import FastMCP
from pydantic import Field

from trackflow_mcp.api import TrackFlowApi
from trackflow_mcp.errors import ToolFailure
from trackflow_mcp.schemas import ProductList, ProductView, SkuId, Warehouse, parse, parse_list

PATH = "/inventory/products"

READ_ONLY = (
    "SOLO LECTURA: ni esta tool ni ninguna otra de este servidor puede crear o editar SKUs, registrar entradas o "
    "salidas, ni cambiar el stock. Requiere el scope `inventory:read`."
)


def register(mcp: FastMCP, api: TrackFlowApi) -> None:
    @mcp.tool(
        title="Consultar el stock de un SKU",
        description=(
            "Devuelve un producto del inventario de TrackFlow por su `id` numérico, con sus unidades en cada almacén. "
            "Si solo tienes el código o el nombre, búscalo antes en `list_inventory_products`. "
            f"{READ_ONLY} Errores: `product_not_found` si el id no existe."
        ),
        annotations={"readOnlyHint": True, "openWorldHint": False},
    )
    async def get_inventory_product(sku_id: SkuId) -> ProductView:
        response = await api.request("GET", f"{PATH}/{sku_id}")
        if response.status_code == 404:
            raise ToolFailure("product_not_found", f"no existe ningún SKU con el id {sku_id}.")
        if response.status_code != 200:
            raise ToolFailure("backend_error", f"respuesta inesperada de la API (HTTP {response.status_code}).")
        product = parse(ProductView, response)
        if product.id != sku_id:
            raise ToolFailure("backend_error", "la API ha devuelto otro SKU.")
        return product

    @mcp.tool(
        title="Listar el inventario",
        description=(
            "Lista los SKUs de TrackFlow con sus unidades en Los Ángeles y en Zaragoza, opcionalmente solo los "
            "registrados en un almacén. El stock es por SKU y por almacén: las dos cifras no se suman. Puede tardar "
            f"hasta 30 segundos en reflejar un movimiento. {READ_ONLY}"
        ),
        annotations={"readOnlyHint": True, "openWorldHint": False},
    )
    async def list_inventory_products(
        warehouse: Annotated[Warehouse | None, Field(description="LA=Los Ángeles; ZGZ=Zaragoza.")] = None,
    ) -> ProductList:
        response = await api.request("GET", PATH, params={"warehouse": warehouse} if warehouse else {})
        if response.status_code != 200:
            raise ToolFailure("backend_error", f"respuesta inesperada de la API (HTTP {response.status_code}).")
        products = parse_list(ProductView, response)
        return ProductList(total=len(products), products=products)
