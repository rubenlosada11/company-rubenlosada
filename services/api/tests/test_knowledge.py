"""`POST /knowledge/query` (Hito 7): contrato HTTP, validación, autenticación y errores del pipeline RAG.

El pipeline (`data/pipelines/rag.py`) se sustituye por un doble: sin Qdrant ni gateway LLM. Un test usa el módulo real
con `retrieve` y el cliente LLM simulados para comprobar que el router llama a la composición real de `query()`.
"""

from types import SimpleNamespace

import pytest
from app.routes import knowledge


class RagError(RuntimeError):
    pass


class RagConfigError(RagError):
    pass


class FakePipeline:
    RagError = RagError
    RagConfigError = RagConfigError

    def __init__(self, answer="SEUR tiene la mejor cobertura en zonas rurales de Aragón.", error=None):
        self.answer = answer
        self.error = error
        self.questions: list[str] = []

    def query(self, question):
        self.questions.append(question)
        if self.error:
            raise self.error
        return self.answer


@pytest.fixture
def pipeline(monkeypatch):
    fake = FakePipeline()
    monkeypatch.setattr(knowledge, "load_rag_pipeline", lambda: fake)
    return fake


def test_valid_question_returns_only_the_generated_answer(client, pipeline):
    res = client.post("/knowledge/query", json={"question": "  ¿Qué transportista cubre mejor Aragón rural?  "})
    assert res.status_code == 200
    assert res.json() == {"answer": "SEUR tiene la mejor cobertura en zonas rurales de Aragón."}
    assert pipeline.questions == ["¿Qué transportista cubre mejor Aragón rural?"]
    assert res.headers["content-type"] == "application/json; charset=utf-8"


def test_no_context_answer_is_passed_through(client, pipeline):
    pipeline.answer = "No tengo información suficiente en la base de conocimiento de TrackFlow para responder."
    res = client.post("/knowledge/query", json={"question": "¿Receta de paella?"})
    assert res.status_code == 200
    assert res.json() == {"answer": pipeline.answer}


def test_requires_authentication(anon_client, pipeline):
    res = anon_client.post("/knowledge/query", json={"question": "¿Ventana de devolución?"})
    assert res.status_code == 401
    assert pipeline.questions == []


@pytest.mark.parametrize(
    ("body", "error_type"),
    [
        ({"question": ""}, "string_too_short"),
        ({"question": "    "}, "string_too_short"),
        ({}, "missing"),
        ({"question": None}, "string_type"),
        ({"question": 42}, "string_type"),
        ({"question": ["¿lista?"]}, "string_type"),
        ({"question": "x" * 1001}, "string_too_long"),
        ({"question": "¿Ventana?", "k": 10}, "extra_forbidden"),
        ({"question": "¿Ventana?", "min_score": 0}, "extra_forbidden"),
    ],
)
def test_invalid_input_is_422_without_calling_the_pipeline(client, pipeline, body, error_type):
    res = client.post("/knowledge/query", json=body)
    assert res.status_code == 422
    assert error_type in {item["type"] for item in res.json()["detail"]}
    assert pipeline.questions == []
    # Formato de errores de la API (app/errors.py): sin el valor recibido.
    assert all("input" not in item for item in res.json()["detail"])


def test_malformed_json_is_422(client, pipeline):
    res = client.post("/knowledge/query", content=b'{"question":', headers={"Content-Type": "application/json"})
    assert res.status_code == 422
    assert pipeline.questions == []


def test_question_of_exactly_the_limit_is_accepted(client, pipeline):
    assert client.post("/knowledge/query", json={"question": "x" * 1000}).status_code == 200


def test_pipeline_errors_are_a_generic_503_without_internal_details(client, pipeline):
    pipeline.error = RagError("No se pudo consultar la base vectorial en http://qdrant:6333")
    res = client.post("/knowledge/query", json={"question": "¿Ventana?"})
    assert res.status_code == 503
    assert res.json() == {"detail": knowledge.KNOWLEDGE_UNAVAILABLE}
    assert "qdrant" not in res.text


def test_missing_configuration_is_a_503_that_says_so(client, pipeline):
    pipeline.error = RagConfigError("Faltan variables de entorno del RAG: GEEKS_LLM_API_KEY")
    res = client.post("/knowledge/query", json={"question": "¿Ventana?"})
    assert res.status_code == 503
    assert res.json() == {"detail": knowledge.KNOWLEDGE_NOT_CONFIGURED}
    assert "GEEKS_LLM_API_KEY" not in res.text


def test_pipeline_not_deployed_is_503(client, monkeypatch):
    monkeypatch.setattr(knowledge, "load_rag_pipeline", lambda: None)
    res = client.post("/knowledge/query", json={"question": "¿Ventana?"})
    assert res.status_code == 503
    assert res.json() == {"detail": knowledge.KNOWLEDGE_UNAVAILABLE}


@pytest.mark.parametrize("answer", ["", "   ", None, ["chunk"]])
def test_an_empty_or_non_text_answer_is_never_returned(client, pipeline, answer):
    pipeline.answer = answer
    res = client.post("/knowledge/query", json={"question": "¿Ventana?"})
    assert res.status_code == 503


def test_unexpected_errors_are_the_generic_500(client, pipeline):
    pipeline.error = KeyError("bug")
    res = client.post("/knowledge/query", json={"question": "¿Ventana?"})
    assert res.status_code == 500
    assert res.json() == {"detail": "Error interno del servidor."}


def test_router_uses_the_real_query_composition(client, monkeypatch):
    """Módulo real `data.pipelines.rag`: `retrieve` y el LLM simulados. La respuesta es la del modelo, no los chunks."""
    rag = knowledge.load_rag_pipeline()
    assert rag is not None and rag.__name__ == "data.pipelines.rag"
    chunk = {
        "text": "Política de Devoluciones\n\nVentana de devolución estándar: 30 días desde la entrega.",
        "source_document": "returns-policy",
        "section": "Política de Devoluciones",
        "chunk_index": 1,
        "score": 0.74,
    }
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        message = SimpleNamespace(content="Son 30 días desde la entrega.\n\nFuente: Política de Devoluciones")
        return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")])

    settings = SimpleNamespace(generation_model="gen-model", embedding_model="emb-model")
    monkeypatch.setattr(rag, "retrieve", lambda question: [chunk])
    monkeypatch.setattr(rag, "load_settings", lambda: settings)
    monkeypatch.setattr(
        rag,
        "get_llm_client",
        lambda s: SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))),
    )

    res = client.post("/knowledge/query", json={"question": "¿Cuál es la ventana de devolución estándar?"})

    assert res.status_code == 200
    assert res.json() == {"answer": "Son 30 días desde la entrega.\n\nFuente: Política de Devoluciones"}
    assert calls[0]["model"] == "gen-model"
    assert chunk["text"] not in res.text and "0.74" not in res.text and "score" not in res.text
