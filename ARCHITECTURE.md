# Twiggy Genie — Architecture

## 1. System Overview

Twiggy Genie is a conversational AI food-ordering application built using React, FastAPI, LangGraph, MCP, and PostgreSQL.

The system uses an AI agent to understand user requests and coordinate application operations through MCP tools. Actual business logic, validation, and data persistence remain in the backend.

The architecture separates conversational reasoning from application execution, ensuring that important operations such as cart updates and order placement are controlled by deterministic backend services.

## 2. High-Level Architecture

```mermaid
flowchart TB
    U([User]) --> FE[React Frontend]

    FE -->|REST API| BE[FastAPI Backend]

    BE --> AUTH[Authentication]
    BE --> CHAT[Chat Orchestrator]
    BE --> SVC[Application Services]

    CHAT --> LG[LangGraph Agent]
    LG <-->|LLM Requests| OR[OpenRouter]
    LG <-->|Tool Calls| MCP[MCP Client]

    MCP <-->|Streamable HTTP| MS[MCP Server]
    MS --> TOOLS[Allowlisted Tools]

    TOOLS --> SVC

    SVC --> DB[(PostgreSQL)]

    SVC --> REST[Restaurant Services]
    SVC --> CART[Cart Services]
    SVC --> ORDER[Order Services]
    SVC --> GROUP[Group Order Services]
```

## 3. Core Components

| Component | Responsibility |
|---|---|
| React Frontend | Chat interface, authentication, cart, orders, and user interaction |
| FastAPI Backend | API routing, authentication, orchestration, and application logic |
| LangGraph Agent | Intent understanding, reasoning, and tool selection |
| OpenRouter | LLM inference |
| MCP Client | Connects the agent to MCP tools |
| MCP Server | Exposes controlled backend capabilities |
| Service Layer | Implements business rules and database operations |
| PostgreSQL | Persistent application data |
 
### Architectural Boundaries

- The frontend handles presentation and user interaction.
- The agent understands user intent and selects tools.
- MCP provides a standardized interface for tool execution.
- Backend services enforce business rules.
- PostgreSQL stores persistent application state.

The LLM is not trusted to calculate authoritative totals, modify database records directly, or independently authorize orders.

## 4. Request and Agent Execution Flow

A conversational request passes through the backend before reaching the agent.

```mermaid
sequenceDiagram
    actor User
    participant FE as React Frontend
    participant API as FastAPI
    participant Agent as LangGraph Agent
    participant LLM as OpenRouter
    participant MCP as MCP Server
    participant Service as Backend Services
    participant DB as PostgreSQL

    User->>FE: Send message
    FE->>API: Authenticated chat request
    API->>DB: Load conversation and relevant state
    DB-->>API: Context and application state

    API->>Agent: Process user request
    Agent->>LLM: Understand intent

    alt Tool required
        LLM-->>Agent: Tool selection
        Agent->>MCP: Invoke tool
        MCP->>Service: Execute operation
        Service->>DB: Read or update data
        DB-->>Service: Operation result
        Service-->>MCP: Tool result
        MCP-->>Agent: Return result
        Agent->>LLM: Generate final response
        LLM-->>Agent: Response
    else No tool required
        LLM-->>Agent: Direct response
    end

    Agent-->>API: Final response
    API->>DB: Persist conversation
    API-->>FE: Return response
    FE-->>User: Display response
```

The agent can execute multiple tool calls when required. Tool execution is bounded by configured limits and response payload constraints.

## 5. MCP Tool Architecture

Twiggy Genie uses the official MCP SDK with Streamable HTTP transport.

The MCP server exposes backend capabilities through registered tools.

- **24 tools** are registered.
- **14 tools** are exposed to the agent through an allowlist.
- **10 tools** remain excluded from the agent-facing tool set, including sensitive confirmation/placement operations and direct group-order management operations.

The separation ensures that the agent only receives the operations it is intended to use.

```mermaid
flowchart LR
    A[LangGraph Agent] --> B[MCP Client]
    B -->|HTTP /mcp| C[MCP Server]
    C --> D{Tool Allowlist}
    D -->|Allowed| E[Tool Handler]
    D -->|Not Allowed| F[Reject / Unavailable]
    E --> G[Application Service]
    G --> H[(PostgreSQL)]
```

MCP host restrictions and application authentication are handled through backend configuration and service-level validation.

## 6. Database Architecture

PostgreSQL is the persistent storage layer. SQLAlchemy 2 handles ORM operations, while Alembic manages schema migrations.

The main data domains include:

- Users and profiles.
- Conversations and messages.
- Conversation summaries.
- Cart items.
- Orders and order items.
- Group orders, participants, and group items.

### Conceptual Entity Relationships

```mermaid
erDiagram
    USERS ||--|| USER_PROFILES : has
    USERS ||--o{ CONVERSATIONS : owns
    CONVERSATIONS ||--o{ MESSAGES : contains
    USERS ||--o{ CART_ITEMS : owns
    USERS ||--o{ ORDERS : places
    ORDERS ||--o{ ORDER_ITEMS : contains
    USERS ||--o{ GROUP_ORDERS : creates
    GROUP_ORDERS ||--o{ GROUP_ORDER_PARTICIPANTS : contains
    GROUP_ORDERS ||--o{ GROUP_ORDER_ITEMS : contains
```

This is a conceptual overview; the actual SQLAlchemy models and Alembic migrations define the authoritative schema.

Database operations are performed through backend services with appropriate transaction handling, ownership checks, and locking where required.

## 7. Cart and Order Workflow

Cart operations and order placement are handled by backend services rather than directly by the LLM.

### Cart Operation Semantics

| Operation | Behavior |
|---|---|
| `add_to_cart` | Adds an item or increments its quantity |
| `update_cart_item` | Sets the exact quantity, including decrementing |
| `remove_cart_item` | Deletes the complete dish line |
| `clear_cart` | Empties the cart |

### Order Placement

1. User adds items to the cart.
2. Backend maintains cart state and calculates totals.
3. An order preview is generated.
4. User explicitly confirms the order.
5. Orders above ₹2,000 require an additional confirmation.
6. Backend validates the pending confirmation.
7. Order and order items are persisted transactionally.

```mermaid
flowchart TD
    A[Cart Operations] --> B[Calculate Cart Total]
    B --> C[Generate Order Preview]
    C --> D{Confirmation Received?}

    D -->|No| E[Wait for User]
    E --> C

    D -->|Yes| F{Total Above ₹2,000?}

    F -->|Yes| G[Request Second Confirmation]
    G --> H{Valid Confirmation?}
    H -->|No| E
    H -->|Yes| I[Backend Validation]

    F -->|No| I

    I --> J[Transactional Order Placement]
    J --> K[(PostgreSQL)]
    K --> L[Return Order Details]
```

Confirmation validation and order placement are protected backend operations.

## 8. Conversation Management

Twiggy Genie maintains persistent conversation history to support multi-turn interactions.

The agent context can include:

- Recent conversation messages.
- Compact summaries of older conversation history.
- Relevant user profile information.
- Current cart and order state retrieved from the database.

Conversation memory and application state are treated separately.

For example, conversation history helps resolve a request such as "make it two", while the database provides the actual current cart quantity.

This prevents outdated conversational information from becoming the authority for live commerce operations.

## 9. Group Ordering

Group ordering allows multiple participants to contribute to a shared order.

The backend manages:

- Group creation.
- Joining through an eight-character code.
- Participant management.
- Item contributions.
- Group locking.
- Order preview and confirmation workflow.

Group-order state and participant operations are managed independently from an individual user's normal cart.

## 10. Order Tracking

Order history and tracking are handled through authenticated backend endpoints.

The tracking feature uses Server-Sent Events (SSE) to stream order-status updates to the frontend.

The current fulfillment lifecycle is simulated; it is not connected to a real delivery-partner GPS system.

```mermaid
flowchart LR
    A[Order Created] --> B[Backend Tracking]
    B --> C[SSE Event Stream]
    C --> D[React Frontend]
    D --> E[Updated Tracking UI]
```

## 11. Security and Reliability

The architecture applies security and reliability controls across its major layers.

- **Authentication:** JWT-based authentication with Argon2 password hashing.
- **Authorization:** Backend resolves users from authenticated claims and validates resource ownership.
- **Tool access:** Only allowlisted MCP tools are exposed to the agent.
- **Confirmation safety:** Sensitive order operations require backend-validated confirmation.
- **Database consistency:** Transactions and row locking protect important concurrent operations.
- **Idempotency:** Relevant operations include protections against duplicate execution.
- **Agent reliability:** Tool-call limits, payload constraints, and execution controls prevent unbounded agent workflows.
- **Configuration security:** API keys, database credentials, and signing secrets are provided through environment variables.

## 12. Deployment Architecture

The application uses separate frontend and backend deployments.

| Component | Deployment |
|---|---|
| Frontend | Vercel |
| Backend and MCP | Render |
| Database | PostgreSQL |
| LLM provider | OpenRouter |

```mermaid
flowchart TB
    GH[GitHub - main branch]

    GH --> V[Vercel]
    GH --> R[Render]

    V --> FE[React Frontend]
    FE -->|HTTPS API Requests| R

    R --> BE[FastAPI Backend]
    BE --> MCP[MCP Endpoint]
    BE --> DB[(PostgreSQL)]
    BE --> OR[OpenRouter]
```

The frontend communicates with the deployed backend over HTTPS. Backend and frontend configuration is maintained through their respective deployment environment settings.

---

**Design Principle:** Twiggy Genie separates AI reasoning from business execution. The agent understands what the user wants, MCP provides controlled access to application capabilities, backend services enforce business rules, and PostgreSQL remains the source of truth.