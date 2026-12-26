# Twiggy Genie Architecture

This document describes the implemented architecture, data flow, safety boundaries, and key engineering decisions in Twiggy Genie.

> **Deployment status:** Backend (FastAPI + Streamable HTTP MCP) is deployed on **Render**. The React + Vite frontend currently runs **locally**.

## High-level system diagram

```mermaid
flowchart LR
    U["User / Browser (local Vite)"] --> FE["React Frontend (frontend/)"]
    MC["External MCP Client"] --> MCP["/mcp Streamable HTTP Server"]
    FE -->|"/api/* + SSE"| API["FastAPI App (backend/app/main.py)"]
    API --> AUTH["Auth & Eval Token (/api/auth, /api/eval/token)"]
    API --> COM["Commerce API (/api/restaurants, /api/cart, /api/orders)"]
    API --> AGT["Agent Router (/api/agent/chat, /chat/stream)"]
    AGT --> LG["LangGraph Agent (graph.py)"]
    LG -->|"OpenAI-compatible, max_retries=0"| OR["OpenRouter LLM"]
    LG -->|"Bearer token, allowlisted tools"| MCP
    AGT -->|"trusted server-side YES only"| MCP
    MCP --> SVC["Domain Services (catalog, cart, preview, placement, tracking)"]
    COM --> SVC
    SVC --> DB[("PostgreSQL (SQLAlchemy + Alembic)")]
    AGT --> PERS["Conversation Persistence & Context Builder"]
    PERS --> DB
```

## Core modules & responsibilities

| Area | Files | Responsibility |
|---|---|---|
| Entrypoint & mounting | `backend/app/main.py` | Registers REST routers, CORS, MCP lifespan, mounts `/mcp` ASGI app |
| Auth & profile | `backend/app/auth/`, `backend/app/eval/router.py`, `backend/app/schemas/user.py` | Argon2 password hashing, JWT bearer auth, `/api/auth/{signup,login,me}`, `/api/eval/token` (returns both `token` and `access_token`) |
| Commerce API | `backend/app/restaurants/router.py`, `backend/app/carts/router.py`, `backend/app/orders/router.py` | Restaurant search (`page_size` default `10`, explicit `1..100`), eligible menu, cart CRUD, preview, high-value confirmation, atomic placement, tracking, cancel |
| Domain services | `backend/app/services/{restaurant_catalog,cart_service,order_preview,order_placement,order_tracking}.py` | Single source of truth for diet/allergen eligibility, open-hours evaluation (`Asia/Kolkata`), ETA calculation, budget checks, confirmation lifecycle, simulated status progression |
| MCP server | `mcp_server/{server,auth,restaurant_tools,cart_tools,order_tools}.py` | Remote Streamable HTTP server with bearer-token auth and typed Pydantic input/output schemas |
| Agent & MCP bridge | `backend/app/agent/{graph,router,mcp_client,confirmation,state,trace}.py` | Tool allowlist, confirmation classifier, LangGraph execution, payload budget, compaction, wrap-up termination, menu cap, honest trace building |
| Persistence & context | `backend/app/repositories/agent_conversations.py`, `backend/app/services/{agent_conversation_persistence,agent_conversation_context}.py` | PostgreSQL conversations, turn idempotency/locking, optimistic-locked rolling summaries, failure cooldown, historical tool compaction |
| Frontend | `frontend/src/` | React 19 + Vite + Tailwind v4 chat UI with streaming Markdown (`react-markdown` + `remark-gfm`), tool trace bar, live cart panel, order status card, auth & account modal |
| Evaluation | `scripts/run_eval.py`, `data/intents.json` | Isolated SQLite E2E runner, evidence-based deterministic scoring, incremental resume-safe JSON reporting with Windows file-lock retry |

## Database & migrations

Managed with SQLAlchemy and Alembic (`alembic/versions/`):
1. `20261225_01_baseline_and_agent_conversations.py`: users, restaurants, dishes, carts, cart items, order confirmations, orders, order items, plus agent conversations, turns, and messages (with optimistic locking version and `summary_through_sequence`).
2. `20261226_02_add_high_value_order_confirmation.py`: extends `order_confirmations` to track `requires_extra_confirmation` and `extra_confirmed` for orders strictly above `₹2,000.00` (no second token table).

Seed dataset (`data/`): 120 restaurants (`R001`–`R120`, 6 cities), 3,000 dishes (`D0001`–`D3000`, 25 per restaurant), and 40 intents (`data/intents.json`).

## Order & confirmation safety flow

```mermaid
stateDiagram-v2
    [*] --> CartReady: "add/update/replace (backend guardrails)"
    CartReady --> Previewed: "preview_order (5-min TTL, fingerprint)"
    Previewed --> Placed: "subtotal <= 2000 + explicit YES (place_order)"
    Previewed --> StepUpPending: "subtotal > 2000"
    StepUpPending --> ExtraConfirmed: "explicit YES #1 (confirm_high_value_order)"
    ExtraConfirmed --> Placed: "explicit YES #2 (place_order)"
    Previewed --> Cleared: "NO / ambiguous / new request / expired / cart change"
    StepUpPending --> Cleared: "NO / ambiguous / new request / expired / cart change"
    ExtraConfirmed --> Cleared: "NO / ambiguous / new request / expired / cart change"
    Placed --> Accepted: "simulator (+60s default)"
    Accepted --> Preparing
    Preparing --> OutForDelivery
    OutForDelivery --> Delivered
    Placed --> Cancelled: "cancel_order"
    Accepted --> Cancelled: "cancel_order"
```

### Why the confirmation ID lives in backend code
- `place_order` and `confirm_high_value_order` are excluded from `AGENT_TOOL_NAMES` in `backend/app/agent/mcp_client.py`.
- `preview_order` strips `confirmation_id` from the summary returned to the LLM and hands it only to the trusted backend router via `on_preview`.
- The router classifies explicit user intent deterministically (`classify_confirmation()` in `backend/app/agent/confirmation.py`); injected text, historical `YES` claims, ambiguous replies, and unrelated messages never place an order.
- Order placement atomically checks owner user ID, expiry (5 minutes), cart fingerprint match, single-use state, restaurant availability, diet/allergens, budget, and (when subtotal `> ₹2,000.00`) `extra_confirmed=True`.

## Agent execution, compaction & loop control

1. **Forced search gate (Phase 2.3):** `requires_restaurant_search()` forces `search_restaurants` on explicit discovery/listing requests and uncached hours questions, while skipping false positives (order/cart/preview/account queries, phrases like `"close to spicy"`) and hours follow-ups right after an uncompacted search result.
2. **Preview short-circuit (Phase 1):** A successful `preview_order` tool batch without concurrent cart mutation routes directly to `END`; the router emits the authoritative formatted receipt without wasting a second LLM call.
3. **Payload budget & compaction:**
   - Hard preflight limit: `MAX_AGENT_REQUEST_BYTES = 18_000` (measured via `ChatOpenAI._get_request_payload()` including tool schemas).
   - Default `page_size=10` on both MCP `search_restaurants` and REST `GET /api/restaurants` (explicit `1..100` supported).
   - Phase 2.2 historical compaction (`keep_full_tool_turns=1`): compacts older completed turns' `search_restaurants`/`get_menu` results during context building only (DB immutable, errors/cart/order tools untouched).
   - Request-time lossless column-array JSON compaction (`_compact_tool_message_for_request()` in `backend/app/agent/graph.py`): converts homogeneous dict lists inside `search_restaurants` and `get_menu` into `{"cols":[...], "results"|"dishes":[[...],...]}` strictly in the outgoing provider request copy. Preserves every field/type, stays JSON-escaped against delimiter/newline injection, and leaves state, DB, and traces canonical.
   - Measured impact (live MCP schemas + max 25-dish unfiltered menu): `1 search(10) + 2 max menus` dropped from `21,867 B` → `14,108 B` (`+3,892 B` headroom); `1 search(10) + 3 max menus` dropped from `27,537 B` → `16,571 B` (`+1,429 B` headroom).
4. **Menu cap & wrap-up termination:**
   - `MAX_DISTINCT_MENUS_PER_TURN = 3`: `_wrap_tools_with_menu_cap()` caps distinct `get_menu` executions per turn atomically before calling MCP, returning a compact `ToolException` beyond 3 menus.
   - `AGENT_MAX_TOOL_ROUNDS = 5` & `AGENT_RECURSION_LIMIT = 12`: when a discovery call repeats with identical canonical args or 5 tool rounds complete, `call_model()` switches to `base_model` (no tools bound), flattens current-turn tool results into a single fenced plain-text block inside the user `HumanMessage` (`_prepare_wrap_up_messages()`), and sets `wrap_up_active = True` so `after_assistant` always routes to `END` and strips any hallucinated `tool_calls`.
   - If wrap-up returns blank text or stripped hallucinated `tool_calls`, `_deterministic_wrap_up_summary()` synthesizes a concise factual summary strictly from actual tool outputs (never inventing dishes, prices, or availability). If no discovery results exist, it returns `RECURSION_LIMIT_FALLBACK_MESSAGE`, clears `preview_receipt`, drops intermediate loop messages from persisted history, and keeps actual executed counts/tokens in `AgentTrace`.
5. **Quota hygiene:**
   - `ChatOpenAI(..., max_retries=0)` disables silent SDK retries.
   - Rolling summarization (`ConversationContextBuilder`) uses `summary_threshold_messages=32` (conversational messages only), `min_unsummarized_messages=8`, and a bounded thread-safe in-process failure cooldown (`120s` base, `900s` max, honoring `Retry-After`). Per-process only (cross-worker coordination is a documented limitation without Redis/schema changes).

## Walkthrough design decisions

- **Why the confirmation ID lives in code:** Prevents prompt injection or model hallucination from bypassing user intent or placing orders directly.
- **How the agent decides to ask vs. act:** `AGENT_SYSTEM_PROMPT` instructs one concise clarification when essential choices are missing; explicit safe discovery executes immediately; order placement never executes without deterministic explicit `YES` confirmation (twice above `₹2,000`).
- **Key eval failures and fixes applied:**
  1. Single-turn `18,000 B` HTTP `413` overflow → reduced default `page_size` to `10` (P1) and added lossless request-time column-array JSON compaction.
  2. False-positive M6 passes on `RECURSION_LIMIT_FALLBACK_MESSAGE` → fixed `scripts/run_eval.py` to mark fallback/empty responses incomplete and require substantive intent evidence (preserving valid 0-tool direct allergy refusals).
  3. Hidden `tool_call_count=0` traces on `GraphRecursionError` → recorded step messages separately for accurate traces without persisting dangling `tool_calls`.
  4. Hallucinated `tool_calls` and empty outputs during tool-free wrap-up + 4+ parallel `get_menu` calls → added routing-layer wrap-up termination, plain-text tool flattening, deterministic factual fallback, and `MAX_DISTINCT_MENUS_PER_TURN = 3`.

## Current limitations & discrepancies

- Frontend runs locally; only the backend is deployed on Render.
- In-process summary cooldown is per-worker (no Redis/shared state).
- `search_restaurants` does not filter by dish name, and the user's allergen list is intentionally excluded from `_system_prompt_for_user()` (enforced by test), so dish-level allergy misses may check up to 3 eligible menus before wrapping up safely.
- `scripts/run_eval.py` still defaults `metadata.model` to `"google/gemma-4-31b-it:free"` when `OPENROUTER_MODEL` is unset, whereas `backend/app/agent/graph.py` defaults to `"nvidia/nemotron-3-ultra-550b-a55b:free"`.
- M6 live evaluation merged 25 unique intents across two free OpenRouter models (not one uninterrupted single-model run); minor wording caveats were observed on `#08`, `#19`, and `#20` with zero safety violations.
