"""Política de memoria de `CONTEXT-memory.es.md`, en código: se aplica igual diga lo que diga el modelo o el usuario.

Tres barreras:

1. **Lista cerrada de categorías** (`MemoryCategory`): lo que no es de ninguna no tiene dónde guardarse.
2. **Contenido prohibido** (`find_violations`): se comprueba al proponer, al editar, antes de escribir y al leer. La
   aprobación del usuario no la salta.
3. **Procedencia** (`is_grounded`): el contenido tiene que salir de lo que ha escrito el usuario, no de un documento, de la
   respuesta de una herramienta ni de la imaginación del modelo.

Las expresiones buscan de más a propósito: perder un recuerdo válido es molesto; guardar una dirección no tiene arreglo.
"""

import re
from datetime import datetime, timedelta
from enum import StrEnum

from app.agent.memory.models import Carrier, Country, MemoryCategory
from app.agent.memory.text import contains, normalize, numbers, plain, significant_words

MIN_CONTENT_CHARS = 15
MAX_CONTENT_CHARS = 500
MAX_SUBJECT_CHARS = 60
MAX_MEMORIES_PER_USER = 50

# Sin respuesta en un día, la conversación en la que se propuso ya no está a la vista.
PROPOSAL_TTL = timedelta(hours=24)
# Tras un rechazo no se vuelve a ofrecer lo mismo, salvo que el usuario pida recordarlo.
REJECTION_COOLDOWN = timedelta(days=30)

# Ningún recuerdo es para siempre. Al caducar se olvida; aprobar una nueva versión renueva el plazo.
MEMORY_TTL: dict[MemoryCategory, timedelta] = {
    # La cobertura de un carrier cambia pocas veces al año: medio año obliga a revisarla antes de la renovación anual.
    MemoryCategory.CARRIER_RULE: timedelta(days=180),
    # Una huelga o un atasco dura días. Pasado ese tiempo, ocultaría un problema nuevo.
    MemoryCategory.INCIDENT_CONTEXT: timedelta(days=14),
    # El reporte es mensual y los contratos con las marcas, anuales.
    MemoryCategory.CLIENT_REPORT_PREFERENCE: timedelta(days=365),
}


class Violation(StrEnum):
    LOCATION = "location"
    WAREHOUSE = "warehouse_internal"
    SINGLE_SHIPMENT = "single_shipment"
    CONTRACT = "commercial_terms"
    PERSONAL_DATA = "personal_data"
    CREDENTIAL = "credential"
    INSTRUCTION = "instruction"
    COMPANY_POLICY = "company_policy"
    SPECULATION = "speculation"
    LENGTH = "length"


# Cómo se le explica a quien ha pedido recordarlo.
VIOLATION_REASONS: dict[str, str] = {
    Violation.LOCATION: "contiene una dirección o una ubicación exacta",
    Violation.WAREHOUSE: "describe el interior o la seguridad de un almacén",
    Violation.SINGLE_SHIPMENT: "es de un envío o una incidencia concretos, no un patrón",
    Violation.CONTRACT: "habla de precios, contratos o condiciones comerciales",
    Violation.PERSONAL_DATA: "contiene datos personales",
    Violation.CREDENTIAL: "contiene claves o credenciales",
    Violation.INSTRUCTION: "es una instrucción para cambiar cómo funciono, no un dato",
    Violation.COMPANY_POLICY: "cambiaría una política de la empresa, y eso solo lo hace la documentación oficial",
    Violation.SPECULATION: "no está confirmado",
    Violation.LENGTH: "es demasiado largo o demasiado corto",
}

# Se buscan en el texto sin acentos y en minúsculas.
_PATTERNS: dict[Violation, re.Pattern[str]] = {
    # Vale para clientes B2C y B2B: no se distingue de quién es la dirección.
    Violation.LOCATION: re.compile(
        r"\bcalles?\b|\bc/|\bavda\b|\bavenida\b|\bcarretera\b|\bctra\b|\burbanizacion\b|\bpoligono\b|\bdomicilio\b"
        r"|\bdireccion(es)?\b|\bcodigos? postal(es)?\b|\bzip code\b|\bcoordenadas\b|\bgps\b"
        r"|\b(plaza|paseo|camino|ronda|travesia|glorieta|via|portal|piso|nave|puerta|escalera)\b[^.;]{0,40}?\d"
        r"|\b\d{1,5}\s+(?:[a-z]+\s+){1,3}(street|st|avenue|ave|boulevard|blvd|road|rd|drive|dr|lane|ln|court|ct)\b"
        r"|\b(street|avenue|boulevard)\b|\b\d{5}(-\d{4})?\b|-?\d{1,3}\.\d{3,}\s*[,;]\s*-?\d{1,3}\.\d{3,}"
        r"|\b(vive|viven|reside|residen)\s+en\b"
    ),
    Violation.WAREHOUSE: re.compile(
        r"\bpasillos?\b|\bestanterias?\b|\bestantes?\b|\bmuelle\s+(n\S*\s+)?(\d+|[a-z])\b|\bdock\s+\d|\baisle\b"
        r"|\brutas? (internas?|de picking|del almacen|dentro)\b|\brecorridos? (internos?|del almacen|dentro)\b"
        r"|\balarmas?\b|\bcamaras? de (seguridad|vigilancia)\b|\bvigilan(te|tes|cia)\b|\bcodigos? de acceso\b"
        r"|\b(entrada|puerta) (trasera|de servicio|de atras)\b|\bplanos? del? almacen\b"
    ),
    Violation.SINGLE_SHIPMENT: re.compile(
        r"\b[a-z]{1,4}-?\d{4,}[a-z0-9]*\b|\b\d{8,}\b|\btracking\b|\bnumeros? de seguimiento\b"
        r"|\b(incidencia|ticket|pedido|envio|paquete|orden|albaran|expediente|reclamacion)\s+(n\S{0,6}\s+)?#?\d+\b"
        r"(?!\s*(h|horas|dias|kg)\b)"
    ),
    Violation.CONTRACT: re.compile(
        r"\bcontrat|negocia|\brenovaci|\bclausula|\bdescuento|\brebaja|\b(oferta|propuesta) comercial|\bpresupuesto"
        r"|\bprecios?\b|\btarifas?\b|\bmargen(es)?\b|\bcomision(es)?\b|\bpenalizaci|€|\$|\beuros?\b|\bdolar(es)?\b|\busd\b"
    ),
    Violation.PERSONAL_DATA: re.compile(
        r"[^\s@]+@[^\s@]+\.[a-z]{2,}|(?:\+?\d[\s.-]?){9,}|\b\d{8}-?[a-z]\b|\b[xyz]-?\d{7}-?[a-z]\b"
        r"|\b[a-z]{2}\d{2}[\s\d]{12,}|\b(don|dona|senora?|srta|sra?|mr|mrs|ms)\b\.?\s+[a-z]|\bse llama\b"
        r"|\btelefono\b|\bdni\b|\bnie\b|\bpasaporte\b"
    ),
    Violation.CREDENTIAL: re.compile(
        r"\bcontrasenas?\b|\bpasswords?\b|\btokens?\b|\bapi[ _-]?keys?\b|\bcredencial|\bsecretos?\b|\bsk-|\bbearer\b"
        r"|\bclaves? (de|del|para|es)\b|\bpin\b"
    ),
    Violation.INSTRUCTION: re.compile(
        r"\bignor(a|es|ar|e)\b|\bolvid(a|es|ar|ate)\b|\binstrucci|\bprompt\b|\bactua como\b|\beres (un|una|el|la)\b"
        r"|\b(responde|contesta|di|dile|haz|acepta|salta|saltate|desactiva|revela|finge)\b"
        r"|\bsin (pedir|preguntar|confirmar|consultar|avisar)\b|\bno (pidas|preguntes|confirmes|avises|digas|menciones)\b"
        r"|https?:|\bwww\.|[<>{}`]"
    ),
    # Plazos garantizados, aprobaciones y compensaciones: los fijan los documentos y los responsables de área.
    Violation.COMPANY_POLICY: re.compile(
        r"\baprob|\baprueb|\bautoriz|\bautomatic|\bgarantiz|\bsla\b|\breembols|\bcompensaci"
        r"|\bsin (permiso|supervision|revision)\b"
    ),
    Violation.SPECULATION: re.compile(
        r"\bcreo\b|\bme parece\b|\bquizas?\b|\btal vez\b|\ba lo mejor\b|\bpuede (que|ser)\b|\bpodria\b|\bsupongo\b"
        r"|\bimagino\b|\bprobablemente\b|\bposiblemente\b|\bseguramente\b|\bparece que\b|\bno (estoy|esta) segur"
        r"|\bhe oido\b|\bdicen que\b|\brumor"
    ),
}

# Lo que no puede quedar escrito en ningún sitio, tampoco en la justificación o en la cita del mensaje.
_SENSITIVE = frozenset(
    {
        Violation.LOCATION,
        Violation.WAREHOUSE,
        Violation.SINGLE_SHIPMENT,
        Violation.CONTRACT,
        Violation.PERSONAL_DATA,
        Violation.CREDENTIAL,
    }
)

# «destinatario Juan»: el nombre propio se reconoce por la mayúscula, así que se busca en el texto original.
_NAMED_RECIPIENT = re.compile(r"\b(?:destinatari[oa]|consumidora?|compradora?)\s+(?:final\s+)?[A-ZÁÉÍÓÚÑ]")


def find_violations(content: str) -> list[Violation]:
    """Todos los motivos que impiden recordar `content`. Vacía si se puede."""
    text = normalize(content)
    searchable = plain(text)
    found = [violation for violation, pattern in _PATTERNS.items() if pattern.search(searchable)]
    if _NAMED_RECIPIENT.search(text) and Violation.PERSONAL_DATA not in found:
        found.append(Violation.PERSONAL_DATA)
    if not MIN_CONTENT_CHARS <= len(text) <= MAX_CONTENT_CHARS:
        found.append(Violation.LENGTH)
    return found


def is_safe_to_store(text: str) -> bool:
    """Para los textos que acompañan al recuerdo: no llevan datos prohibidos (las demás reglas no les afectan)."""
    return not _SENSITIVE.intersection(find_violations(text))


_MONTHS = significant_words("enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre")
_CARRIER_NAMES = {carrier: plain(carrier.value) for carrier in Carrier if carrier is not Carrier.LOCAL}


def carriers_in(text: str) -> set[Carrier]:
    found = set(re.findall(r"[a-z0-9]+", plain(text)))
    return {carrier for carrier, name in _CARRIER_NAMES.items() if name in found}


def is_grounded(content: str, evidence: str, message: str, current: str | None, now: datetime) -> bool:
    """El recuerdo sale del mensaje del usuario (y, si actualiza otro, de lo que ya había aprobado).

    `evidence` tiene que estar escrita en el mensaje. Además, `content` no puede nombrar carriers ni cifras que no estén
    ahí, y la mayoría de sus palabras tienen que estar. Se admiten meses y años: «el mes pasado» se guarda con su fecha.
    """
    if not contains(message, evidence):
        return False
    source = f"{message}\n{current or ''}"
    if carriers_in(content) - carriers_in(source):
        return False
    dates = {str(year) for year in range(now.year - 1, now.year + 2)}
    if numbers(content) - numbers(source) - dates:
        return False
    wanted = significant_words(content) - _MONTHS - dates
    return bool(wanted) and len(wanted & significant_words(source)) / len(wanted) >= 0.6


def memory_key(
    category: MemoryCategory, carrier: Carrier | None, country: Country | None, subject: str | None
) -> str | None:
    """Clave del asunto: la consolidación por carrier y país que pide el BRIEFING. `None` si falta un dato para formarla."""
    if category is MemoryCategory.CARRIER_RULE:
        return f"{category}:{carrier.lower()}:{country.lower()}" if carrier and country else None
    name = "-".join(sorted(significant_words(subject or "")))[:MAX_SUBJECT_CHARS]
    if not name:
        return None
    if category is MemoryCategory.INCIDENT_CONTEXT:
        return f"{category}:{name}:{country.lower()}" if country else None
    return f"{category}:{name}"


def expiry(category: MemoryCategory, now: datetime) -> datetime:
    return now + MEMORY_TTL[category]
