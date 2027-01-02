"""Dobles de los tests de RFP: un modelo con respuestas escritas a mano, PDF mínimos y los tres documentos de muestra.

Lo usan `tests/pipelines/test_rfp_*.py` y `services/api/tests/rfp/`. Las respuestas siguen los PDF de `fixtures/rfp/`, así que
todas sus citas son reales; lo que hace el modelo de verdad con ellos se comprueba aparte (docs/agentic-workflows/rfp-intake.md).
"""

import threading
import uuid
from pathlib import Path

from app.rfp import files, store

FIXTURES = Path(__file__).parent / "fixtures" / "rfp"
MODAVIVA, LUNA, RAPIDSHIP = (FIXTURES / f"trackflow-request-{number}.pdf" for number in (1, 2, 3))


class ScriptedModel:
    """Responde según el agente que pregunta. Una lista son respuestas sucesivas; una excepción se lanza."""

    def __init__(self, answers: dict) -> None:
        self.answers = {name: list(value) if isinstance(value, list) else value for name, value in answers.items()}
        self.calls: list[tuple[str, str, str]] = []
        self.on_call = None
        self._lock = threading.Lock()

    def __call__(self, purpose, system, user, schema):
        with self._lock:
            self.calls.append((purpose, system, user))
            answer = self.answers[purpose]
            if isinstance(answer, list):
                answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if self.on_call:
            self.on_call(purpose)
        if isinstance(answer, BaseException):
            raise answer
        return schema.model_validate(answer)

    def purposes(self) -> list[str]:
        return [purpose for purpose, _, _ in self.calls]

    def prompt(self, purpose: str) -> str:
        return next(user for name, _, user in self.calls if name == purpose)


def quoted(quote: str, block_id: str, **values) -> dict:
    return {"quote": quote, "block_id": block_id, **values}


def finding(value: str, quote: str, block_id: str, amount: float | None = None, unit: str | None = None) -> dict:
    return quoted(quote, block_id, value=value, amount=amount, unit=unit)


def worker_answer(fields: str, aspects: list[dict], *, contradictions=(), **found) -> dict:
    """Ficha de un departamento: los campos que no se indican, vacíos."""
    return {**dict.fromkeys(fields.split()), **found, "key_aspects": aspects, "contradictions": list(contradictions)}


WAREHOUSE_FIELDS = "stored_goods monthly_orders location start_date storage_conditions order_preparation"
LASTMILE_FIELDS = (
    "monthly_orders destinations package_profile delivery_time carrier_requirements start_date carrier_rates_request"
)
REVERSE_FIELDS = "monthly_returns return_tasks acceptance_criteria processing_time origins start_date"


def workstream(department_id: str, requirements: list[dict], block_ids: list[str], objective="Preparar su parte.") -> dict:
    return {
        "department_id": department_id,
        "objective": objective,
        "requirements": requirements,
        "data_needed": ["Volumen"],
        "missing_information": [],
        "block_ids": block_ids,
    }


def inactive(department_id: str, reason="El cliente no lo pide.", quote=None) -> dict:
    return {"department_id": department_id, "reason": reason, "quote": quote}


def requests(**texts: str) -> list[dict]:
    return [{"department_id": name, "request": text} for name, text in texts.items()]


def modaviva_answers() -> dict:
    """RFP formal: almacén y devoluciones. Excluye la última milla y pide una integración con su ERP."""
    return {
        "classifier": {
            "sender_role": "prospective_client",
            "requests_logistics_services": True,
            "document_kind": "formal_rfp",
            "decision": "rfp",
            "confidence": "high",
            "reasons": ["ModaViva pide almacenamiento y gestión de devoluciones."],
            "evidence": [quoted("Issuing Organization: ModaViva, S.L.", "B04")],
            "ambiguous_elements": [],
        },
        "metadata": {
            "client_name": quoted("ModaViva, S.L.", "B04", text="ModaViva, S.L."),
            "client_country": quoted("marca de moda española", "B08", country="ES", text="España"),
            "services_requested": [
                quoted("Almacenamiento de aproximadamente 15.000 SKUs", "B10", service="warehousing"),
                quoted("Gestión de devoluciones", "B11", service="reverse_logistics"),
            ],
            "services_excluded": [
                quoted("No se requiere gestión de transportistas ni última milla", "B13", service="last_mile")
            ],
            "monthly_volume": None,
            "proposal_deadline": quoted(
                "Proposal Due Date: August 28, 2026", "B06", text="28 de agosto de 2026", iso_date="2026-08-28"
            ),
            "service_start": None,
            "budget": None,
        },
        "orchestrator": {
            "workstreams": [
                workstream("reverse", [quoted("Gestión de devoluciones", "B11", text="Gestionar devoluciones.")], ["B11"]),
                workstream(
                    "warehouse",
                    [quoted("un centro cercano a Zaragoza", "B10", text="Almacenar cerca de Zaragoza.")],
                    ["B10", "B15"],
                ),
            ],
            "inactive_departments": [
                inactive("lastmile", "Mantiene su transportista.", "ModaViva mantiene su propio transportista")
            ],
            "unassigned_needs": [
                quoted("Integración con nuestro ERP vía API", "B12", mention="Integración con su ERP", reason="Es de sistemas.")
            ],
        },
        "warehouse": worker_answer(
            WAREHOUSE_FIELDS,
            [quoted("aproximadamente 15.000 SKUs", "B10", text="Hay que almacenar unos 15.000 SKUs.")],
            stored_goods=finding("15.000 SKUs", "aproximadamente 15.000 SKUs", "B10", 15000, "SKUs"),
            location=finding("Cerca de Zaragoza", "un centro cercano a Zaragoza", "B10"),
        ),
        "reverse": worker_answer(
            REVERSE_FIELDS,
            [quoted("inspección, reacondicionamiento y restock", "B11", text="Inspección, reacondicionamiento y restock.")],
            return_tasks=finding(
                "Inspección, reacondicionamiento y restock", "inspección, reacondicionamiento y restock", "B11"
            ),
        ),
        "synthesizer": {
            "executive_summary": "ModaViva pide almacenar 15.000 SKUs y gestionar devoluciones. No necesita última milla.",
            "department_requests": requests(
                warehouse="Confirmar la capacidad para 15.000 SKUs cerca de Zaragoza.",
                reverse="Indicar el coste y el tiempo de procesar cada devolución.",
            ),
        },
    }


def luna_answers() -> dict:
    """Correo informal: almacén y envíos en Estados Unidos, unos 5.000 pedidos al mes."""
    orders = finding("5.000 pedidos", "5,000 orders a month", "B04", 5000, "pedidos al mes")
    return {
        "classifier": {
            "sender_role": "prospective_client",
            "requests_logistics_services": True,
            "document_kind": "informal_request",
            "decision": "rfp",
            "confidence": "high",
            "reasons": ["Busca un partner logístico y pide una propuesta."],
            "evidence": [quoted("Could you send over a proposal?", "B06")],
            "ambiguous_elements": [],
        },
        "metadata": {
            "client_name": quoted("Luna Cosmetics", "B01", text="Luna Cosmetics"),
            "client_country": quoted("Los Angeles, CA, USA", "B01", country="US", text="Estados Unidos"),
            "services_requested": [
                quoted("handle warehousing and shipping", "B05", service="warehousing"),
                quoted("handle warehousing and shipping", "B05", service="last_mile"),
            ],
            "services_excluded": [],
            "monthly_volume": quoted("5,000 orders a month", "B04", amount=5000, unit="pedidos al mes"),
            "proposal_deadline": None,
            "service_start": quoted("around August 24th", "B06", text="Hacia el 24 de agosto", iso_date=None),
            "budget": None,
        },
        "orchestrator": {
            "workstreams": [
                workstream("warehouse", [quoted("handle warehousing", "B05", text="Almacenar.")], ["B04", "B05", "B06"]),
                workstream("lastmile", [quoted("across the US", "B05", text="Enviar a todo EE. UU.")], ["B04", "B05"]),
            ],
            "inactive_departments": [inactive("reverse")],
            "unassigned_needs": [],
        },
        "warehouse": worker_answer(
            WAREHOUSE_FIELDS,
            [quoted("we just crossed 5,000 orders a month", "B04", text="Acaba de superar los 5.000 pedidos al mes.")],
            monthly_orders=orders,
            start_date=finding("Hacia el 24 de agosto", "around August 24th", "B06"),
        ),
        "lastmile": worker_answer(
            LASTMILE_FIELDS,
            [quoted("who can also handle carrier selection", "B05", text="Quiere que elijan los transportistas por ella.")],
            monthly_orders=orders,
            destinations=finding("Todo Estados Unidos", "across the US", "B05"),
        ),
        "synthesizer": {
            "executive_summary": "Luna Cosmetics pide almacén y envíos en EE. UU. para unos 5.000 pedidos al mes.",
            "department_requests": requests(
                warehouse="Confirmar la capacidad y el onboarding para el 24 de agosto.",
                lastmile="Indicar el coste por envío y los transportistas disponibles.",
            ),
        },
    }


def rapidship_answers() -> dict:
    """Un transportista que se ofrece como proveedor."""
    return {
        "classifier": {
            "sender_role": "supplier",
            "requests_logistics_services": False,
            "document_kind": "supplier_offer",
            "decision": "not_rfp",
            "confidence": "high",
            "reasons": ["RapidShip ofrece sus tarifas a TrackFlow; no pide servicios."],
            "evidence": [quoted("one of TrackFlow's preferred carrier partners", "B03")],
            "ambiguous_elements": [],
        }
    }


def make_pdf(lines: list[str], *, encrypted: bool = False) -> bytes:
    """PDF de una página con texto en Helvetica (solo Latin-1). `encrypted`: pide una contraseña para abrirse."""
    escaped = [line.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)") for line in lines]
    body = "BT /F1 11 Tf 50 780 Td 28 TL " + " ".join(f"({line}) Tj T*" for line in escaped) + " ET"
    stream = body.encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Filter /Standard /V 1 /R 2 /P -4 /O <%s> /U <%s> >>" % (b"11" * 32, b"22" * 32),
    ]
    content, offsets = b"%PDF-1.4\n", []
    for number, item in enumerate(objects, start=1):
        offsets.append(len(content))
        content += b"%d 0 obj\n%s\nendobj\n" % (number, item)
    xref = len(content)
    content += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    content += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    security = b" /Encrypt 6 0 R /ID [<00><00>]" if encrypted else b""
    return content + b"trailer\n<< /Size %d /Root 1 0 R%s >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, security, xref)


def open_ticket(pdf: Path | bytes, *, filename="solicitud.pdf") -> tuple[uuid.UUID, str]:
    """Guarda el PDF y crea el ticket, como hace `POST /api/rfps`."""
    ticket_id, task_id = uuid.uuid4(), str(uuid.uuid4())
    content = pdf if isinstance(pdf, bytes) else pdf.read_bytes()
    store.create_ticket(ticket_id, task_id, filename, files.save_pdf(ticket_id, content), "usuario-de-prueba")
    return ticket_id, task_id
