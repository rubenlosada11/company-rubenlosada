"""Redacción de los datos operativos y composición de la respuesta final.

Los datos de incidencias y stock los redacta este código, no el modelo: la respuesta solo puede contener lo que ha
devuelto la fuente, y esos datos no salen hacia el gateway del LLM (salvo la categoría de la incidencia, que
`documentation_question` añade a la búsqueda documental).
"""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from analisis_incidencias import gestor

from app.agent.mcp_client import Outcome
from app.agent.tools import MAX_LISTED, MAX_QUERIES, ToolName, ToolResult

# Mismas etiquetas que el backoffice (uis/backoffice/lib/data/incidents.ts).
STATUS_LABELS = {"open": "abierta", "in_progress": "en curso", "resolved": "resuelta", "discarded": "descartada"}
CATEGORY_LABELS = {
    "lost_parcel": "Paquete extraviado",
    "delivery_failure": "Fallo de entrega",
    "inventory_discrepancy": "Discrepancia de inventario",
    "carrier_issue": "Problema con el carrier",
    "returns_issue": "Problema en una devolución",
    "warehouse_incident": "Incidente en almacén",
    "system_failure": "Fallo de sistema",
    "client_complaint": "Queja de empresa cliente",
    "other": "Otra",
}
ORIGIN_LABELS = {"customer": "Cliente", "branch": "Sede", "internal": "Interno"}
BRANCH_LABELS = gestor.SEDES
WAREHOUSE_LABELS = {"LA": "Los Ángeles", "ZGZ": "Zaragoza"}

ASK_INCIDENT = "Para consultar el gestor de incidencias necesito el número de la incidencia. ¿Cuál es?"
ASK_PRODUCT = "Para consultar el inventario necesito el código de SKU o el nombre del producto. ¿Cuál es?"
MISSING_DATA = {"incident_id": ASK_INCIDENT, "product": ASK_PRODUCT}

DOCUMENTATION_UNAVAILABLE = "No he podido consultar la documentación en este momento. Inténtalo de nuevo más tarde."
DOCUMENTATION_SILENT = "La documentación no responde a esta pregunta."
NOTHING_ASKED = "Entendido. No me has pedido ningún dato, así que no he consultado nada."
MEMORY_NOTE = (
    "Me pediste recordarlo; no es documentación oficial. Si no coincide con ella, puede que la documentación esté sin "
    "actualizar."
)
TRUNCATED = f"Solo consulto {MAX_QUERIES} incidencias o productos por pregunta: el resto no está en esta respuesta."

SOURCE_NAMES: dict[ToolName, str] = {"incidents": "gestor de incidencias", "inventory": "inventario"}

_FAILURE_REASONS: dict[Outcome, str] = {
    "timeout": "no ha respondido a tiempo",
    "connection_error": "no está respondiendo",
    "http_error": "ha devuelto un error",
    "invalid_response": "ha devuelto datos que no son válidos",
    "not_configured": "no está conectado en este servidor",
}


def _date(value: str) -> str:
    return datetime.fromisoformat(value).strftime("%d/%m/%Y %H:%M UTC")


def _failure(result: ToolResult) -> str:
    source = SOURCE_NAMES[result["tool"]]
    arguments = result["arguments"]
    if "incident_id" in arguments:
        subject = f"el estado de la incidencia {arguments['incident_id']}"
    elif result["tool"] == "incidents":
        subject = "los datos de esas incidencias"
    else:
        subject = "el stock"
    if result["outcome"] == "authentication_error":
        return (
            f"No he podido confirmar {subject}: la consulta requiere comprobar los permisos de acceso al {source}."
        )
    return f"No he podido confirmar {subject} porque el {source} {_FAILURE_REASONS[result['outcome']]}."


def _incident(item: Mapping[str, Any]) -> str:
    return "\n".join(
        [
            f"La incidencia {item['id']} está **{STATUS_LABELS[item['status']]}**.",
            f"- Categoría: {CATEGORY_LABELS[item['category']]}",
            f"- Sede: {BRANCH_LABELS[item['branch']]}",
            f"- Origen: {ORIGIN_LABELS[item['origin']]}",
            f"- Registrada: {_date(item['created_at'])}",
            f"- Última actualización: {_date(item['updated_at'])}",
        ]
    )


def _incident_list(result: ToolResult) -> str:
    labels = {
        "status": ("estado", STATUS_LABELS),
        "category": ("categoría", CATEGORY_LABELS),
        "origin": ("origen", ORIGIN_LABELS),
        "branch": ("sede", BRANCH_LABELS),
    }
    filters = [f"{labels[field][0]}: {labels[field][1][value]}" for field, value in result["arguments"].items()]
    scope = f" ({'; '.join(filters)})" if filters else " en total"
    total = result["total"]
    if not total:
        return f"No hay ninguna incidencia registrada{scope}."
    noun = "1 incidencia" if total == 1 else f"{total} incidencias"
    lines = [f"Hay **{noun}**{scope}."]
    if total > MAX_LISTED:
        lines.append(f"Las {MAX_LISTED} más recientes:")
    lines += [
        f"- {item['id']}: {STATUS_LABELS[item['status']]}, {CATEGORY_LABELS[item['category']]}, "
        f"{BRANCH_LABELS[item['branch']]}, registrada el {_date(item['created_at'])}"
        for item in result["items"][:MAX_LISTED]
    ]
    return "\n".join(lines)


def _stock(result: ToolResult) -> str:
    warehouse = result["arguments"].get("warehouse")
    codes = [warehouse] if warehouse else list(WAREHOUSE_LABELS)
    items = result["items"]
    if not items:
        return "No hay ningún producto registrado en el inventario."
    lines = [
        f"- {item['sku']}, {item['name']} ({item['client_name']}): "
        + " · ".join(f"{WAREHOUSE_LABELS[code]}: **{item['stock_by_warehouse'][code]} unidades**" for code in codes)
        for item in items[:MAX_LISTED]
    ]
    heading = "Stock actual por SKU y almacén:"
    if len(items) > MAX_LISTED:
        heading = f"Stock actual por SKU y almacén (los primeros {MAX_LISTED} de {len(items)} productos):"
    return "\n".join([heading, *lines])


def render_result(result: ToolResult) -> str:
    """Texto de una consulta: sus datos, que no existe o que no se ha podido confirmar."""
    if result["outcome"] == "success":
        if result["tool"] == "inventory":
            return _stock(result)
        return _incident(result["items"][0]) if "incident_id" in result["arguments"] else _incident_list(result)
    if result["outcome"] == "not_found":
        if result["tool"] == "incidents":
            return f"No he encontrado ninguna incidencia con el número {result['arguments']['incident_id']}."
        return "No he encontrado ese producto en el inventario."
    return _failure(result)


def _memories(memories: Sequence[Mapping[str, Any]]) -> str:
    """Los recuerdos, tal como se aprobaron. Como los datos operativos, los escribe este código y no el modelo."""
    lines = [
        f"- {item['content']} (aprobado el {datetime.fromisoformat(item['approved_at']).strftime('%d/%m/%Y')})"
        for item in memories
    ]
    return "\n".join(lines) + f"\n\n{MEMORY_NOTE}"


def compose(
    results: Sequence[ToolResult],
    documentation: str | None,
    missing: str | None,
    truncated: bool = False,
    memories: Sequence[Mapping[str, Any]] = (),
) -> str:
    """Respuesta final. Cada bloque dice de qué fuente sale; `documentation` ya viene redactada por el RAG."""
    sections: dict[str, list[str]] = {}
    if memories:
        # Primero: es lo que el usuario ya ha tenido que corregir alguna vez.
        sections["**Según tu memoria**"] = [_memories(memories)]
    for result in results:
        sections.setdefault(f"**Según el {SOURCE_NAMES[result['tool']]}**", []).append(render_result(result))
    if documentation:
        sections["**Según la documentación**"] = [documentation]
    if len(sections) == 1 and not documentation and not memories:
        blocks = ["\n\n".join(texts) for texts in sections.values()]
        # Una sola fuente: basta con citarla al final, como hace el RAG. Solo si ha dado algún dato.
        if succeeded := [result for result in results if result["outcome"] == "success"]:
            blocks.append(f"Fuente: {SOURCE_NAMES[succeeded[0]['tool']]}")
    else:
        blocks = [f"{title}\n\n" + "\n\n".join(texts) for title, texts in sections.items()]
    if missing:
        blocks.append(MISSING_DATA[missing])
    if truncated:
        blocks.append(TRUNCATED)
    return "\n\n".join(blocks)
