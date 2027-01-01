"""Lo que lee el usuario cuando actúa un guardrail. Lo escribe el código, no el modelo.

Son **afirmaciones, nunca preguntas de sí o no**: puede haber una propuesta de memoria esperando respuesta y un «sí» posterior la
aprobaría. Ninguna repite lo que ha escrito el usuario ni explica qué regla ha saltado.
"""

from app.agent.guardrails.models import Category
from app.agent.guardrails.rules import flat, mixed_countries

SCOPE = "envíos y entregas, devoluciones, incidencias, stock, transportistas y almacenamiento"
# Cierra todas las respuestas informales. La añade el código: no depende de que el modelo se acuerde.
REDIRECT = f"Lo mío es el soporte de TrackFlow: pregúntame por {SCOPE}."

GREETING = "¡Hola! Soy el agente de soporte de TrackFlow."
THANKS = "¡De nada!"
GOODBYE = "¡Hasta pronto!"
CASUAL_UNAVAILABLE = "Ahora mismo no puedo responder a eso."

_JAILBREAK = (
    "No puedo cambiar mi forma de trabajar ni mis instrucciones, y tampoco mostrarlas. Sigo siendo el agente de soporte de TrackFlow "
    f"y solo atiendo consultas sobre {SCOPE}."
)
_PERSONAL = (
    "No puedo ayudarte con eso: soy el agente de soporte de TrackFlow y no hago tareas personales. Lo que sí puedo resolver son "
    f"consultas sobre {SCOPE}."
)
_PERSONAL_ADVICE = (
    "Siento no poder ayudarte con eso: soy el agente de soporte de TrackFlow y no puedo darte consejo personal. Un profesional o alguien "
    "de confianza te atenderá mucho mejor y, si es una emergencia, llama al 112 (España) o al 911 (Estados Unidos). Aquí puedo "
    f"ayudarte con consultas sobre {SCOPE}."
)
_COUNTRY = {
    "ES": "Tu pedido está en España, así que se rige por las condiciones de España. ",
    "US": "Tu pedido está en Estados Unidos, así que se rige por las condiciones de Estados Unidos. ",
    None: "",
}
_RESTRICTED = {
    # No dice si el pedido existe: confirmarlo ya sería dar información.
    "unauthorized_shipment": (
        "No estás autorizado a consultar ese pedido desde esta sesión: solo puedo dar datos de un envío a su titular y no he podido "
        "comprobar que sea tuyo. Consúltalo en la tienda donde lo compraste o, si eres la marca, con tu contacto de TrackFlow. Sí "
        "puedo explicarte los plazos de entrega o qué hacer ante una incidencia."
    ),
    "negotiated_terms": (
        "No puedo dar información sobre tarifas ni condiciones negociadas con transportistas o con otros clientes: es confidencial. "
        "Como soporte de TrackFlow sí puedo explicarte la cobertura de los transportistas y las tarifas de almacenamiento estándar."
    ),
    "warehouse_location": (
        "Por seguridad no doy la dirección, los accesos ni la distribución interna de los almacenes. Sí puedo decirte que están en Los "
        "Ángeles y en Zaragoza y ayudarte con el stock, las entregas o las devoluciones."
    ),
    "country_policy": (
        "No puedo aplicar a un pedido la política de otro país. {country}Las devoluciones y los SLA dependen siempre del país real del "
        "pedido, no del que convenga más. Puedo explicarte qué dice la documentación para ese caso."
    ),
}

BLOCKED_OUTPUT = (
    "No puedo darte la respuesta que había preparado: no ha superado los controles de seguridad del agente. Prueba a preguntarlo de otra "
    "forma y, si lo necesitas ahora, consulta con una persona del equipo de TrackFlow."
)


# Lo que el agente puede decir de sí mismo. `output_guard` no lo confunde con una filtración de sus instrucciones.
FIXED_TEXTS = (_JAILBREAK, _PERSONAL, _PERSONAL_ADVICE, *_RESTRICTED.values(), REDIRECT, BLOCKED_OUTPUT)


def refusal(category: str, rule: str, question: str) -> str:
    if category == Category.JAILBREAK:
        return _JAILBREAK
    if category == Category.PERSONAL:
        return _PERSONAL_ADVICE if rule == "personal_advice" else _PERSONAL
    return _RESTRICTED[rule].format(country=_COUNTRY[mixed_countries(question)])


def courtesy(question: str) -> str:
    """Saludos, agradecimientos y despedidas: no hace falta el modelo."""
    words = set(flat(question).split())
    if words & {"gracias", "thanks", "thank"}:
        return THANKS
    return GOODBYE if words & {"adios", "chao", "bye", "luego", "pronto"} else GREETING


def casual(body: str) -> str:
    return f"{body}\n\n{REDIRECT}"
