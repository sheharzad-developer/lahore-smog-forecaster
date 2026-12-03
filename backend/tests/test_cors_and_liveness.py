"""CORS origins come from ALLOWED_ORIGINS; /livez answers without the database."""

import logging

from fastapi.testclient import TestClient

import main
from main import DEFAULT_ALLOWED_ORIGINS, allowed_origins, app

client = TestClient(app)


# ---------- parsing ALLOWED_ORIGINS ----------

def test_unset_or_empty_uses_local_development_origins():
    assert allowed_origins(None) == DEFAULT_ALLOWED_ORIGINS
    assert allowed_origins("") == DEFAULT_ALLOWED_ORIGINS
    assert allowed_origins("   ") == DEFAULT_ALLOWED_ORIGINS


def test_exact_origins_are_trimmed_and_trailing_slash_removed():
    value = " https://smog.example.com/ , https://www.smog.example.com "
    assert allowed_origins(value) == ["https://smog.example.com", "https://www.smog.example.com"]


def test_wildcards_are_never_accepted(caplog):
    with caplog.at_level(logging.WARNING, logger="lahore_api"):
        origins = allowed_origins("*, https://smog.example.com, https://*.vercel.app")
    assert origins == ["https://smog.example.com"]
    assert "Ignoring wildcard CORS origin" in caplog.text


def test_only_wildcards_allows_no_origin_at_all():
    assert allowed_origins("*") == []


# ---------- the running app (local defaults in the test environment) ----------

def preflight(origin):
    return client.options("/livez", headers={
        "Origin": origin,
        "Access-Control-Request-Method": "GET",
    })


def test_allowed_origin_gets_cors_headers_without_credentials():
    response = preflight("http://localhost:5173")
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert "access-control-allow-credentials" not in response.headers


def test_unknown_origin_is_refused():
    response = preflight("https://evil.example.com")
    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_post_is_allowed_cross_origin_for_the_assistant():
    response = client.options("/api/assistant", headers={
        "Origin": "http://localhost:5173",
        "Access-Control-Request-Method": "POST",
    })
    assert response.status_code == 200


def test_other_methods_are_refused_cross_origin():
    response = client.options("/livez", headers={
        "Origin": "http://localhost:5173",
        "Access-Control-Request-Method": "DELETE",
    })
    assert response.status_code == 400


# ---------- liveness ----------

def test_livez_answers_without_touching_the_database(monkeypatch):
    def no_database():
        raise AssertionError("/livez must not connect to the database")

    monkeypatch.setattr(main, "get_db_connection", no_database)
    response = client.get("/livez")
    assert response.status_code == 200
    assert response.json() == {"status": "alive"}


def test_health_still_reports_database_outage(monkeypatch):
    def unreachable():
        raise RuntimeError("DATABASE_URL is not set")

    monkeypatch.setattr(main, "get_db_connection", unreachable)
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json() == {"status": "degraded", "database": "unavailable"}
