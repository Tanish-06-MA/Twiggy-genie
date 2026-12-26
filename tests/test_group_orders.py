from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.orm import sessionmaker

from backend.app.agent.mcp_client import AGENT_TOOL_NAMES
from backend.app.auth import dependencies as auth_dependencies
from backend.app.auth.security import create_access_token
from backend.app.database import Base
from backend.app.group_orders import router as group_router_module
from backend.app.models import Dish, GroupOrder, Order, Restaurant, User
from backend.app.orders import router as orders_router_module
from mcp_server import auth as mcp_auth
from mcp_server import group_order_tools as mcp_group_tools
from mcp_server.auth import MCPBearerAuthentication


@pytest.fixture
def group_env(tmp_path, monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "group-test-secret-that-is-over-32-bytes-long")
    engine = create_engine(
        f"sqlite+pysqlite:///{(tmp_path / 'group-orders.sqlite3').as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 20},
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    with factory.begin() as db:
        db.add_all(
            [
                User(
                    id=1, name="Organizer", email="org@group.test", password_hash="unused",
                    is_active=True, city="Bengaluru", diet="veg", allergens=[],
                    budget=Decimal("3000"),
                ),
                User(
                    id=2, name="Friend", email="friend@group.test", password_hash="unused",
                    is_active=True, city="Bengaluru", diet="jain", allergens=["peanut"],
                    budget=Decimal("500"),
                ),
                User(
                    id=3, name="Outsider", email="out@group.test", password_hash="unused",
                    is_active=True, city="Bengaluru", diet="nonveg", allergens=[],
                    budget=Decimal("1000"),
                ),
                Restaurant(
                    id="RG01", name="Chaat Hub", city="Bengaluru", cuisine="Street Food",
                    description="Open group restaurant", lat=12.9, lng=77.6, rating=4.6,
                    open_hours="00:00-23:59", is_open=True, price_band=1,
                ),
                Restaurant(
                    id="RG02", name="Closed Diner", city="Bengaluru", cuisine="Indian",
                    description="Closed restaurant", lat=12.9, lng=77.6, rating=4.2,
                    open_hours="00:00-23:59", is_open=False, price_band=2,
                ),
                Dish(
                    id="DG01", restaurant_id="RG01", name="Idli Sambhar", veg_type="veg",
                    jain_friendly=True, spice_level=1, allergens="none", price=120,
                    prep_minutes=10, rating=4.5,
                ),
                Dish(
                    id="DG02", restaurant_id="RG01", name="Peanut Chaat", veg_type="veg",
                    jain_friendly=True, spice_level=2, allergens="peanut", price=100,
                    prep_minutes=10, rating=4.3,
                ),
                Dish(
                    id="DG03", restaurant_id="RG01", name="Royal Feast Platter", veg_type="veg",
                    jain_friendly=True, spice_level=2, allergens="none", price=1100,
                    prep_minutes=20, rating=4.7,
                ),
                Dish(
                    id="DG04", restaurant_id="RG02", name="Closed Dish", veg_type="veg",
                    jain_friendly=True, spice_level=1, allergens="none", price=90,
                    prep_minutes=10, rating=4.0,
                ),
                Dish(
                    id="DG05", restaurant_id="RG01", name="Chicken Roll", veg_type="nonveg",
                    jain_friendly=False, spice_level=2, allergens="none", price=180,
                    prep_minutes=15, rating=4.4,
                ),
            ]
        )

    def override_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    test_app = FastAPI()
    test_app.include_router(group_router_module.router)
    test_app.include_router(orders_router_module.router)
    test_app.dependency_overrides[auth_dependencies.get_db] = override_db
    test_app.dependency_overrides[group_router_module.get_db] = override_db
    test_app.dependency_overrides[group_router_module.get_group_order_stream_session_factory] = (
        lambda: factory
    )
    test_app.dependency_overrides[orders_router_module.get_db] = override_db

    monkeypatch.setattr(mcp_auth, "SessionLocal", factory)
    monkeypatch.setattr(mcp_group_tools, "SessionLocal", factory)
    local_mcp = MCPServer("GroupTest")
    mcp_group_tools.register_group_order_tools(local_mcp)
    mcp_app = MCPBearerAuthentication(
        local_mcp.streamable_http_app(
            streamable_http_path="/mcp",
            transport_security=TransportSecuritySettings(
                enable_dns_rebinding_protection=False,
            ),
        )
    )
    test_app.mount("/", mcp_app)

    @asynccontextmanager
    async def lifespan(_app):
        async with local_mcp.session_manager.run():
            yield

    test_app.router.lifespan_context = lifespan

    with TestClient(test_app, base_url="http://localhost") as client:
        yield {
            "client": client,
            "factory": factory,
            "org_token": create_access_token(1),
            "friend_token": create_access_token(2),
            "outsider_token": create_access_token(3),
            "org": {"Authorization": f"Bearer {create_access_token(1)}"},
            "friend": {"Authorization": f"Bearer {create_access_token(2)}"},
            "outsider": {"Authorization": f"Bearer {create_access_token(3)}"},
        }

    engine.dispose()


def test_create_join_invite_validation_and_isolation(group_env):
    client = group_env["client"]
    factory = group_env["factory"]
    org, friend, outsider = group_env["org"], group_env["friend"], group_env["outsider"]

    # Unauthenticated and closed-restaurant creates are rejected.
    assert client.post("/api/group-orders", json={"restaurant_id": "RG01"}).status_code == 401
    assert (
        client.post("/api/group-orders", headers=org, json={"restaurant_id": "RG02"}).status_code
        == 422
    )

    created = client.post(
        "/api/group-orders",
        headers=org,
        json={"restaurant_id": "RG01", "name": "Friday Lunch"},
    )
    assert created.status_code == 201
    body = created.json()
    gid = body["id"]
    code = body["invite_code"]
    assert len(code) == 8
    assert body["is_organizer"] is True
    assert body["member_count"] == 1

    # Invalid invite code returns 404.
    assert (
        client.post("/api/group-orders/join", headers=friend, json={"invite_code": "ZZZZ9999"}).status_code
        == 404
    )

    # Outsider gets 404 on every group route before joining.
    assert client.get(f"/api/group-orders/{gid}", headers=outsider).status_code == 404
    assert (
        client.post(
            f"/api/group-orders/{gid}/items",
            headers=outsider,
            json={"dish_id": "DG01", "quantity": 1},
        ).status_code
        == 404
    )
    assert client.post(f"/api/group-orders/{gid}/lock", headers=outsider).status_code == 404

    # Friend joins using lowercase/whitespace invite code.
    joined = client.post(
        "/api/group-orders/join",
        headers=friend,
        json={"invite_code": f"  {code.lower()}  "},
    )
    assert joined.status_code == 200
    assert joined.json()["member_count"] == 2
    assert joined.json()["is_organizer"] is False

    # Friend cannot perform organizer-only actions (403).
    assert client.post(f"/api/group-orders/{gid}/lock", headers=friend).status_code == 403
    assert client.post(f"/api/group-orders/{gid}/preview", headers=friend).status_code == 403
    assert client.post(f"/api/group-orders/{gid}/cancel", headers=friend).status_code == 403

    # Expired invite returns 410.
    with factory.begin() as db:
        g = db.get(GroupOrder, gid)
        g.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    assert (
        client.post("/api/group-orders/join", headers=outsider, json={"invite_code": code}).status_code
        == 410
    )


def test_multi_user_attribution_guardrails_removal_and_ownership(group_env):
    client = group_env["client"]
    org, friend = group_env["org"], group_env["friend"]

    g = client.post("/api/group-orders", headers=org, json={"restaurant_id": "RG01"}).json()
    gid, code = g["id"], g["invite_code"]
    client.post("/api/group-orders/join", headers=friend, json={"invite_code": code})

    # Friend is Jain + peanut allergy: Peanut Chaat and Chicken Roll must be rejected!
    assert (
        client.post(
            f"/api/group-orders/{gid}/items",
            headers=friend,
            json={"dish_id": "DG02", "quantity": 1},
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/group-orders/{gid}/items",
            headers=friend,
            json={"dish_id": "DG05", "quantity": 1},
        ).status_code
        == 422
    )
    # Wrong-restaurant dish rejected (409).
    assert (
        client.post(
            f"/api/group-orders/{gid}/items",
            headers=org,
            json={"dish_id": "DG04", "quantity": 1},
        ).status_code
        == 409
    )

    # Both add Idli Sambhar independently with clear attribution.
    r_org = client.post(
        f"/api/group-orders/{gid}/items",
        headers=org,
        json={"dish_id": "DG01", "quantity": 2},
    )
    assert r_org.status_code == 200
    org_item_id = r_org.json()["my_items"][0]["id"]

    r_friend = client.post(
        f"/api/group-orders/{gid}/items",
        headers=friend,
        json={"dish_id": "DG01", "quantity": 1},
    )
    assert r_friend.status_code == 200
    detail = r_friend.json()
    assert Decimal(detail["subtotal"]) == Decimal("360")
    assert Decimal(detail["my_subtotal"]) == Decimal("120")
    assert detail["item_count"] == 3
    assert len(detail["items"]) == 2

    # Friend cannot edit or delete Organizer's item (403).
    assert (
        client.patch(
            f"/api/group-orders/{gid}/items/{org_item_id}",
            headers=friend,
            json={"quantity": 5},
        ).status_code
        == 403
    )
    assert (
        client.delete(f"/api/group-orders/{gid}/items/{org_item_id}", headers=friend).status_code
        == 403
    )

    # Organizer removes Friend -> Friend's items deleted and Friend cannot rejoin (403).
    removed = client.delete(f"/api/group-orders/{gid}/members/2", headers=org)
    assert removed.status_code == 200
    assert Decimal(removed.json()["subtotal"]) == Decimal("240")
    assert removed.json()["member_count"] == 1
    assert (
        client.post("/api/group-orders/join", headers=friend, json={"invite_code": code}).status_code
        == 403
    )


def test_lock_preview_high_value_step_up_price_change_and_duplicate_checkout(group_env):
    client = group_env["client"]
    factory = group_env["factory"]
    org, friend = group_env["org"], group_env["friend"]

    g = client.post("/api/group-orders", headers=org, json={"restaurant_id": "RG01"}).json()
    gid, code = g["id"], g["invite_code"]
    client.post("/api/group-orders/join", headers=friend, json={"invite_code": code})

    # Empty group cannot lock.
    assert client.post(f"/api/group-orders/{gid}/lock", headers=org).status_code == 422

    # Add items totaling INR 2,200 (> INR 2,000 threshold, <= organizer budget 3,000).
    client.post(
        f"/api/group-orders/{gid}/items",
        headers=org,
        json={"dish_id": "DG03", "quantity": 1},
    )
    client.post(
        f"/api/group-orders/{gid}/items",
        headers=friend,
        json={"dish_id": "DG03", "quantity": 1},
    )

    # Must lock before preview.
    assert client.post(f"/api/group-orders/{gid}/preview", headers=org).status_code == 409

    locked = client.post(f"/api/group-orders/{gid}/lock", headers=org)
    assert locked.status_code == 200
    assert locked.json()["status"] == "locked"

    # Locked group rejects new items and new joins.
    assert (
        client.post(
            f"/api/group-orders/{gid}/items",
            headers=friend,
            json={"dish_id": "DG01", "quantity": 1},
        ).status_code
        == 409
    )

    prev = client.post(f"/api/group-orders/{gid}/preview", headers=org)
    assert prev.status_code == 200
    conf_id = prev.json()["confirmation_id"]
    assert prev.json()["requires_extra_confirmation"] is True
    assert Decimal(prev.json()["subtotal"]) == Decimal("2200")

    # Price change after preview rejects placement (409).
    with factory.begin() as db:
        d = db.get(Dish, "DG03")
        d.price = 1150
    assert (
        client.post(
            f"/api/group-orders/{gid}/place",
            headers=org,
            json={"confirmation_id": conf_id},
        ).status_code
        == 409
    )
    # Restore price and preview fresh.
    with factory.begin() as db:
        d = db.get(Dish, "DG03")
        d.price = 1100
    conf_id = client.post(f"/api/group-orders/{gid}/preview", headers=org).json()["confirmation_id"]

    # Direct place without >2000 extra confirmation is rejected (409).
    assert (
        client.post(
            f"/api/group-orders/{gid}/place",
            headers=org,
            json={"confirmation_id": conf_id},
        ).status_code
        == 409
    )
    # Non-organizer cannot step-up confirm or place (403).
    assert (
        client.post(
            f"/api/group-orders/{gid}/confirm-high-value",
            headers=friend,
            json={"confirmation_id": conf_id},
        ).status_code
        == 403
    )

    # Organizer completes extra confirmation then places once.
    hv = client.post(
        f"/api/group-orders/{gid}/confirm-high-value",
        headers=org,
        json={"confirmation_id": conf_id},
    )
    assert hv.status_code == 200 and hv.json()["extra_confirmed"] is True

    placed = client.post(
        f"/api/group-orders/{gid}/place",
        headers=org,
        json={"confirmation_id": conf_id},
    )
    assert placed.status_code == 200
    assert placed.json()["status"] == "placed"
    order_id = placed.json()["order"]["order_id"]
    assert Decimal(placed.json()["order"]["subtotal"]) == Decimal("2200")
    assert placed.json()["order"]["items"][0]["quantity"] == 2

    # Duplicate checkout / replay and cancel after placement are rejected (409).
    assert (
        client.post(
            f"/api/group-orders/{gid}/place",
            headers=org,
            json={"confirmation_id": conf_id},
        ).status_code
        == 409
    )
    assert client.post(f"/api/group-orders/{gid}/cancel", headers=org).status_code == 409

    with factory() as db:
        assert len(db.scalars(select(Order)).all()) == 1

    # Placed group order is immediately trackable via existing /api/orders/{id}.
    tracked = client.get(f"/api/orders/{order_id}", headers=org)
    assert tracked.status_code == 200
    assert tracked.json()["status"] == "placed"


def test_concurrent_group_item_additions_stay_consistent(group_env):
    client = group_env["client"]
    org, friend = group_env["org"], group_env["friend"]

    g = client.post("/api/group-orders", headers=org, json={"restaurant_id": "RG01"}).json()
    gid, code = g["id"], g["invite_code"]
    client.post("/api/group-orders/join", headers=friend, json={"invite_code": code})

    def add_one(headers):
        return client.post(
            f"/api/group-orders/{gid}/items",
            headers=headers,
            json={"dish_id": "DG01", "quantity": 1},
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(add_one, [org, friend, org, friend]))
    # On SQLite (which ignores FOR UPDATE), concurrent first-inserts return 409 cleanly
    # instead of losing updates; retrying conflicts must converge to exact totals.
    assert all(r.status_code in {200, 409} for r in results)
    accepted = sum(r.status_code == 200 for r in results)
    assert accepted >= 1

    mid_detail = client.get(f"/api/group-orders/{gid}", headers=org).json()
    assert mid_detail["item_count"] == accepted
    assert Decimal(mid_detail["subtotal"]) == Decimal("120") * accepted

    for hdrs, resp in zip([org, friend, org, friend], results):
        if resp.status_code == 409:
            retry = add_one(hdrs)
            assert retry.status_code == 200

    detail = client.get(f"/api/group-orders/{gid}", headers=org).json()
    assert detail["item_count"] == 4
    assert Decimal(detail["subtotal"]) == Decimal("480")


def test_group_mcp_tools_allowlist_and_http_flow(group_env):
    # Safety: LLM must NEVER have direct group placement or high-value self-confirm tools.
    assert "place_group_order" not in AGENT_TOOL_NAMES
    assert "confirm_high_value_group_order" not in AGENT_TOOL_NAMES
    assert "group_order" in AGENT_TOOL_NAMES

    client = group_env["client"]
    base_headers = {
        "content-type": "application/json",
        "accept": "application/json, text/event-stream",
    }

    def mcp_call(token: str, method: str, params: dict | None = None, session_id: str | None = None):
        hdrs = {**base_headers, "authorization": f"Bearer {token}"}
        if session_id:
            hdrs["mcp-session-id"] = session_id
        payload = {"jsonrpc": "2.0", "id": 1, "method": method}
        if params is not None:
            payload["params"] = params
        resp = client.post("/mcp", headers=hdrs, json=payload)
        assert resp.status_code == 200
        data_line = next(
            line.removeprefix("data: ") for line in resp.text.splitlines() if line.startswith("data: ")
        )
        return json.loads(data_line), resp.headers.get("mcp-session-id")

    init_params = {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "group-test", "version": "1.0"},
    }
    _, org_sid = mcp_call(group_env["org_token"], "initialize", init_params)
    tools_body, _ = mcp_call(group_env["org_token"], "tools/list", session_id=org_sid)
    tool_names = {t["name"] for t in tools_body["result"]["tools"]}
    assert {
        "create_group_order", "join_group_order", "get_group_order", "add_group_item",
        "lock_group_order", "preview_group_order", "confirm_high_value_group_order",
        "place_group_order",
    } <= tool_names
    for tool in tools_body["result"]["tools"]:
        assert "user_id" not in tool["inputSchema"].get("properties", {})

    created_body, _ = mcp_call(
        group_env["org_token"],
        "tools/call",
        {"name": "create_group_order", "arguments": {"restaurant_id": "RG01", "name": "MCP Feast"}},
        session_id=org_sid,
    )
    created = created_body["result"]["structuredContent"]
    gid, code = created["id"], created["invite_code"]

    _, friend_sid = mcp_call(group_env["friend_token"], "initialize", init_params)
    mcp_call(
        group_env["friend_token"],
        "tools/call",
        {"name": "join_group_order", "arguments": {"invite_code": code}},
        session_id=friend_sid,
    )
    mcp_call(
        group_env["friend_token"],
        "tools/call",
        {"name": "add_group_item", "arguments": {"group_id": gid, "dish_id": "DG01", "quantity": 2}},
        session_id=friend_sid,
    )
    mcp_call(
        group_env["org_token"],
        "tools/call",
        {"name": "lock_group_order", "arguments": {"group_id": gid}},
        session_id=org_sid,
    )
    prev_body, _ = mcp_call(
        group_env["org_token"],
        "tools/call",
        {"name": "preview_group_order", "arguments": {"group_id": gid}},
        session_id=org_sid,
    )
    conf_id = prev_body["result"]["structuredContent"]["confirmation_id"]
    placed_body, _ = mcp_call(
        group_env["org_token"],
        "tools/call",
        {"name": "place_group_order", "arguments": {"group_id": gid, "confirmation_id": conf_id}},
        session_id=org_sid,
    )
    assert placed_body["result"]["structuredContent"]["status"] == "placed"


def test_group_order_migration_upgrade_and_downgrade(tmp_path, monkeypatch):
    database_url = f"sqlite+pysqlite:///{(tmp_path / 'group-mig.sqlite3').as_posix()}"
    engine = create_engine(database_url)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE restaurants (id VARCHAR(10) PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE dishes (id VARCHAR(10) PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE orders (id INTEGER PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE order_confirmations (id INTEGER PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)"))
        conn.execute(text("INSERT INTO alembic_version (version_num) VALUES ('20261226_03')"))

    monkeypatch.setenv("DATABASE_URL", database_url)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(config, "head")
    tables = set(inspect(engine).get_table_names())
    assert {"group_orders", "group_order_members", "group_order_items"} <= tables

    command.downgrade(config, "20261226_03")
    tables_after = set(inspect(engine).get_table_names())
    assert {"group_orders", "group_order_members", "group_order_items"}.isdisjoint(tables_after)
    engine.dispose()


def test_group_member_tracking_refresh_and_sse_without_weakening_order_ownership(group_env):
    client = group_env["client"]
    factory = group_env["factory"]
    org, friend, outsider = group_env["org"], group_env["friend"], group_env["outsider"]

    g = client.post("/api/group-orders", headers=org, json={"restaurant_id": "RG01"}).json()
    gid, code = g["id"], g["invite_code"]
    client.post("/api/group-orders/join", headers=friend, json={"invite_code": code})

    # Unplaced group returns 404 for tracking endpoints.
    assert client.get(f"/api/group-orders/{gid}/order", headers=org).status_code == 404
    assert client.get(f"/api/group-orders/{gid}/order/stream", headers=friend).status_code == 404

    client.post(f"/api/group-orders/{gid}/items", headers=org, json={"dish_id": "DG01", "quantity": 1})
    client.post(f"/api/group-orders/{gid}/items", headers=friend, json={"dish_id": "DG01", "quantity": 1})
    client.post(f"/api/group-orders/{gid}/lock", headers=org)
    conf_id = client.post(f"/api/group-orders/{gid}/preview", headers=org).json()["confirmation_id"]
    placed = client.post(
        f"/api/group-orders/{gid}/place",
        headers=org,
        json={"confirmation_id": conf_id},
    )
    assert placed.status_code == 200
    order_id = placed.json()["order"]["order_id"]

    # Unauthenticated and outsider are denied.
    assert client.get(f"/api/group-orders/{gid}/order").status_code == 401
    assert client.get(f"/api/group-orders/{gid}/order/stream").status_code == 401
    assert client.get(f"/api/group-orders/{gid}/order", headers=outsider).status_code == 404
    assert client.get(f"/api/group-orders/{gid}/order/stream", headers=outsider).status_code == 404
    assert client.get(f"/api/orders/{order_id}", headers=outsider).status_code == 404

    # Normal individual order ownership stays strictly organizer-only.
    assert client.get(f"/api/orders/{order_id}", headers=org).status_code == 200
    assert client.get(f"/api/orders/{order_id}", headers=friend).status_code == 404
    assert client.post(f"/api/orders/{order_id}/cancel", headers=friend).status_code == 404

    # Advance simulator time so both organizer and member see live status transition.
    with factory.begin() as db:
        order = db.get(Order, order_id)
        order.created_at = datetime.utcnow() - timedelta(seconds=125)

    # Organizer refresh succeeds via group endpoint with live status.
    org_refresh = client.get(f"/api/group-orders/{gid}/order", headers=org)
    assert org_refresh.status_code == 200
    assert org_refresh.json()["order_id"] == order_id
    assert org_refresh.json()["status"] == "preparing"

    # Non-organizer member refresh succeeds via group endpoint with same live status!
    friend_refresh = client.get(f"/api/group-orders/{gid}/order", headers=friend)
    assert friend_refresh.status_code == 200
    assert friend_refresh.json()["order_id"] == order_id
    assert friend_refresh.json()["status"] == "preparing"

    # Reopening group detail also returns the updated placed_order.
    detail = client.get(f"/api/group-orders/{gid}", headers=friend).json()
    assert detail["placed_order"]["order_id"] == order_id
    assert detail["placed_order"]["status"] == "preparing"

    # Mark delivered and verify SSE stream pushes authoritative status to Friend and closes cleanly.
    with factory.begin() as db:
        order = db.get(Order, order_id)
        order.status = "delivered"

    with client.stream("GET", f"/api/group-orders/{gid}/order/stream", headers=friend) as resp:
        assert resp.status_code == 200
        events = [
            json.loads(line.removeprefix("data: "))
            for line in resp.iter_lines()
            if line.startswith("data: ")
        ]
    assert len(events) == 1
    assert events[0]["type"] == "status"
    assert events[0]["order"]["order_id"] == order_id
    assert events[0]["order"]["status"] == "delivered"
