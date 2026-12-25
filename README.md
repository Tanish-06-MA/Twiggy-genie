# Conversational agent (development step)

The authenticated `POST /api/agent/chat` endpoint calls the existing MCP server over
Streamable HTTP. It uses LangChain `ChatOpenAI` with OpenRouter's OpenAI-compatible
`https://openrouter.ai/api/v1` endpoint. Configure these environment variables before
using it:

- `OPENROUTER_API_KEY`: OpenRouter API key.
- `OPENROUTER_MODEL`: model ID; defaults to `google/gemma-4-31b-it:free`.
- `TWIGGY_MCP_URL`: full MCP endpoint URL, for example
  `http://127.0.0.1:8000/mcp` locally or the deployed service's `/mcp` URL.
- `MCP_ALLOWED_HOSTS`: on deployment, include the hostname used by
  `TWIGGY_MCP_URL` so the MCP server's existing host validation accepts the self-call.
- `TWIGGY_AGENT_INPUT_USD_PER_MILLION` and
  `TWIGGY_AGENT_OUTPUT_USD_PER_MILLION`: optional operator-configured prices used only
  for estimated cost. Values are USD per million tokens. If either rate is unset or
  invalid, the trace reports that cost is unavailable instead of using a baked-in price.

The `/api/agent/chat` response includes an evaluation trace with route execution
latency, executed MCP tool names/count, tool errors, and one raw token-usage entry per
LLM response. The trace reads LangChain `AIMessage.usage_metadata` first and falls back
to compatible provider usage metadata. Missing token counts stay `null`; aggregated
counts stay `null` when any LLM response lacks that count. Cost estimates are separate
from raw usage. Task success and semantic guardrail violations must be scored by the
future evaluation harness; this trace does not infer them from assistant text.
The recorded latency starts when the authenticated FastAPI route begins; a client-side
timer can measure full network end-to-end latency separately.

Run a live streaming tool-call smoke test against OpenRouter's free model router after
setting `OPENROUTER_API_KEY`:

```powershell
$env:TWIGGY_RUN_OPENROUTER_SMOKE = "1"
uv run pytest -q tests/test_agent.py::test_live_openrouter_free_streams_tool_call_when_smoke_test_is_enabled
```

The live smoke test is skipped during the normal test suite unless explicitly enabled.
OpenRouter documents that `openrouter/free` filters routes for tool-calling support;
the smoke test checks actual tool-call streaming with your key.

For a real agent-to-MCP HTTP test, set `OPENROUTER_API_KEY`, then run:

```powershell
$env:TWIGGY_RUN_AGENT_MCP_E2E = "1"
uv run pytest -q -s tests/test_agent_e2e.py::test_live_agent_calls_authenticated_mcp_over_http
```

This opt-in test starts a local Uvicorn process using a temporary SQLite database and
seeded test user/restaurant. It sends a real authenticated chat request through FastAPI,
LangGraph, OpenRouter, and the MCP HTTP endpoint. It prints the returned trace. It does not use
or mutate the configured Neon database. The test requires a valid OpenRouter key, a selected
model with tool-calling support, and network access to OpenRouter.

Conversation messages, turn idempotency, rolling summaries, and pending confirmation
references are persisted in PostgreSQL. The model tool allowlist excludes `place_order`;
the application handles placement only after an explicit YES and backend confirmation
validation.
