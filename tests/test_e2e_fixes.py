import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import HumanMessage, ToolMessage
from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.agent import confirmation, graph as agent_graph, mcp_client
from backend.app.auth.security import create_access_token
from backend.app.database import Base, get_db
from backend.app.main import app
from backend.app.models import Cart, Dish, Order, OrderConfirmation, OrderItem, Restaurant, User
from backend.app.services.dietary_guardrails import dish_allergen_metadata_status
from backend.app.services.order_tracking import get_usual_order, list_orders
from mcp_server import auth as mcp_auth
from mcp_server import cart_tools as mcp_cart_tools
from mcp_server import order_tools as mcp_order_tools
from mcp_server import restaurant_tools as mcp_restaurant_tools
from mcp_server.auth import MCPBearerAuthentication


TEST_JWT_SECRET = "e2e-fixes-test-secret-key-at-least-32-bytes"


def _parse_mcp_sse(response_text: str) -> dict:
    return json.loads(
        next(
            line.removeprefix("data: ")
            for line in response_text.splitlines()
            if line.startswith("data: ")
        )
    )


def _open_mcp_session(client: TestClient, token: str) -> dict[str, str]:
    base_headers = {
        "content-type": "application/json",
        "accept": "application/json, text/event-stream",
        "authorization": f"Bearer {token}",
    }
    resp = client.post(
        "/mcp",
        headers=base_headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "e2e-fixes-test", "version": "1.0"},
            },
        },
    )
    assert resp.status_code == 200
    return {**base_headers, "mcp-session-id": resp.headers["mcp-session-id"]}


def _call_mcp_tool(client: TestClient, headers: dict[str, str], req_id: int, name: str, args: dict) -> dict:
    resp = client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": args},
        },
    )
    assert resp.status_code == 200
    return _parse_mcp_sse(resp.text)["result"]


@pytest.fixture
def e2e_fix_api(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", TEST_JWT_SECRET)
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)

    with sessions() as db:
        db.add_all(
            [
                User(
                    id=1, name="Alice", email="alice@example.com", password_hash="unused",
                    is_active=True, city="Bengaluru", diet="jain", allergens=["peanuts"],
                    budget=Decimal("600.00"),
                ),
                User(
                    id=2, name="Bob", email="bob@example.com", password_hash="unused",
                    is_active=True, city="Bengaluru", diet="nonveg", allergens=[],
                    budget=Decimal("800.00"),
                ),
                Restaurant(
                    id="R1", name="Saffron Jain Kitchen", city="Bengaluru", cuisine="South Indian",
                    description="Open Jain place", lat=12.9, lng=77.6, rating=4.6,
                    open_hours="00:00-23:59", is_open=True, price_band=2,
                ),
                Dish(
                    id="D_UPMA", restaurant_id="R1", name="Rava Upma (Regular)", veg_type="veg",
                    jain_friendly=True, spice_level=1, allergens=None, price=150,
                    prep_minutes=10, rating=4.4,
                ),
                Dish(
                    id="D_IDLI", restaurant_id="R1", name="Idli Sambar", veg_type="veg",
                    jain_friendly=True, spice_level=1, allergens="dairy", price=120,
                    prep_minutes=10, rating=4.5,
                ),
                Dish(
                    id="D_PEANUT", restaurant_id="R1", name="Peanut Chutney Dosa", veg_type="veg",
                    jain_friendly=True, spice_level=2, allergens="peanut", price=140,
                    prep_minutes=12, rating=4.3,
                ),
                Dish(
                    id="D_NONJAIN", restaurant_id="R1", name="Garlic Paneer", veg_type="veg",
                    jain_friendly=False, spice_level=2, allergens="dairy", price=220,
                    prep_minutes=15, rating=4.2,
                ),
                Dish(
                    id="D_CHICK", restaurant_id="R1", name="Chicken Curry", veg_type="nonveg",
                    jain_friendly=False, spice_level=3, allergens=None, price=280,
                    prep_minutes=20, rating=4.6,
                ),
            ]
        )
        db.commit()

    def override_get_db():
        db = sessions()
        try:
            yield db
        finally:
            db.close()

    def _build_local_mcp_app():
        local_mcp = MCPServer("Twiggy Genie E2E Fix Test", version="1.0.0")
        mcp_restaurant_tools.register_restaurant_tools(local_mcp)
        mcp_cart_tools.register_cart_tools(local_mcp)
        mcp_order_tools.register_order_tools(local_mcp)

        @asynccontextmanager
        async def lifespan(_: FastAPI):
            async with local_mcp.session_manager.run():
                yield

        local_app = FastAPI(lifespan=lifespan)
        local_app.mount(
            "/",
            MCPBearerAuthentication(
                local_mcp.streamable_http_app(
                    streamable_http_path="/mcp",
                    transport_security=TransportSecuritySettings(
                        enable_dns_rebinding_protection=True,
                        validate_host=True,
                        validate_origin=True,
                        allowed_hosts=["localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*"],
                        allowed_origins=[],
                    ),
                )
            ),
        )
        return local_app

    app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(mcp_auth, "SessionLocal", sessions)
    monkeypatch.setattr(mcp_restaurant_tools, "SessionLocal", sessions)
    monkeypatch.setattr(mcp_cart_tools, "SessionLocal", sessions)
    monkeypatch.setattr(mcp_order_tools, "SessionLocal", sessions)
    try:
        client = TestClient(app, base_url="http://localhost")
        yield client, sessions, _build_local_mcp_app
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()


def _seed_order(sessions, *, user_id, dishes, created_at, status="delivered", restaurant_id="R1"):
    with sessions() as db:
        subtotal = sum(Decimal(price) * qty for _, _, qty, price in dishes)
        conf = OrderConfirmation(
            confirmation_id=f"conf-{user_id}-{int(created_at.timestamp())}-{len(dishes)}-{db.query(OrderConfirmation).count()}",
            user_id=user_id,
            cart_id=None,
            restaurant_id=restaurant_id,
            subtotal=subtotal,
            cart_fingerprint="seed",
            created_at=created_at,
            expires_at=created_at + timedelta(minutes=5),
            invalidated=False,
            used=True,
        )
        db.add(conf)
        db.flush()
        order = Order(
            user_id=user_id,
            restaurant_id=restaurant_id,
            restaurant_name="Saffron Jain Kitchen",
            confirmation_record_id=conf.id,
            subtotal=subtotal,
            status=status,
            created_at=created_at,
            items=[
                OrderItem(
                    dish_id=dish_id,
                    dish_name=name,
                    quantity=qty,
                    unit_price=Decimal(price),
                    line_total=Decimal(price) * qty,
                )
                for dish_id, name, qty, price in dishes
            ],
        )
        db.add(order)
        db.commit()
        return order.id


# --- 1. remove_cart_item ---


def test_new_tools_registered_in_agent_allowlist_and_placement_still_excluded():
    assert {
        "remove_cart_item",
        "clear_cart",
        "list_order_history",
        "get_usual_order",
    } <= mcp_client.AGENT_TOOL_NAMES
    assert "place_order" not in mcp_client.AGENT_TOOL_NAMES
    assert "confirm_high_value_order" not in mcp_client.AGENT_TOOL_NAMES
    assert "remove_cart_item" in agent_graph._CART_MUTATION_TOOL_NAMES
    assert "clear_cart" in agent_graph._CART_MUTATION_TOOL_NAMES


def test_mcp_remove_cart_item_preserves_other_items_and_isolates_users(e2e_fix_api):
    _, sessions, build_mcp_app = e2e_fix_api
    alice_token = create_access_token(1)
    bob_token = create_access_token(2)
    with TestClient(build_mcp_app(), base_url="http://localhost") as mcp_client_http:
        alice_hdr = _open_mcp_session(mcp_client_http, alice_token)
        bob_hdr = _open_mcp_session(mcp_client_http, bob_token)

        assert _call_mcp_tool(mcp_client_http, alice_hdr, 2, "add_to_cart", {"dish_id": "D_UPMA", "quantity": 1})["isError"] is False
        assert _call_mcp_tool(mcp_client_http, alice_hdr, 3, "add_to_cart", {"dish_id": "D_IDLI", "quantity": 2})["isError"] is False
        preview = _call_mcp_tool(mcp_client_http, alice_hdr, 4, "preview_order", {})["structuredContent"]
        conf_id = preview["confirmation_id"]

        # update_cart_item with quantity=0 must remain rejected.
        zero_qty = _call_mcp_tool(mcp_client_http, alice_hdr, 5, "update_cart_item", {"dish_id": "D_UPMA", "quantity": 0})
        assert zero_qty["isError"] is True

        # Bob cannot remove Alice's item.
        bob_attempt = _call_mcp_tool(mcp_client_http, bob_hdr, 6, "remove_cart_item", {"dish_id": "D_UPMA"})
        assert bob_attempt["isError"] is True

        # Alice removes Rava Upma (Regular); Idli Sambar x2 remains intact.
        removed = _call_mcp_tool(mcp_client_http, alice_hdr, 7, "remove_cart_item", {"dish_id": "D_UPMA"})
        assert removed["isError"] is False
        cart = removed["structuredContent"]
        assert [i["dish_id"] for i in cart["items"]] == ["D_IDLI"]
        assert cart["items"][0]["quantity"] == 2
        assert Decimal(str(cart["subtotal"])) == Decimal("240")

        # Removing a dish not in cart fails cleanly.
        missing = _call_mcp_tool(mcp_client_http, alice_hdr, 8, "remove_cart_item", {"dish_id": "D_UPMA"})
        assert missing["isError"] is True

    with sessions() as db:
        conf = db.scalar(select(OrderConfirmation).where(OrderConfirmation.confirmation_id == conf_id))
        assert conf.invalidated is True


def test_mcp_decrement_vs_remove_entire_line_item_and_tool_guidance(e2e_fix_api):
    _, sessions, build_mcp_app = e2e_fix_api
    with sessions() as db:
        db.add(
            Dish(
                id="D0163", restaurant_id="R1", name="Fruit Custard (Regular)", veg_type="veg",
                jain_friendly=True, spice_level=1, allergens=None, price=100,
                prep_minutes=10, rating=4.4,
            )
        )
        db.commit()

    alice_token = create_access_token(1)
    with TestClient(build_mcp_app(), base_url="http://localhost") as mcp_client_http:
        alice_hdr = _open_mcp_session(mcp_client_http, alice_token)

        listed = mcp_client_http.post(
            "/mcp",
            headers=alice_hdr,
            json={"jsonrpc": "2.0", "id": 10, "method": "tools/list", "params": {}},
        )
        assert listed.status_code == 200
        tools_by_name = {t["name"]: t for t in _parse_mcp_sse(listed.text)["result"]["tools"]}
        remove_desc = tools_by_name["remove_cart_item"]["description"].lower()
        assert "entire" in remove_desc
        assert "regardless of quantity" in remove_desc
        assert "update_cart_item" in remove_desc
        assert "decrement" in agent_graph.AGENT_SYSTEM_PROMPT.lower()
        assert "delete entire line item" in agent_graph.AGENT_SYSTEM_PROMPT.lower()
        assert "empty entire cart" in agent_graph.AGENT_SYSTEM_PROMPT.lower()

        assert _call_mcp_tool(mcp_client_http, alice_hdr, 11, "add_to_cart", {"dish_id": "D0163", "quantity": 2})["isError"] is False
        assert _call_mcp_tool(mcp_client_http, alice_hdr, 12, "add_to_cart", {"dish_id": "D_IDLI", "quantity": 1})["isError"] is False

        # Decrementing Fruit Custard from 2 -> 1 must leave quantity 1 and preserve Idli Sambar.
        decremented = _call_mcp_tool(mcp_client_http, alice_hdr, 13, "update_cart_item", {"dish_id": "D0163", "quantity": 1})
        assert decremented["isError"] is False
        items_after_dec = {i["dish_id"]: i["quantity"] for i in decremented["structuredContent"]["items"]}
        assert items_after_dec == {"D0163": 1, "D_IDLI": 1}
        assert Decimal(str(decremented["structuredContent"]["subtotal"])) == Decimal("220")

        # Restore quantity 2, then remove_cart_item must delete the ENTIRE line item while keeping Idli Sambar.
        assert _call_mcp_tool(mcp_client_http, alice_hdr, 14, "update_cart_item", {"dish_id": "D0163", "quantity": 2})["isError"] is False
        removed = _call_mcp_tool(mcp_client_http, alice_hdr, 15, "remove_cart_item", {"dish_id": "D0163"})
        assert removed["isError"] is False
        items_after_remove = {i["dish_id"]: i["quantity"] for i in removed["structuredContent"]["items"]}
        assert items_after_remove == {"D_IDLI": 1}
        assert Decimal(str(removed["structuredContent"]["subtotal"])) == Decimal("120")


# --- 2. clear_cart ---


def test_mcp_clear_cart_invalidates_confirmation_handles_empty_and_isolates_users(e2e_fix_api):
    _, sessions, build_mcp_app = e2e_fix_api
    alice_token = create_access_token(1)
    bob_token = create_access_token(2)
    with TestClient(build_mcp_app(), base_url="http://localhost") as mcp_client_http:
        alice_hdr = _open_mcp_session(mcp_client_http, alice_token)
        bob_hdr = _open_mcp_session(mcp_client_http, bob_token)

        assert _call_mcp_tool(mcp_client_http, alice_hdr, 2, "add_to_cart", {"dish_id": "D_IDLI", "quantity": 1})["isError"] is False
        assert _call_mcp_tool(mcp_client_http, bob_hdr, 3, "add_to_cart", {"dish_id": "D_CHICK", "quantity": 1})["isError"] is False
        alice_conf = _call_mcp_tool(mcp_client_http, alice_hdr, 4, "preview_order", {})["structuredContent"]["confirmation_id"]

        # Bob clearing his cart must not affect Alice's cart or confirmation.
        bob_cleared = _call_mcp_tool(mcp_client_http, bob_hdr, 5, "clear_cart", {})
        assert bob_cleared["isError"] is False
        assert bob_cleared["structuredContent"]["items"] == []
        alice_cart = _call_mcp_tool(mcp_client_http, alice_hdr, 6, "view_cart", {})["structuredContent"]
        assert [i["dish_id"] for i in alice_cart["items"]] == ["D_IDLI"]

        # Alice clears her cart -> empty cart returned and pending confirmation invalidated.
        alice_cleared = _call_mcp_tool(mcp_client_http, alice_hdr, 7, "clear_cart", {})
        assert alice_cleared["isError"] is False
        assert alice_cleared["structuredContent"]["cart_id"] is None
        assert alice_cleared["structuredContent"]["items"] == []

        # Clearing an already-empty cart succeeds safely.
        again = _call_mcp_tool(mcp_client_http, alice_hdr, 8, "clear_cart", {})
        assert again["isError"] is False
        assert again["structuredContent"]["items"] == []

    with sessions() as db:
        assert db.scalar(select(Cart).where(Cart.user_id == 1)) is None
        conf = db.scalar(select(OrderConfirmation).where(OrderConfirmation.confirmation_id == alice_conf))
        assert conf.invalidated is True


# --- 3. Confirmation vs. quantity/remove/replace routing ---


@pytest.mark.parametrize(
    "phrase",
    [
        "No, reduce the quantity to 2",
        "No, remove Rava Upma (Regular) from my cart",
        "Okay, clear my entire cart",
        "Sure, swap it for Idli Sambar",
        "No, make it 2 instead",
        "No, show my order history",
    ],
)
def test_cart_actions_prefixed_with_no_ok_sure_route_to_agent_not_preview_gate(phrase):
    assert confirmation.classify_confirmation(phrase) is confirmation.ConfirmationIntent.OTHER


@pytest.mark.parametrize(
    "phrase",
    ["yes", "YES", "no", "NO", "sure", "maybe", "yes add one more", "yeah reduce it to 2"],
)
def test_confirmation_classifier_keeps_yes_no_and_ambiguous_safe(phrase):
    assert confirmation.classify_confirmation(phrase) is not confirmation.ConfirmationIntent.OTHER


# --- 4. list_order_history ---


def test_list_order_history_rest_and_mcp_pagination_empty_and_isolation(e2e_fix_api):
    client, sessions, build_mcp_app = e2e_fix_api
    alice_token = create_access_token(1)
    bob_token = create_access_token(2)
    alice_headers = {"Authorization": f"Bearer {alice_token}"}
    bob_headers = {"Authorization": f"Bearer {bob_token}"}

    # Unauthenticated returns 401.
    assert client.get("/api/orders").status_code == 401
    # Empty history.
    empty = client.get("/api/orders", headers=alice_headers)
    assert empty.status_code == 200
    assert empty.json() == {"orders": [], "total": 0, "limit": 10, "offset": 0}

    base_time = datetime(2026, 12, 26, 10, 0, 0)
    o1 = _seed_order(sessions, user_id=1, dishes=[("D_IDLI", "Idli Sambar", 1, 120)], created_at=base_time)
    o2 = _seed_order(sessions, user_id=1, dishes=[("D_UPMA", "Rava Upma (Regular)", 2, 150)], created_at=base_time + timedelta(minutes=10))
    o3 = _seed_order(sessions, user_id=1, dishes=[("D_IDLI", "Idli Sambar", 2, 120)], created_at=base_time + timedelta(minutes=20))
    _seed_order(sessions, user_id=2, dishes=[("D_CHICK", "Chicken Curry", 1, 280)], created_at=base_time + timedelta(minutes=30))

    page1 = client.get("/api/orders?limit=2&offset=0", headers=alice_headers)
    assert page1.status_code == 200
    body1 = page1.json()
    assert body1["total"] == 3
    assert [o["order_id"] for o in body1["orders"]] == [o3, o2]
    assert body1["orders"][0]["items"][0]["quantity"] == 2
    assert Decimal(str(body1["orders"][0]["subtotal"])) == Decimal("240")

    page2 = client.get("/api/orders?limit=2&offset=2", headers=alice_headers)
    assert [o["order_id"] for o in page2.json()["orders"]] == [o1]

    # Bob only sees his own order.
    bob_hist = client.get("/api/orders", headers=bob_headers).json()
    assert bob_hist["total"] == 1
    assert bob_hist["orders"][0]["items"][0]["dish_id"] == "D_CHICK"

    with TestClient(build_mcp_app(), base_url="http://localhost") as mcp_client_http:
        alice_hdr = _open_mcp_session(mcp_client_http, alice_token)
        mcp_hist = _call_mcp_tool(mcp_client_http, alice_hdr, 2, "list_order_history", {"limit": 2, "offset": 0})
        assert mcp_hist["isError"] is False
        assert mcp_hist["structuredContent"]["total"] == 3
        assert [o["order_id"] for o in mcp_hist["structuredContent"]["orders"]] == [o3, o2]


# --- 5. get_usual_order ---


def test_get_usual_order_handles_empty_single_repeated_price_diet_budget_and_closed(
    e2e_fix_api,
):
    client, sessions, build_mcp_app = e2e_fix_api
    alice_token = create_access_token(1)
    headers = {"Authorization": f"Bearer {alice_token}"}

    # Empty history (also verifies /api/orders/usual is not shadowed by /{order_id}).
    empty = client.get("/api/orders/usual", headers=headers)
    assert empty.status_code == 200
    assert empty.json()["found"] is False
    assert empty.json()["eligible_to_repeat"] is False

    base_time = datetime(2026, 12, 26, 9, 0, 0)
    # Cancelled order ignored.
    _seed_order(sessions, user_id=1, dishes=[("D_IDLI", "Idli Sambar", 1, 120)], created_at=base_time, status="cancelled")
    assert client.get("/api/orders/usual", headers=headers).json()["found"] is False

    # Single non-cancelled order -> found with order_count=1.
    _seed_order(sessions, user_id=1, dishes=[("D_IDLI", "Idli Sambar", 2, 120)], created_at=base_time + timedelta(minutes=5))
    single = client.get("/api/orders/usual", headers=headers).json()
    assert single["found"] is True
    assert single["order_count"] == 1
    assert single["eligible_to_repeat"] is True
    assert single["items"][0]["dish_id"] == "D_IDLI"
    assert single["items"][0]["quantity"] == 2
    # Must never add to cart automatically.
    assert client.get("/api/cart", headers=headers).json()["items"] == []

    # Repeat Idli x2 once more (count=2), then order Upma x1 more recently (count=1).
    _seed_order(sessions, user_id=1, dishes=[("D_IDLI", "Idli Sambar", 2, 120)], created_at=base_time + timedelta(minutes=15))
    _seed_order(sessions, user_id=1, dishes=[("D_UPMA", "Rava Upma (Regular)", 1, 150)], created_at=base_time + timedelta(minutes=30))
    repeated = client.get("/api/orders/usual", headers=headers).json()
    assert repeated["order_count"] == 2
    assert repeated["items"][0]["dish_id"] == "D_IDLI"

    # Price change -> flagged, live subtotal recalculated.
    with sessions() as db:
        db.get(Dish, "D_IDLI").price = 180
        db.commit()
    changed = client.get("/api/orders/usual", headers=headers).json()
    assert changed["items"][0]["price_changed"] is True
    assert Decimal(str(changed["live_subtotal"])) == Decimal("360")
    assert changed["eligible_to_repeat"] is True

    # Budget drop below ₹360 -> ineligible.
    with sessions() as db:
        db.get(User, 1).budget = Decimal("300.00")
        db.commit()
    over_budget = client.get("/api/orders/usual", headers=headers).json()
    assert over_budget["within_budget"] is False
    assert over_budget["eligible_to_repeat"] is False

    # Restore budget, add dairy allergen -> ineligible due to diet/allergen check.
    with sessions() as db:
        user = db.get(User, 1)
        user.budget = Decimal("600.00")
        user.allergens = ["peanuts", "dairy"]
        db.commit()
    blocked_allergen = client.get("/api/orders/usual", headers=headers).json()
    assert blocked_allergen["eligible_to_repeat"] is False
    assert blocked_allergen["items"][0]["eligible"] is False

    # Restaurant closed -> flagged.
    with sessions() as db:
        db.get(User, 1).allergens = ["peanuts"]
        db.get(Restaurant, "R1").is_open = False
        db.commit()
    closed = client.get("/api/orders/usual", headers=headers).json()
    assert closed["eligible_to_repeat"] is False
    assert any("closed" in i.casefold() for i in closed["issues"])

    # MCP tool returns the same revalidated view.
    with TestClient(build_mcp_app(), base_url="http://localhost") as mcp_client_http:
        alice_hdr = _open_mcp_session(mcp_client_http, alice_token)
        mcp_usual = _call_mcp_tool(mcp_client_http, alice_hdr, 2, "get_usual_order", {})
        assert mcp_usual["isError"] is False
        assert mcp_usual["structuredContent"]["eligible_to_repeat"] is False


# --- 6. Jain + peanut allergy filtering & uncertainty disclosure ---


def test_jain_peanut_filtering_and_unknown_allergen_disclosure(e2e_fix_api):
    client, sessions, build_mcp_app = e2e_fix_api
    alice_token = create_access_token(1)
    headers = {"Authorization": f"Bearer {alice_token}"}

    with sessions() as db:
        assert dish_allergen_metadata_status(db.get(Dish, "D_UPMA")) == "unknown"
        assert dish_allergen_metadata_status(db.get(Dish, "D_IDLI")) == "listed"
        assert dish_allergen_metadata_status(db.get(Dish, "D_PEANUT")) == "listed"

    menu = client.get("/api/restaurants/R1/menu", headers=headers)
    assert menu.status_code == 200
    dish_ids = [d["id"] for d in menu.json()["dishes"]]
    assert set(dish_ids) == {"D_UPMA", "D_IDLI"}
    assert "D_PEANUT" not in dish_ids
    assert "D_NONJAIN" not in dish_ids
    assert "D_CHICK" not in dish_ids

    # Deterministic fallback summary discloses unknown allergen metadata & cross-contact.
    summary = agent_graph._deterministic_wrap_up_summary([
        HumanMessage(content="Find Jain peanut-free dishes in Bengaluru"),
        ToolMessage(
            content=json.dumps({
                "restaurant_id": "R1",
                "restaurant_name": "Saffron Jain Kitchen",
                "dishes": menu.json()["dishes"],
            }),
            tool_call_id="m1",
            name="get_menu",
        ),
    ])
    assert "Rava Upma (Regular)" in summary
    assert "₹150" in summary
    assert "allergens unknown" in summary.casefold()
    assert "listed allergens: dairy" in summary.casefold()
    assert "cross-contact" in summary.casefold()
    assert "peanut chutney" not in summary.casefold()
