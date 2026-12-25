import asyncio
import json
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.database import Base, get_db
from backend.app.main import app
from backend.app.models import User
from mcp_server import auth as mcp_auth
from mcp_server.auth import MCPBearerAuthentication, get_authenticated_user_id


@pytest.fixture
def eval_client(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "eval-token-test-secret-key-at-least-32-bytes")
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)

    def override_get_db():
        db = sessions()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(mcp_auth, "SessionLocal", sessions)
    try:
        yield TestClient(app), sessions
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_eval_token_creates_fresh_user_and_returns_token_and_access_token(eval_client):
    client, sessions = eval_client
    payload = {
        "diet": "veg",
        "allergens": ["peanut"],
        "city": "Bengaluru",
        "budget": 500,
    }

    first = client.post("/api/eval/token", json=payload)
    assert first.status_code == 201
    body = first.json()
    assert isinstance(body["token"], str) and body["token"]
    assert body["token"] == body["access_token"]
    assert body["token_type"] == "bearer"
    assert body["expires_in"] > 0
    assert body["user"]["diet"] == "veg"
    assert body["user"]["allergens"] == ["peanut"]
    assert body["user"]["city"] == "Bengaluru"
    assert Decimal(str(body["user"]["budget"])) == Decimal("500")
    assert body["user"]["is_active"] is True

    # A second call must create a fresh, distinct user.
    second = client.post("/api/eval/token", json=payload)
    assert second.status_code == 201
    second_body = second.json()
    assert second_body["user"]["id"] != body["user"]["id"]
    assert second_body["user"]["email"] != body["user"]["email"]

    # Persisted user matches the requested profile.
    with sessions() as db:
        stored = db.get(User, body["user"]["id"])
        assert stored is not None
        assert stored.diet == "veg"
        assert stored.allergens == ["peanut"]
        assert stored.city == "Bengaluru"
        assert stored.budget == Decimal("500")

    # Returned `token` works as a Bearer token on REST routes.
    auth_headers = {"Authorization": f"Bearer {body['token']}"}
    me = client.get("/api/auth/me", headers=auth_headers)
    assert me.status_code == 200
    assert me.json()["id"] == body["user"]["id"]

    cart = client.get("/api/cart", headers=auth_headers)
    assert cart.status_code == 200
    assert Decimal(str(cart.json()["budget"])) == Decimal("500")

    # Returned `token` also authenticates the MCP bearer middleware as that exact user.
    async def probe_app(scope, receive, send):
        from starlette.responses import JSONResponse

        await JSONResponse({"user_id": get_authenticated_user_id()})(scope, receive, send)

    middleware = MCPBearerAuthentication(probe_app)
    scope = {
        "type": "http",
        "path": "/mcp",
        "headers": [(b"authorization", f"Bearer {body['token']}".encode())],
    }
    sent = []

    async def capture_send(message):
        sent.append(message)

    asyncio.run(middleware(scope, lambda: None, capture_send))
    resolved = json.loads(
        next(msg["body"] for msg in sent if msg["type"] == "http.response.body")
    )
    assert resolved["user_id"] == body["user"]["id"]


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"diet": "keto", "allergens": [], "city": "Bengaluru", "budget": 500},
        {"diet": "veg", "allergens": [], "city": "   ", "budget": 500},
        {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 0},
    ],
)
def test_eval_token_rejects_invalid_profile(eval_client, bad_payload):
    client, _ = eval_client
    response = client.post("/api/eval/token", json=bad_payload)
    assert response.status_code == 422
