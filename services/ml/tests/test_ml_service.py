"""Tests for isolated ML service health, internal auth, and No-Fake-AI contract."""

from fastapi.testclient import TestClient

from app.config import get_ml_settings
from app.main import create_ml_app


def test_ml_liveness() -> None:
    client = TestClient(create_ml_app())
    resp = client.get("/health/live")
    assert resp.status_code == 200
    assert resp.json()["service"] == "kishaan-ml"


def test_ml_internal_auth_enforced() -> None:
    client = TestClient(create_ml_app())
    resp = client.get("/internal/v1/models")
    assert resp.status_code == 401


def test_ml_no_fake_ai_contract() -> None:
    settings = get_ml_settings()
    client = TestClient(create_ml_app())
    resp = client.post(
        "/internal/v1/infer/cropsense",
        headers={"x-internal-service-token": settings.ml_internal_token},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "model_not_trained"
    assert body["confidence_score"] is None
    assert "trained_model_artifact" in body["missing_inputs"]
