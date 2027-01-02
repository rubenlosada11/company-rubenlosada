import sys
from pathlib import Path

import pytest

from app.rfp import files

# Los dobles de RFP (`rfp_double.py`) son los mismos que usan los tests del grafo.
sys.path.append(str(Path(__file__).resolve().parents[4] / "tests" / "pipelines"))


@pytest.fixture(autouse=True)
def storage(tmp_path, monkeypatch):
    """Los PDF van a una carpeta temporal, nunca a `data/`."""
    monkeypatch.setattr(files, "STORAGE_ROOT", tmp_path)
    return tmp_path


@pytest.fixture
def scripted(monkeypatch):
    """`scripted(answers)`: el análisis responde con ese guion en lugar de llamar al gateway."""
    from rfp_double import ScriptedModel

    from app.rfp import runner

    pipeline = runner.load_pipeline()

    def install(answers):
        model = ScriptedModel(answers)
        monkeypatch.setattr(pipeline, "GatewayModel", lambda: model)
        return model

    return install
