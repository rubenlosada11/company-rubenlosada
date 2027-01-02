"""Departamentos que participan en una propuesta y sus responsables (`CONTEXT-agentic-workflows.es.md` §2.1).

Es la única lista: el modelo elige entre estos identificadores y el responsable lo pone el código. Lo que no encaja en ninguno
queda como necesidad sin asignar (`UnassignedNeed`), nunca con un responsable supuesto.
"""

from dataclasses import dataclass

from app.rfp.contracts import DepartmentId, Service


@dataclass(frozen=True)
class Department:
    department_id: DepartmentId
    name: str
    owner: str
    contributes: str
    service: Service


DEPARTMENTS: dict[str, Department] = {
    item.department_id: item
    for item in (
        Department(
            "warehouse",
            "Warehouse Operations",
            "Ana Whitfield",
            "capacidad de almacenamiento, costo por pallet/SKU y tiempo de onboarding",
            "warehousing",
        ),
        Department(
            "lastmile",
            "Last Mile and Carrier Management",
            "Carlos Vega",
            "costo por envío, transportistas disponibles según destino y SLA de entrega",
            "last_mile",
        ),
        Department(
            "reverse",
            "Reverse Logistics",
            "Sofía Ramos",
            "costo y tiempo de procesamiento de devoluciones",
            "reverse_logistics",
        ),
    )
}

SERVICE_LABELS: dict[str, str] = {
    "warehousing": "almacenamiento",
    "last_mile": "última milla",
    "reverse_logistics": "logística inversa (devoluciones)",
}


def describe() -> str:
    """La tabla del CONTEXT para los prompts."""
    return "\n".join(f"- `{item.department_id}` ({item.name}): aporta {item.contributes}." for item in DEPARTMENTS.values())
