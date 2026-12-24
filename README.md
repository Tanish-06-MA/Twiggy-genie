# Conversational agent (development step)

The authenticated `POST /api/agent/chat` endpoint calls the existing MCP server over
Streamable HTTP. It uses LangChain `ChatGroq`, whose default Groq endpoint is the
OpenAI-compatible `https://api.groq.com/openai/v1`. Configure these environment variables
before using it:

- `GROQ_API_KEY`: Groq API key.
- `TWIGGY_AGENT_MODEL`: Groq model name to use. Choose a model that supports tool calling.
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
to Groq's `response_metadata.token_usage`. Missing token counts stay `null`; aggregated
counts stay `null` when any LLM response lacks that count. Cost estimates are separate
from raw usage. Task success and semantic guardrail violations must be scored by the
future evaluation harness; this trace does not infer them from assistant text.
The recorded latency starts when the authenticated FastAPI route begins; a client-side
timer can measure full network end-to-end latency separately.

Run a live tool-calling smoke test against the selected Groq model after setting
`GROQ_API_KEY` and `TWIGGY_AGENT_MODEL`:

```powershell
$env:TWIGGY_RUN_GROQ_SMOKE = "1"
uv run pytest -q tests/test_agent.py::test_live_groq_model_can_call_a_tool
```

The live smoke test is skipped during the normal test suite unless explicitly enabled.

For a real agent-to-MCP HTTP test, set `GROQ_API_KEY` and `TWIGGY_AGENT_MODEL`, then run:

```powershell
$env:TWIGGY_RUN_AGENT_MCP_E2E = "1"
uv run pytest -q -s tests/test_agent_e2e.py::test_live_agent_calls_authenticated_mcp_over_http
```

This opt-in test starts a local Uvicorn process using a temporary SQLite database and
seeded test user/restaurant. It sends a real authenticated chat request through FastAPI,
LangGraph, Groq, and the MCP HTTP endpoint. It prints the returned trace. It does not use
or mutate the configured Neon database. The test requires a valid Groq key, a selected
model with tool-calling support, and network access to Groq.

Conversation messages are held in process memory for local development and single-process
testing. They are lost when the process restarts and are not shared between workers or
instances. This endpoint does not expose `place_order`; order placement remains unavailable
to the agent until a later deterministic user-confirmation step is implemented.
