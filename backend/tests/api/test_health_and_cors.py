"""Health check and CORS configuration."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.api.main import app


def test_health_returns_ok() -> None:
    response = TestClient(app).get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_allowed_origin_gets_cors_headers() -> None:
    response = TestClient(app).get("/health", headers={"Origin": "http://localhost:5173"})
    assert response.headers.get("access-control-allow-origin") == "http://localhost:5173"


def test_unlisted_origin_gets_no_cors_headers() -> None:
    response = TestClient(app).get("/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in response.headers
