# Twiggy Genie

Twiggy Genie is an AI-powered food discovery and ordering app built around a single set of backend rules. It pairs a FastAPI commerce API and a remote Streamable HTTP MCP server (`/mcp`) with a React web client and a LangGraph agent powered by OpenRouter.

Users can browse restaurants filtered by their diet and allergens, build individual or shared group carts, preview and explicitly confirm orders, and track simulated delivery progress live. Any MCP-capable assistant can connect to the same `/mcp` endpoint with a per-user bearer token.

- **Web App (Vercel):** https://twiggy-genie-chi-one.vercel.app/
- **Backend API (Render):** https://twiggy-genie-di47.onrender.com
- **MCP Endpoint:** `https://twiggy-genie-di47.onrender.com/mcp`

> **OpenRouter free-tier notice:** Genie currently uses a free-tier OpenRouter API key (`OPENROUTER_API_KEY`) with `nvidia/nemotron-3.5-lightning:free`. The current project key has a stated limit of **50 requests**. This applies to the current project key/tier setup rather than every OpenRouter account. See [API Usage and Limitations](#api-usage-and-limitations) for what happens when the limit is hit and how to swap in a new key.

---

## Features

- **Restaurant discovery and menus** — Search by city (city-level matching; no GPS or delivery coordinates), cuisine or dietary label, rating, price, and availability (`any`, `open`, `closed`). Opening hours are evaluated in `Asia/Kolkata`, and restaurant descriptions are omitted from API and tool responses.
- **Diet and allergen guardrails** — Server-side rules enforce `veg`, `jain`, `eggetarian`, and `nonveg` preferences along with normalized allergen exclusions across search, menus, carts, and checkout.
- **Conversational ordering and cart edits** — Multi-turn chat connected to `/mcp` supports adding dishes, setting exact quantities (including decrementing), swapping dishes within the same restaurant, deleting an entire line item, and clearing the cart.
- **Preview and confirmation gates** — Orders require a short-lived preview and explicit `YES` confirmation before placement. Orders strictly above `₹2,000` require a second explicit confirmation.
- **Order history, Your Usual, and live tracking** — View past orders, revalidate your most frequent order against current prices and restrictions, cancel orders while `placed` or `accepted`, and follow simulated status updates pushed over SSE.
- **Persistent chat history** — Multiple conversations per user stored in PostgreSQL, with rolling summaries for long threads and order-tracking cards restored on reload.
- **Group ordering** — Start a group order at an open restaurant, share an 8-character invite code or `/?group=CODE` link, let friends add dishes under their own dietary rules, and check out as the organizer with live status updates for active members.
- **Voice input and Hinglish** — Browser-native speech input and optional text-to-speech (`en-IN` and `hi-IN`) with automatic sending of finalized transcripts and language mirroring for English, Hindi, and Hinglish.
- **Light and dark themes** — Persisted blue-tinted glassmorphism UI with streaming Markdown, live tool indicators, and a real-time cart panel.

---

## Tech Stack

| Layer | Technologies |
|---|---|
| **Frontend** | React 19, Vite 8, Tailwind CSS 4, `lucide-react`, `react-markdown`, `remark-gfm`, Web Speech API |
| **Backend** | Python 3.12+, FastAPI, Pydantic v2, PyJWT, `pwdlib` (Argon2), `httpx`, Uvicorn |
| **Database** | PostgreSQL (Neon or local), SQLAlchemy 2, Alembic |
| **AI & MCP** | LangGraph, `langchain-openai`, OpenRouter (`nvidia/nemotron-3.5-lightning:free`), official MCP Python SDK (`mcp>=2,<3`) |
| **Hosting** | Vercel (frontend), Render (backend + `/mcp`), Neon (PostgreSQL) |

---

## Prerequisites

- Python `3.12+` and [`uv`](https://docs.astral.sh/uv/)
- PostgreSQL database (local or Neon)
- Node.js `20+` and `npm`
- OpenRouter API key (needed for live chat turns and rolling summaries)

---

## Repository Structure

```text
Twiggy-genie/
├── alembic/                  # Database migrations (20261225_01 through 20261226_04)
├── backend/app/
│   ├── main.py               # FastAPI app, CORS, MCP lifespan and /mcp mount
│   ├── models/               # 14 SQLAlchemy models
│   ├── schemas/              # Pydantic request/response schemas
│   ├── auth/                 # Argon2 auth, JWT, /api/auth/*
│   ├── eval/                 # POST /api/eval/token
│   ├── restaurants/          # /api/restaurants and menu routes
│   ├── carts/                # /api/cart routes
│   ├── orders/               # /api/orders, history, usual, SSE, cancel
│   ├── conversations/        # /api/conversations routes
│   ├── group_orders/         # 16 /api/group-orders routes + member SSE
│   ├── repositories/         # Conversation persistence queries
│   ├── services/             # Shared commerce rules, guardrails, context builder
│   └── agent/                # LangGraph workflow, MCP client, confirmation gate, tracing
├── mcp_server/               # Streamable HTTP MCP server, auth, and tool definitions
├── data/                     # 120 restaurants, 3,000 dishes, 40 sample intents
├── evals/                    # Consolidated M6 evaluation results and notes
├── scripts/run_eval.py       # Isolated SQLite evaluation runner
├── tests/                    # Backend pytest suite and E2E test server
├── frontend/                 # React + Vite web client and unit tests
├── .env.example
├── ARCHITECTURE.md
├── pyproject.toml
└── uv.lock
```

---

## Local Setup

### 1. Clone and install backend dependencies

```powershell
git clone https://github.com/Tanish-06-MA/Twiggy-genie.git
cd Twiggy-genie
uv sync
Copy-Item .env.example .env
```

Edit `.env` with your own `DATABASE_URL`, `JWT_SECRET_KEY`, and `OPENROUTER_API_KEY`. Never commit `.env`.

### 2. Migrate and seed the database

```powershell
uv run alembic upgrade head
uv run python -m backend.app.seed
```

The seed script imports 120 restaurants (`R001`–`R120` across 6 cities) and 3,000 dishes (`D0001`–`D3000`) from `data/` using idempotent PostgreSQL upserts.

### 3. Start the backend and MCP server

`/mcp` is mounted inside the FastAPI app and starts automatically with Uvicorn:

```powershell
uv run uvicorn backend.app.main:app --reload --port 8000
```

- API: `http://127.0.0.1:8000`
- MCP: `http://127.0.0.1:8000/mcp`
- Health checks: `/health` and `/db-health`

### 4. Start the frontend

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`. Set `VITE_API_BASE_URL=http://127.0.0.1:8000` in `frontend/.env.development` (or `frontend/.env`) to talk to your local backend.

---

## Environment Variables

| Variable | Required | Default | Notes |
|---|---|---|---|
| `DATABASE_URL` | Yes | — | PostgreSQL connection URL (Neon or local) |
| `JWT_SECRET_KEY` | Yes | — | Signing secret for 30-minute HS256 JWTs |
| `OPENROUTER_API_KEY` | For live AI | — | OpenRouter API key (currently free tier) |
| `OPENROUTER_MODEL` | No | `nvidia/nemotron-3.5-lightning:free` | Exact OpenRouter model ID (no trailing spaces) |
| `TWIGGY_MCP_URL` | Production | `http://127.0.0.1:8000/mcp` | Set to `https://twiggy-genie-di47.onrender.com/mcp` on Render |
| `MCP_ALLOWED_HOSTS` | Production | Localhost entries | Set to `twiggy-genie-di47.onrender.com` (hostname only) |
| `MCP_ALLOWED_ORIGINS` | No | Empty | Add origins only if connecting browser-based MCP clients (e.g. MCP Inspector) |
| `CORS_ALLOWED_ORIGINS` | Production | `localhost:5173`, `127.0.0.1:5173` | Include `https://twiggy-genie-chi-one.vercel.app` (no trailing slash) |
| `ORDER_STREAM_POLL_SECONDS` | No | `5.0` | SSE polling interval for order status updates |
| `ORDER_STATUS_STEP_SECONDS` | No | `60` | Seconds between simulated order status transitions |
| `TWIGGY_AGENT_INPUT_USD_PER_MILLION` | No | Unset | Optional pricing for trace cost estimates |
| `TWIGGY_AGENT_OUTPUT_USD_PER_MILLION` | No | Unset | Optional pricing for trace cost estimates |

On the frontend, `VITE_API_BASE_URL` configures the backend origin (set to `https://twiggy-genie-di47.onrender.com` for production builds).

---

## API Usage and Limitations

> **Warning — Free-tier OpenRouter API key:** The backend calls OpenRouter (`OPENROUTER_API_KEY`) using `nvidia/nemotron-3.5-lightning:free`, which is currently the only LLM provider in the codebase. The current project key has a stated usage limit of **50 requests**. This is specific to the current project key/tier setup, not a universal OpenRouter guarantee, and provider limits can change.

When the limit is reached:
- Chat endpoints (`/api/agent/chat`, `/api/agent/chat/stream`) can fail or return HTTP `429` until the provider quota resets or the key is replaced.
- Silent SDK retries are disabled (`max_retries=0`), and failed rolling-summary calls back off in memory so they do not keep hitting the API on every turn.
- Non-AI features (browsing restaurants and menus, cart updates, previews, order placement, tracking, cancellation, group orders, and direct `/mcp` calls) continue to work normally.

The backend does **not** rotate API keys automatically. To replace an exhausted key, generate a new key in the OpenRouter dashboard, update `OPENROUTER_API_KEY` in your local `.env` or Render's **Environment** settings, and restart or redeploy the service.

---

## API and MCP Overview

### Getting a token
No hardcoded test accounts are committed. For automated testing or external MCP clients, create a fresh isolated user and JWT with `POST /api/eval/token` (returns HTTP `201` with both `token` and `access_token`):

```bash
curl -X POST https://twiggy-genie-di47.onrender.com/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanuts"],"city":"Bengaluru","budget":500}'
```

For normal usage, call `POST /api/auth/signup`, `POST /api/auth/login`, `GET /api/auth/me`, and `PATCH /api/auth/me`.

### REST endpoint groups
- **Health:** `/`, `/health`, `/db-health`
- **Auth & Eval:** `/api/auth/signup`, `/api/auth/login`, `/api/auth/me` (`GET`/`PATCH`), `/api/eval/token`
- **Catalog:** `/api/restaurants`, `/api/restaurants/{restaurant_id}/menu`
- **Cart:** `/api/cart`, `/api/cart/items`, `/api/cart/items/{dish_id}`
- **Orders:** `/api/orders`, `/api/orders/preview`, `/api/orders/confirm-high-value`, `/api/orders/usual`, `/api/orders/{order_id}`, `/api/orders/{order_id}/stream`, `/api/orders/{order_id}/cancel`
- **Conversations:** `/api/conversations`, `/api/conversations/{conversation_id}` (`GET`/`PATCH`/`DELETE`)
- **Agent:** `/api/agent/chat`, `/api/agent/chat/stream`
- **Group Orders (16 endpoints):** `/api/group-orders`, `/join`, `/{group_id}`, `/items`, `/items/{item_id}`, `/members/{member_user_id}`, `/lock`, `/unlock`, `/cancel`, `/preview`, `/confirm-high-value`, `/place`, `/{group_id}/order`, `/{group_id}/order/stream`

### MCP tools (`/mcp`)
Authenticated via `Authorization: Bearer <token>` over Streamable HTTP. **24 tools** are registered; **14** are exposed to Genie's LLM (`AGENT_TOOL_NAMES`).

| Tool | Bound to Genie | Purpose |
|---|:---:|---|
| `search_restaurants`, `get_menu` | Yes | Diet/allergen-filtered catalog search (`page_size` default `10`) and eligible menus |
| `add_to_cart`, `view_cart` | Yes | Incremental add and server-calculated cart view |
| `update_cart_item` | Yes | Sets exact quantity (`1..99`), including decrementing; rejects `0` |
| `replace_cart_item` | Yes | Swaps a dish for another from the same restaurant |
| `remove_cart_item` | Yes | Deletes the entire line item regardless of quantity |
| `clear_cart` | Yes | Empties the cart and invalidates pending previews |
| `preview_order` | Yes | Creates a 5-minute confirmation (`confirmation_id` hidden from the LLM) |
| `list_order_history`, `get_usual_order` | Yes | Past orders and live-revalidated repeat-order lookup |
| `track_order`, `cancel_order` | Yes | Simulated status lookup and cancellation (while `placed` or `accepted`) |
| `group_order` | Yes | Compact action tool (`create`, `join`, `view`, `add_item`, `lock`, `preview`) |
| `confirm_high_value_order`, `place_order` | **No** | Step-up confirmation (`> ₹2,000`) and atomic placement (server-side / external MCP only) |
| `create_group_order`, `join_group_order`, `get_group_order`, `add_group_item`, `lock_group_order`, `preview_group_order` | **No** | Direct typed group-order tools for external MCP clients |
| `confirm_high_value_group_order`, `place_group_order` | **No** | Organizer-only step-up confirmation (`> ₹2,000`) and atomic group placement |

---

## Deployment

- **Frontend (Vercel):** https://twiggy-genie-chi-one.vercel.app/ — built from `frontend/` with `VITE_API_BASE_URL=https://twiggy-genie-di47.onrender.com`.
- **Backend & MCP (Render):** https://twiggy-genie-di47.onrender.com — serves both REST and `/mcp` from the same FastAPI process.
- **Required Render environment variables:** `DATABASE_URL`, `JWT_SECRET_KEY`, `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`, `TWIGGY_MCP_URL`, `MCP_ALLOWED_HOSTS`, and `CORS_ALLOWED_ORIGINS` (set to `https://twiggy-genie-chi-one.vercel.app`).
- Secrets belong in the Vercel/Render dashboards, never in Git. Run `uv run alembic upgrade head` against Neon when deploying new migrations (`20261226_03` and `20261226_04`).

---

## Testing and Evaluation

`frontend/package.json` defines `dev`, `build`, `lint`, and `preview` (no `npm test` script), so frontend tests run via Node's test runner.

```powershell
# Backend offline suite
uv run pytest -q

# Targeted cart/MCP/agent suite
uv run pytest -q tests/test_e2e_fixes.py tests/test_mcp_foundation.py tests/test_cart_api.py tests/test_agent.py

# Frontend unit tests
node --test frontend/src/lib/profileApi.test.js frontend/src/lib/conversations.test.js frontend/src/lib/speech.test.js frontend/src/lib/orderTracking.test.js frontend/src/lib/groupOrders.test.js frontend/src/lib/theme.test.js

# Frontend lint and build
npm --prefix frontend run lint
npm --prefix frontend run build
```

Recorded local verification results (not rerun for this documentation edit):

| Check | Result |
|---|---|
| Backend offline suite (`uv run pytest -q`) | `407 passed, 2 skipped, 816 warnings` (2 opt-in live OpenRouter tests skipped; `datetime.utcnow()` deprecations) |
| Targeted cart/MCP/agent run | `152 passed, 1 skipped, 202 warnings` |
| Frontend unit tests (`node --test ...`) | `25 passed, 0 failed` |
| Oxlint (`npm --prefix frontend run lint`) | `0 warnings, 0 errors` |
| Vite build (`npm --prefix frontend run build`) | Succeeded (non-blocking `> 500 kB` chunk warning) |

### M6 Evaluation (`scripts/run_eval.py`)

Runs intents from `data/intents.json` against an isolated temporary SQLite server (never touches Neon, never sends `YES`, never places real orders):

```powershell
uv run python scripts/run_eval.py --ids 1-25 --delay-seconds 5 --output evals/fresh-run.json
uv run python scripts/run_eval.py --ids 1-25 --delay-seconds 5 --output evals/fresh-run.json --resume
```

Consolidated historical results across 25 unique intents ([evals/m6-results.json](evals/m6-results.json), [evals/README.md](evals/README.md)):

| Metric | Value |
|---|---:|
| Unique intents | `25` (`#01`–`#25`) |
| Task success | `25/25` (`100%`) |
| Constraint violations | `0` |
| Average tool calls | `2.76` |
| Latency (avg / p50 / p95) | `14.23 s` / `9.01 s` / `36.25 s` |
| Total tokens | `342,031` (`294,256` in / `47,775` out) |
| Estimated cost | `pricing_not_configured` (not `$0`) |

These metrics combine one passing record per intent ID from multiple historical batches across two free OpenRouter models (initially `nvidia/nemotron-3.5-super-vl:free`, primarily `nvidia/nemotron-3.5-lightning:free`), not a single uninterrupted run. The `> ₹2,000` confirmation gate is verified by offline regression tests rather than the 25 live eval intents.

---

## Known Limitations

- **OpenRouter quota:** Free-tier key limit (`50` requests on the current project key) can interrupt chat turns until quota resets or the key is rotated.
- **City-only location & unwired ETA:** User profiles store `city`, not street addresses or coordinates. `backend/app/services/eta.py` exists as a standalone Haversine helper but is not wired into the API or MCP tools.
- **Simulated fulfillment:** Order status transitions advance by elapsed clock time (`60s` per step by default), with no live courier feed or payment integration.
- **Browser-dependent voice / Hinglish:** Voice relies on Web Speech APIs (best in Chrome/Edge); `hi-IN` typically outputs Devanagari rather than Romanized Hinglish.
- **No dish-name search filter:** `search_restaurants` filters by city, cuisine/diet, rating, price, and availability, so dish-level searches may scan up to `3` eligible menus per turn.
- **Per-process summary cooldown:** Rolling-summary failure backoff is stored in memory per worker process.
- **Minor config drift:** `.env.example` (`nvidia/nemotron-3-ultra-550b-a55b:free`) and `scripts/run_eval.py` (`google/gemma-4-31b-it:free`) still list older fallback model strings than `backend/app/agent/graph.py` (`nvidia/nemotron-3.5-lightning:free`). `frontend/README.md` also still describes a `VITE_BACKEND_URL` dev proxy that is not present in `frontend/vite.config.js`.
- **No weather/time-based meal suggestions:** Only a time-of-day greeting is displayed in the UI.

---

## Documentation

- [ARCHITECTURE.md](ARCHITECTURE.md) — System diagrams, database schema, agent/MCP lifecycles, concurrency, SSE, group orders, security, and failure handling
- [evals/README.md](evals/README.md) — M6 evaluation methodology and reproduction steps
- [evals/m6-results.json](evals/m6-results.json) — Consolidated 25-intent dataset
- [data/README.md](data/README.md) — Restaurant, dish, and intent dataset reference
