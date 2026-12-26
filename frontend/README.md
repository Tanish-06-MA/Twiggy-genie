# Twiggy Genie Frontend

Local React 19 + Vite + Tailwind CSS v4 web interface for **Twiggy Genie**.

> **Deployment status:** Runs **locally** against the local or Render-deployed FastAPI backend (no production frontend deployment is claimed).

## Features

- Authentication (signup/login with JWT bearer handling) and user profile/preferences modal (`AuthScreen.jsx`, `AccountModal.jsx`).
- AI chat centerpiece (`ChatScreen.jsx`, `ChatMessage.jsx`) with SSE streaming responses and graceful incomplete-stream Markdown rendering (`MessageMarkdown.jsx` using `react-markdown` and `remark-gfm`, safe against raw HTML injection).
- Visible MCP tool execution trace (`ToolExecutionBar.jsx`).
- Live cart panel with item management and order confirmation preview/YES/NO flow (`CartPanel.jsx`).
- Live order status tracking and cancellation card (`OrderStatusCard.jsx`).

## Development

```sh
npm install
npm run dev
```

Vite proxies `/api` requests to `VITE_BACKEND_URL` (defaults to `http://127.0.0.1:8000`).
Copy `.env.example` to `.env` to point at a different backend URL. Environment files other than `.env.example` are ignored by Git.

## Checks

```sh
npm run lint
npm run build
```

`lint` runs `oxlint`; `build` runs `vite build`.
