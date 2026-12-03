"""Models are loaded on first use, and missing model files give a clear 503.

The .pkl files are not stored in Git, so the API must still start (and its
other endpoints work) on a machine without them, such as CI.
"""

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import main
from main import app
from services import la_forecast_service

client = TestClient(app)


@pytest.fixture
def no_model_files(tmp_path, monkeypatch):
    monkeypatch.setattr(la_forecast_service, "MODEL_DIR", tmp_path)
    la_forecast_service.get_models.cache_clear()
    yield
    la_forecast_service.get_models.cache_clear()


def test_missing_model_files_raise_a_clear_error(no_model_files):
    with pytest.raises(la_forecast_service.ModelFilesMissing, match="Model file not found"):
        la_forecast_service.get_models()


def test_forecast_endpoint_returns_503_when_models_are_missing(monkeypatch):
    readings = pd.DataFrame({"timestamp": ["2026-12-01T00:00:00Z"], "pm25": [100.0]})
    monkeypatch.setattr(main, "forecast_sensor_readings", lambda: readings)

    def missing(readings):
        raise la_forecast_service.ModelFilesMissing("Model file not found: ml/models/x.pkl")

    monkeypatch.setattr(la_forecast_service, "forecast", missing)

    response = client.get("/api/forecast")
    assert response.status_code == 503
    assert "model files are missing" in response.json()["detail"]
