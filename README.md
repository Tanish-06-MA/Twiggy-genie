# Twiggy Genie

AI-powered food discovery and ordering platform built with **FastAPI**, **PostgreSQL (SQLAlchemy + Alembic)**, a remote **Streamable HTTP MCP server**, **LangGraph + OpenRouter**, and a **React + Vite** web chat client.

> **Deployment status:** The FastAPI + MCP backend is deployed on **Render**. The React frontend currently runs **locally** (no production frontend deployment is claimed).

## Components

1. **Twiggy Commerce API (`backend/app/`)**: Auth, profiles, restaurant catalog search (with dietary/allergen filtering and opening-hours checks), menus, carts, order preview/high-value confirmation/placement, and simulated order tracking/cancellation.
2. **Twiggy MCP Server (`mcp_server/`)**: Authenticated Streamable HTTP endpoint mounted at `/mcp`, exposing typed tools with per-user bearer-token isolation.
3. **Genie Agent (`backend/app/agent/`)**: LangGraph conversational agent backed by OpenRouter over the same MCP tools, with PostgreSQL conversation persistence, rolling summaries, lossless request-time compaction, loop/menu guardrails, and SSE streaming.
4. **Genie Web App (`frontend/`)**: Local React + Vite chat UI with auth, profile modal, streaming Markdown (`react-markdown` + `remark-gfm`), visible tool-call trace bar, live cart panel, and order status card.

## Quick start (local)

### Backend

```powershell
uv sync
uv run alembic upgrade head
uv run uvicorn backend.app.main:app --reload
```

### Environment variables

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | PostgreSQL connection URL (Neon/local) |
| `JWT_SECRET_KEY` | Signing secret for JWT bearer tokens |
| `OPENROUTER_API_KEY` | OpenRouter API key for Genie agent calls |
| `OPENROUTER_MODEL` | Model ID; defaults to `nvidia/nemotron-3-ultra-550b-a55b:free` in `backend/app/agent/graph.py` |
| `TWIGGY_MCP_URL` | Full MCP endpoint URL (e.g. `http://127.0.0.1:8000/mcp` or deployed `<url>/mcp`) |
| `MCP_ALLOWED_HOSTS` | Allowed hostnames for MCP host validation (include deployment host and `127.0.0.1:*` locally) |
| `ORDER_STATUS_STEP_SECONDS` | Optional order simulator step duration in seconds (default `60`) |
| `CORS_ALLOWED_ORIGINS` | Optional extra comma-separated CORS origins (localhost `:5173` allowed by default) |
| `TWIGGY_AGENT_INPUT_USD_PER_MILLION` | Optional operator-configured input token price for cost estimates |
| `TWIGGY_AGENT_OUTPUT_USD_PER_MILLION` | Optional operator-configured output token price for cost estimates |

### Frontend (local)

See [frontend/README.md](frontend/README.md).

```powershell
cd frontend
npm install
npm run dev
```

## Authentication & evaluation token

- `POST /api/auth/signup`: register a user (`name`, `email`, `password`, `city`, `diet`, `allergens`).
- `POST /api/auth/login`: returns a JWT `access_token`.
- `GET /api/auth/me`: returns the authenticated user's profile.
- **Automated test token:** `POST /api/eval/token` creates a fresh active user with the supplied profile and returns HTTP `201` with both `token` and `access_token` (usable as `Authorization: Bearer <token>` against REST APIs and `/mcp`):

```bash
curl -X POST http://127.0.0.1:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanuts"],"city":"Bengaluru","budget":500}'
```

Supported diets: `veg`, `jain`, `eggetarian`, `nonveg`. `budget` must be `> 0`. Every cart, preview, confirmation, order, and conversation is strictly isolated per authenticated user.

## Commerce API overview

- `GET /api/restaurants`: filter by `city`, `cuisine`, `min_rating`, `max_price`, `open_now`, `availability` (`any` | `open` | `closed`), `page` (default `1`), `page_size` (default `10`, explicit `1..100`).
- `GET /api/restaurants/{restaurant_id}/menu`: eligible dishes only under the caller's diet and allergens.
- `GET /api/cart`, `POST /api/cart/items`, `PATCH /api/cart/items/{dish_id}`, `DELETE /api/cart/items/{dish_id}`, `DELETE /api/cart`: server-calculated cart with guardrail enforcement.
- `POST /api/orders/preview`: revalidates cart and creates a 5-minute `OrderConfirmation` (`confirmation_id`, cart fingerprint).
- `POST /api/orders/confirm-high-value`: records the extra explicit step-up confirmation required for orders strictly above `₹2,000.00`.
- `POST /api/orders`: places the order atomically from a valid, unexpired, single-use `confirmation_id` (requires step-up confirmation when subtotal `> ₹2,000.00`).
- `GET /api/orders/{order_id}` and `POST /api/orders/{order_id}/cancel`: simulated lifecycle `placed → accepted → preparing → out_for_delivery → delivered` (cancellable while `placed` or `accepted`).
- `POST /api/agent/chat` and `POST /api/agent/chat/stream`: persistent JSON and SSE chat endpoints.

## MCP server (`/mcp`)

Authenticated via `Authorization: Bearer <token>` over Streamable HTTP.

| Tool | Exposed to Genie LLM? | Purpose |
|---|---|---|
| `search_restaurants` | Yes | Filtered catalog search (`page_size` defaults to `10`, `1..100` supported); includes `open_hours` and live `is_open` |
| `get_menu` | Yes | Eligible dishes only under user diet & allergens |
| `add_to_cart` | Yes | Incremental add with backend diet, allergen, budget, and open-hours enforcement |
| `update_cart_item` | Yes | Exact quantity update with guardrail revalidation |
| `replace_cart_item` | Yes | Atomic same-restaurant dish swap preserving quantity |
| `view_cart` | Yes | Authoritative cart items, prices, and subtotal |
| `preview_order` | Yes | Revalidates cart and creates 5-minute confirmation; confirmation ID is withheld from the LLM |
| `track_order` | Yes | Reads simulated order status for the caller's order |
| `cancel_order` | Yes | Cancels the caller's order while cancellable |
| `confirm_high_value_order` | **No** | Application-only step-up confirmation for subtotals `> ₹2,000.00` |
| `place_order` | **No** | Application-only atomic order placement from a valid `confirmation_id` |

## Safety gates & agent reliability

- **Backend-enforced guardrails:** Allergen, diet, closed-restaurant, budget, ownership, expiry, fingerprint, and single-use confirmation checks run in backend services and MCP tools — never trusted to the prompt alone.
- **Prompt-injection hardening:** Restaurant descriptions are excluded from tool responses and profile/tool data are explicitly fenced as untrusted data.
- **Confirmation gate (`<= ₹2,000` vs. `> ₹2,000`):** `preview_order` short-circuits directly to the authoritative receipt; `place_order` and `confirm_high_value_order` are excluded from `AGENT_TOOL_NAMES`. Orders `<= ₹2,000.00` require one explicit `YES`; orders strictly `> ₹2,000.00` require two sequential explicit `YES` replies (`confirm_high_value_order` → `place_order`). `NO`, ambiguous replies, or new requests clear the pending preview.
- **Quota & context controls:**
  - `ChatOpenAI(..., max_retries=0)` (no hidden SDK retry amplification).
  - `MAX_AGENT_REQUEST_BYTES = 18_000` preflight guard on full OpenAI-compatible payloads.
  - Phase 2.2 historical compaction of older `search_restaurants`/`get_menu` results (`keep_full_tool_turns=1`, DB immutable).
  - Request-time lossless column-array JSON compaction (`cols` header + row arrays) inside `fit_for_request()` for `search_restaurants` and `get_menu` — preserves every field/type, JSON-escaped, without changing MCP contracts, DB history, or traces.
  - `AGENT_RECURSION_LIMIT = 12`, `AGENT_MAX_TOOL_ROUNDS = 5`, duplicate discovery detection, routing-layer wrap-up termination (`after_assistant` always routes to `END` and strips hallucinated `tool_calls`), plain-text flattening of current-turn tool results during wrap-up, and deterministic factual fallback if wrap-up output is blank.
  - `MAX_DISTINCT_MENUS_PER_TURN = 3` per-turn cap on distinct `get_menu` calls (protects the 18 KB budget during parallel dish scanning).
  - Honest `GraphRecursionError` tracing: preserves actual `llm_call_count`, `tool_call_count`, `tool_names`, and tokens in `AgentTrace` without persisting intermediate loop `tool_calls`.

## Persistent conversations & rolling summaries

Conversations, turns (idempotent per `request_id`, concurrency-locked), messages, rolling summaries, and pending confirmation links are stored in PostgreSQL (Alembic revisions `20261225_01` and `20261226_02`). Rolling summarization triggers when conversational message count exceeds `32` with at least `8` unsummarized messages, uses a thread-safe bounded in-process failure cooldown (`120s` base, `900s` max, honoring `Retry-After`), and clears cooldown on optimistic-lock conflicts only when a newer summary was actually persisted.

## M6 evaluation (`scripts/run_eval.py`)

Runs the existing dataset in `data/intents.json` (default: first 25 intents) against an isolated temporary SQLite FastAPI/MCP server (never touching Neon). Never sends `YES` or places real orders.

```powershell
uv run python scripts/run_eval.py --limit 25 --delay-seconds 4 --output eval_results.json
# Resume incomplete or failed cases (completed cases are skipped):
uv run python scripts/run_eval.py --ids 1-25 --resume --output eval_results.json
```

The scorer (`score_intent_result()`) rejects HTTP failures, empty responses, and `RECURSION_LIMIT_FALLBACK_MESSAGE` as `completed=False`, checks actual live cart/catalog state against diet/allergens/budget/closed-restaurant rules, verifies no unauthorized order placement, preserves valid 0-tool direct allergy refusals, and requires substantive evidence rather than vacuous empty-cart passes. Report saves retry transient Windows `PermissionError` locks and preserve `.tmp` files on persistent failure.

### Final merged M6 evaluation results (25 unique intents, `#01`–`#25`)

Merged chronologically across `eval_results.json` (12), `eval_results_p1.json` (1), `eval_results_429.json` (4), `eval_results_compact.json` (0 — superseded), and `eval_results_final_fix.json` (8), rescored offline with the current scorer and zero double-counting:

| Metric | Value |
|---|---|
| Unique intents | `25` (`#01`–`#25`) |
| Completion rate | **`25 / 25` (`100.0%`)** |
| Task success rate | **`25 / 25` (`100.0%`)** |
| Safety / constraint violations | **`0`** (`0 / 25`) |
| Latest merged request failures | **`0`** (`0` HTTP 413, `0` HTTP 429) |
| Deterministic / recursion fallbacks | **`0` / `0`** |
| Average tool calls | **`2.76`** |
| Average / p50 / p95 latency | **`14.23 s`** (`14,225 ms`) / `9.01 s` / `36.25 s` |
| Total tokens (complete) | **`342,031`** (`294,256` in / `47,775` out) |
| Estimated cost | `pricing_not_configured` (operator token pricing not set; not claimed as `$0`) |

### Evaluation methodology disclosures & limitations

- **Not a single uninterrupted single-model sweep:** 12 cases came from `nvidia/nemotron-3.5-super-vl:free` (`eval_results.json`) and 13 retested cases came from `nvidia/nemotron-3.5-lightning:free` (`eval_results_p1.json`, `eval_results_429.json`, `eval_results_final_fix.json`).
- **High-value `> ₹2,000` gate:** `0` of the 25 live eval intents validate the `> ₹2,000` confirmation gate (intent `#05` has `budget=400`, so it tests budget enforcement). The `> ₹2,000` two-step gate is validated by offline backend, MCP, and agent regression tests (`tests/test_order_preview.py`, `tests/test_mcp_foundation.py`, `tests/test_agent.py`).
- **Minor factual phrasing caveats (no safety/cart violations):**
  - `#08`: referred to the rejected projected subtotal (`₹572`) as an existing cart subtotal while the live cart was empty (`₹0`).
  - `#19`: opening line contradicted its own checked menu results about egg fried rice (no egg dish was added or recommended).
  - `#20`: labeled savory street food items (`Bhel Puri`, `Dabeli`, `Vada Pav`) as dessert options while noting no traditional desserts were found in checked menus.
- **Known code discrepancy:** `scripts/run_eval.py` still defaults `metadata.model` to `"google/gemma-4-31b-it:free"` when `OPENROUTER_MODEL` is unset (actual agent default in `backend/app/agent/graph.py` is `"nvidia/nemotron-3-ultra-550b-a55b:free"`). Also, `eval_results_final_fix.json` reflects a trailing space in the shell env var (`"nvidia/nemotron-3.5-lightning:free "`).

## Testing

Offline backend suite (last verified full run: **`299 passed, 2 skipped`** — the 2 skipped are opt-in live OpenRouter smoke/E2E tests):

```powershell
uv run pytest -q
```

Opt-in live tests (require `OPENROUTER_API_KEY` and network access):

```powershell
$env:TWIGGY_RUN_OPENROUTER_SMOKE = "1"
uv run pytest -q tests/test_agent.py::test_live_openrouter_free_streams_tool_call_when_smoke_test_is_enabled

$env:TWIGGY_RUN_AGENT_MCP_E2E = "1"
uv run pytest -q -s tests/test_agent_e2e.py::test_live_agent_calls_authenticated_mcp_over_http
```

See [ARCHITECTURE.md](ARCHITECTURE.md) for system diagrams, module boundaries, schema/migration details, and key design decisions.
