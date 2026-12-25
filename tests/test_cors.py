from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.main import configure_cors


def _cors_test_app(configured_origins: str | None = None) -> FastAPI:
    application = FastAPI()
    configure_cors(application, configured_origins)
    return application


def _preflight(client: TestClient, origin: str, path: str = "/api/auth/login"):
    return client.options(
        path,
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )


def test_cors_allows_both_local_frontend_origins_for_auth_and_sse():
    client = TestClient(_cors_test_app())
    for origin in ("http://localhost:5173", "http://127.0.0.1:5173"):
        for path in ("/api/auth/login", "/api/agent/chat/stream"):
            response = _preflight(client, origin, path)

            assert response.status_code == 200
            assert response.headers["access-control-allow-origin"] == origin
            assert "POST" in response.headers["access-control-allow-methods"]
            allowed_headers = response.headers["access-control-allow-headers"].casefold()
            assert "authorization" in allowed_headers
            assert "content-type" in allowed_headers
            assert response.headers.get("access-control-allow-credentials") is None


def test_cors_keeps_env_configured_deployed_origin_and_local_origins(monkeypatch):
    deployed_origin = "https://twiggy-genie-frontend.example"
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", f" {deployed_origin}/, http://other.example ")
    client = TestClient(_cors_test_app())

    deployed_response = _preflight(client, deployed_origin, "/api/cart")
    local_response = _preflight(client, "http://localhost:5173", "/api/auth/login")

    assert deployed_response.status_code == 200
    assert deployed_response.headers["access-control-allow-origin"] == deployed_origin
    assert local_response.status_code == 200


def test_cors_rejects_unconfigured_origin_without_wildcard():
    client = TestClient(_cors_test_app())

    response = _preflight(client, "https://untrusted.example")

    assert response.status_code == 400
    assert response.headers.get("access-control-allow-origin") is None
