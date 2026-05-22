# ToolForge — Comprehensive Build Plan

> Step-by-step build plan with verification gates. Built bottom-up.
> Stack: CrewAI + Composio + Snowflake + an LLM, with a FastAPI + SSE backend and a
> React/Vite frontend that visualizes execution in real time. Past git history ignored.
> Companion docs: `overview.md` (plain picture), `architecture-review.md` (deep feature review).
> Date: 2026-05-21.

---

## 0. What you are building

ToolForge is an agent that **builds its own tools on demand and remembers them**. A
request comes in; if a matching tool already exists it runs it; if not, it builds one,
tests it, saves it, and runs it. The registry of built tools lives in Snowflake.

**ToolForge is Composio-first.** This is the single most important design rule and the
reason for this revision. Anything that touches an outside service — email, GitHub,
calendars, Slack, Sheets — is reached **through Composio**, never through hand-written
API or protocol code. ToolForge uses Composio to (1) detect which integrations the user
has connected, (2) discover the right Composio tools for a request, and (3) execute
those tools with Composio handling all authentication. ToolForge **never** generates
code that imports `imaplib`, `requests`, `smtplib`, or any API client, and **never**
asks the user for a password or API key — that is exactly what Composio exists to
prevent.

A ToolForge "tool" is therefore one of two things:

- **A Composio plan** (the common case) — a saved, ordered list of Composio tool calls
  (`{toolkit, action, arg_mapping}` steps). The registry caches the *plan* so a repeat
  request skips re-discovery. Execution replays the plan through a Composio session.
- **A code tool** (the narrow exception) — a small piece of **pure-logic Python** that
  touches **no external service and no credentials**: maths, parsing, format conversion,
  date arithmetic. If a request needs a network call, it is not a code tool — it is a
  Composio plan, or it fails.

The primary surface is **not a CLI** — it is a **web frontend that makes the run
transparent**. As a request flows through the system you see, live: which route the
Planner chose, every agent step, every LLM call, the Composio tool calls (search,
schema, execute), the validation runs, the repair loop, and the Snowflake registry
search with its similarity scores. The CLI is a small dev runner used to drive the
engine.

Two layers, kept separate:

- **Engine** (`src/toolforge/`) — the CrewAI Flow, agents, registry, Composio layer.
  Runs headless. Knows nothing about HTTP or React.
- **Surface** — a FastAPI backend that runs the engine and streams its events over SSE,
  and a React/Vite single-page app that renders them.

The bridge between the two is an **event stream**: every layer publishes structured
events, the backend forwards them, the frontend draws them.

Read `overview.md` first for the plain picture and the connection diagram. This document
is the build instructions.

---

## 1. Technology stack

| Technology | Role | Package / service |
|---|---|---|
| **Python 3.11+** | Engine language | — (3.11+ required for modern type syntax used by CrewAI Flows) |
| **CrewAI** | Agents + Flow orchestration + **event bus** | `crewai` |
| **Composio** | Integration discovery, credential handling, tool execution — via **sessions + meta tools** | `composio`, `composio_crewai` |
| **Snowflake** | Tool registry — storage + semantic search | `snowflake-connector-python` |
| **LLM provider (OpenAI)** | Reasoning for the agents **and** text embeddings for the registry | `openai` — chat model via CrewAI's `LLM`, plus `text-embedding-3-small` for embeddings |
| **Pydantic** | Typed data contracts between steps | `pydantic` (ships with CrewAI) |
| **FastAPI** | Backend API that runs the engine | `fastapi`, `uvicorn[standard]` |
| **SSE** | Live event stream backend → browser | `sse-starlette` |
| **React + Vite + TypeScript** | Frontend single-page app | `react`, `react-dom`, `vite`, `typescript` (in `frontend/`) |
| **pytest** | Engine + API tests | `pytest` |

The frontend has its own dependency tree in `frontend/package.json`; it is not a Python
package.

---

## 2. Prerequisites — do this before writing any code

You cannot build past Phase 0 without these. Gather them first.

### Accounts and keys

| Need | Where | Notes |
|---|---|---|
| Snowflake account | Snowflake | Any account works, **including a free trial account**. Embeddings are generated in Python, so Snowflake Cortex is **not** required. ToolForge uses only the `VECTOR` type and `VECTOR_COSINE_SIMILARITY` — both core SQL, available on trial |
| Composio API key | dashboard.composio.dev → Settings → API Keys | — |
| At least one Composio connected account | Composio dashboard | Connect a real account (e.g. Gmail, GitHub) so the Planner has a real integration to detect and route to. **Without a connected account, every external-service request will route to "needs connection".** |
| LLM API key | e.g. OpenAI | Powers the agents |

### Local tools

- Python 3.11 or newer
- A Python dependency manager (`uv` recommended, or `pip` + virtualenv)
- **Node.js 20+ and npm** — for the frontend (Phase 11)
- Git

### Verification gate — you may start Phase 0 when:

- [ ] You can log into Snowflake and run `SELECT VECTOR_COSINE_SIMILARITY([1,2,3]::VECTOR(FLOAT,3), [1,2,3]::VECTOR(FLOAT,3));` and get `1` — confirms the `VECTOR` type and vector search work on your account (no Cortex needed)
- [ ] You have the Composio API key and can see ≥1 connected account in the dashboard
- [ ] You have an LLM API key
- [ ] `python --version` reports 3.11+
- [ ] `node --version` reports 20+

---

## 3. Key technical facts that shape the build

These come straight from the scraped docs. They are constraints — design around them.

### Composio — the integration model (read this first)

This section is the heart of the revision. Build the Composio layer exactly as
described; do not fall back to lower-level shortcuts.

- **A session is the entry point.** `composio.create(user_id=...)` returns a **session**
  scoped to one user — it ties together that user's connected accounts, tool access,
  auth, and execution state. Use the configured `COMPOSIO_USER_ID`. Source:
  `docs/how-composio-works.md`.
- **Use sessions + meta tools — not the low-level interface.** Composio offers two
  modes: **sessions** (the agent gets *meta tools* and discovers/executes app tools at
  runtime) and **direct execution** (`composio.tools.get()` / `composio.tools.execute()`,
  you pick everything upfront). Every Composio doc carries an explicit instruction:
  **"Do NOT generate `composio.tools.get()`, `composio.tools.execute()`, or
  `composio.provider.handle_tool_calls()` … a supported but NOT recommended low-level
  interface."** ToolForge uses **sessions + meta tools** throughout. Source:
  `docs/sessions-vs-direct-execution.md`, `docs/tools-direct/executing-tools.md` (AI
  code-generator banner).
- **The meta tools** a session exposes (Source: `docs/tools-and-toolkits.md`):
  - `COMPOSIO_SEARCH_TOOLS` — discover relevant tools across 500+ apps. Returns matching
    tool slugs **with schemas**, **per-toolkit connection status**, a
    **`recommended_plan_steps`** list, and **`known_pitfalls`**. Accepts *multiple*
    queries — "split independent app/API actions into separate queries" — so a
    multi-step request (fetch emails *and* create a doc) is first-class. Read-only.
    Source: `reference/meta-tools/search_tools.md`.
  - `COMPOSIO_GET_TOOL_SCHEMAS` — full input schema for specific tools.
  - `COMPOSIO_MANAGE_CONNECTIONS` — OAuth / API-key auth flows.
  - `COMPOSIO_MULTI_EXECUTE_TOOL` — execute up to 50 tools (parallel/sequential).
  - `COMPOSIO_REMOTE_WORKBENCH` — a persistent Python sandbox for multi-step logic, bulk
    operations, and data transforms; has `run_composio_tool`, `invoke_llm`,
    `upload_local_file`, `web_search` helpers. Source: `docs/workbench.md`.
- **Detecting connected integrations — and pinning them into the session.** Root cause,
  verified on `composio` 1.0.0-rc2: a bare `composio.create(user_id=...)` does **not**
  auto-attach a user's existing connected accounts. `session.toolkits()` and the meta
  tools (`COMPOSIO_SEARCH_TOOLS` connection status) then report every toolkit as not
  connected. A connection is surfaced — and executable — only when it is **pinned at
  create() time** via `connected_accounts=`. Therefore `get_session()` first lists the
  user's ACTIVE accounts and pins them. The authoritative source for "what has this
  user connected" is `composio.connected_accounts.list()`, filtered by `user_id` and
  `status == "ACTIVE"` — that is the `connected_accounts` namespace (auth/connection
  state), **not** the discouraged low-level `composio.tools` execution interface.
  `connected_toolkits()` reads that same source. With the accounts pinned,
  `session.toolkits()` and the meta-tool connection status both become reliable.
  Source: `docs/configuring-sessions.md` (Account selection), `docs/importing-existing-connections.md`.
- **CrewAI provider.** `Composio(provider=CrewAIProvider())` then `session.tools()`
  returns the meta tools as ready-to-use CrewAI `BaseTool`s. An `Agent(tools=session.tools())`
  can search, inspect, authenticate, and execute — CrewAI runs the tool-call loop.
  Source: `docs/providers/crewai.md`.
- **Composio handles all auth.** Tools execute with the user's connected credentials.
  Generated code must **never** contain or request a credential. Source:
  `docs/tools-and-toolkits.md` (Authentication).
- **Workbench limits.** 3-minute hard execution cap per call; available only in
  sessions, not direct execution; not billed today but will be metered later. Source:
  `docs/workbench.md`, `reference/meta-tools/remote_workbench.md`.
- **Execution detail for the frontend.** Composio meta-tools invoked by an agent surface
  through CrewAI's `ToolUsage*` events (see the CrewAI section). For session methods
  ToolForge calls directly (`session.toolkits()`), wrap them and emit custom events.
  Never put injected credentials in an event. Source:
  `docs/tools-direct/modify-tool-behavior/*`.

**How this maps to ToolForge's two tool types:**

- **Composio plan** — built by a CrewAI agent holding `session.tools()`. The agent calls
  `COMPOSIO_SEARCH_TOOLS` (and `GET_TOOL_SCHEMAS`) to converge on the action(s) that
  satisfy the request, then returns the **plan** (the ordered `{toolkit, action,
  arg_mapping}` steps). Discovery is **read-only** — the plan is assembled from search
  results, so building a tool never fires a real action. Real execution happens later,
  gated (Phase 6).
- **Code tool** — pure-logic Python only. The Code Builder is constrained to the standard
  library, no network, no credentials. The Validator rejects any code that imports a
  network/auth library — that rejection is the signal the request should have been a
  Composio plan.

### Snowflake

- **VECTOR type:** `VECTOR(FLOAT, <dimension>)`. Dimension must match the embedding model
  — ToolForge uses **1536**. Source: `sql-reference/data-types-vector.md`.
- **Embeddings are generated in Python, NOT in Snowflake.** Snowflake's Cortex embedding
  functions (`AI_EMBED` / `EMBED_TEXT_768`) are **blocked on trial accounts** — confirmed
  by an explicit "not available for trial accounts" error. ToolForge instead calls OpenAI
  `text-embedding-3-small` (default output **1536** dimensions), then writes the
  resulting vector into the `VECTOR(FLOAT, 1536)` column. The model and the dimension
  (1536) must stay consistent across the table and every query. The live Snowflake table
  was confirmed at `VECTOR(FLOAT, 1536)`.
- **Search function:** `VECTOR_COSINE_SIMILARITY(v1, v2)` returns a FLOAT in `[-1, 1]`;
  `1` = identical. Query pattern: `ORDER BY similarity DESC LIMIT k`. This is a **core
  vector function, not a Cortex AI function — it works on trial accounts.** Source:
  `sql-reference/functions/vector_cosine_similarity.md`.
- **CRITICAL — no server-side binding for VECTOR columns.** When writing an embedding
  from the Python connector you **cannot** pass the vector as a bind parameter. The
  vector must be cast inside the SQL text itself (as an array cast to VECTOR). Plan the
  `save_tool` write accordingly. Source: `sql-reference/data-types-vector.md` (Limitations).
- VECTOR is **not** supported by Snowpipe, Iceberg tables, or as a clustering key —
  irrelevant here, but don't try to use them with the registry.
- **Query ID for surfacing.** After `cursor.execute(...)`, the connector exposes
  `cursor.sfqid` — the Snowflake query ID. Registry events carry it (plus the row count
  and similarity scores) so the frontend can show the real search and ranking. Never put
  connection secrets in an event.

### CrewAI

- Use a **Flow** (`@start`, `@router`, `@listen`), not a flat `Crew` — the system needs a
  branch and a loop. Source: `concepts/flows.md`.
- **Structured state:** subclass `Flow[YourPydanticModel]` so all steps share one typed
  object. Source: `concepts/flows.md`.
- **Agents use Composio tools natively.** `Agent(tools=session.tools(), ...)` — CrewAI
  drives the tool-call loop, so a Composio-armed agent searches and executes Composio
  tools on its own. Source: `docs/providers/crewai.md` (Composio docs).
- **Task guardrails** (`guardrail`, `guardrail_max_retries`) give an automatic
  validate-and-retry loop inside a single agent task. Source: `concepts/tasks.md`.
- Agents return typed output via `response_format` / `output_pydantic`. Source:
  `concepts/tasks.md`.

### Making execution visible — the frontend's data source

The frontend renders an **event stream**, and CrewAI already produces most of it.

- **CrewAI event bus.** CrewAI emits events across the entire run on a singleton bus
  (`CrewAIEventsBus`). Subscribe by subclassing `BaseEventListener`
  (`from crewai.events import BaseEventListener`), implementing
  `setup_listeners(self, crewai_event_bus)`, and registering `@crewai_event_bus.on(Event)`
  handlers. **The listener instance must be created at import time** — if it is garbage
  collected it silently stops receiving events. Source: `concepts/event-listener.md`.
- **Events that matter here** (all from `concepts/event-listener.md`):
  - `FlowStartedEvent` / `FlowFinishedEvent` — run boundaries.
  - `MethodExecutionStartedEvent` / `MethodExecutionFinishedEvent` /
    `MethodExecutionFailedEvent` — **one pair per Flow method**; these drive the flow
    graph (each `@start` / `@listen` / `@router` lighting up).
  - `AgentExecutionStartedEvent` / `...CompletedEvent` / `...ErrorEvent` — the agents.
  - `ToolUsageStartedEvent` / `...FinishedEvent` / `...ErrorEvent` — every tool call,
    **including the Composio meta-tools** (`COMPOSIO_SEARCH_TOOLS`, etc.) when an agent
    invokes them. This is how the frontend shows Composio discovery and execution.
  - `LLMCallStartedEvent` / `...CompletedEvent` / `...FailedEvent`, plus
    `LLMStreamChunkEvent` (token-by-token streaming) — the actual thinking.
  - `LLMGuardrailStartedEvent` / `...CompletedEvent` / `...FailedEvent` — the Code
    Builder's compile-check repair loop made visible.
- **Execution hooks are for control, not just viewing.** `before_tool_call` /
  `after_tool_call` / `before_llm_call` / `after_llm_call`
  (`from crewai.hooks import ...`) can block or modify a call. ToolForge does **not** need
  them for visualization — the event bus is read-only and sufficient. They are noted here
  as the correct place to add a human approval gate later. Source:
  `learn/execution-hooks.md`.
- **The bus is global.** One singleton bus serves the whole process, so events from
  concurrent runs would interleave. Attribute each event to its run with a `contextvar`
  set when the Flow starts; the listener stamps every event with the current `run_id`.
  v1 may simply serve **one run at a time** and treat that as a known limitation.
- **Emitting must never change behavior.** If no run is open or no listener is attached,
  emitting an event is a silent no-op. The engine must run identically headless (e.g. in
  pytest) with nothing subscribed.

---

## 4. Project structure

```
tool_forge/
├── pyproject.toml          # engine + backend dependencies + project metadata
├── .env.example            # every required env var, no real values
├── README.md
├── src/toolforge/          # THE ENGINE — headless, no HTTP, no React
│   ├── config.py           # load + validate env at startup, fail fast
│   ├── state.py            # Pydantic contracts shared by all steps
│   ├── naming.py           # tool-name normalization (registry keys)
│   ├── events.py           # ToolForgeEvent model + per-run event hub (queues)
│   ├── observability.py    # CrewAI event-bus listener → event hub
│   ├── registry/           # Snowflake tool registry
│   ├── composio_layer/     # Composio session, connected-toolkit detection
│   │   ├── client.py       #   build Composio(CrewAIProvider) + session
│   │   ├── connected.py    #   session.toolkits() → connected integrations
│   │   └── __init__.py
│   ├── agents/             # planner, decomposer, composio_agent, code_builder, validator
│   ├── sandbox/            # code-tool validation sandbox (Composio Workbench)
│   ├── executor.py         # runs a tool for real against the request (Phase 6)
│   ├── interaction.py      # user-facing prompts: reuse pick, save confirm (Phase 8)
│   ├── flow.py             # the orchestration graph
│   ├── cli.py              # `python -m toolforge` dev runner
│   └── __main__.py         # enables `python -m toolforge`
├── server/                 # FastAPI BACKEND — runs the engine, streams events
│   ├── app.py              # routes: POST /run, GET /events/{id}, GET /registry
│   └── runner.py           # launches the Flow in the background, sets run_id
├── frontend/               # React + Vite FRONTEND — renders the event stream
│   ├── index.html
│   ├── package.json
│   ├── vite.config.ts
│   └── src/
│       ├── main.tsx
│       ├── App.tsx
│       ├── hooks/useEventStream.ts     # wraps EventSource (SSE)
│       ├── components/RequestBar.tsx   # submit a request
│       ├── components/FlowGraph.tsx    # nodes light up per Flow event
│       ├── components/EventTimeline.tsx# live agent/tool/LLM/registry log
│       ├── components/RegistryPanel.tsx# Snowflake tools + search scores
│       └── styles/tokens.css           # design tokens
├── scripts/
│   └── check_snowflake.py  # read-only inspection of the Snowflake registry
└── tests/                  # mirrors src/ + server/, one module per component
```

Principle: many small files, one responsibility each. The **engine never imports FastAPI
or anything web**. The backend imports the engine; the frontend talks to the backend
only over HTTP/SSE. **No layer hand-rolls an API client** — outside services are reached
only through the Composio session.

---

## 5. Build phases

Twelve phases. Each phase has a **verification gate** — do not start the next phase
until every box is checked. Phases 1, 2, 3 are independent of each other and can be
built in any order (or in parallel) once Phase 0 is done.

Write the test for each component **before** the component (test-driven).

> **Implementation status (2026-05-22).** Phases 0–8 are built and verified against this
> revision (Composio sessions + meta tools, the four agents, the Flow, real execution,
> request decomposition, interactive reuse & opt-in save with generalized tools).
> Phase 9 (observability) is the current phase. Phases 10–11 (backend, frontend) are not
> yet started.

---

### Phase 0 — Environment & scaffold

**Goal:** a runnable, empty project that knows its own configuration.

**Steps:**

1. Initialize the repo and the project structure from Section 4 (engine, `server/`,
   `frontend/`, `scripts/`).
2. Set up the Python dependency manager; add the engine + backend packages from Section 1;
   commit the lockfile. Do **not** scaffold `frontend/` yet — that is Phase 11.
3. Write `.env.example` listing every variable: the OpenAI API key (used for **both** the
   agent LLM and embeddings), `COMPOSIO_API_KEY`, `COMPOSIO_USER_ID`, the six Snowflake
   variables (user, password, account, database, schema, warehouse), the
   `ALLOW_COMPOSIO_EXECUTION` flag, and the backend settings `TOOLFORGE_API_HOST` /
   `TOOLFORGE_API_PORT`.
4. Write `config.py`: read the `.env`, and on startup **assert every required variable is
   present**, raising a clear error naming any that are missing.
5. Write `state.py` with the Pydantic models from Phase 5's data contracts (see below) —
   even as empty stubs, so other phases can import them.

**Verification gate — proceed when:**

- [ ] `pip install` / `uv sync` completes with no errors
- [ ] Running the app with a deliberately missing env var fails **immediately** with a
      message naming that variable
- [ ] Running it with all variables present starts cleanly
- [ ] All Pydantic models in `state.py` import without error

---

### Phase 1 — Snowflake tool registry

**Goal:** a working registry that can save a tool, load it by name, and find tools by
meaning (semantic search).

**The `tools` table** (fields):

| Field | Type | Purpose |
|---|---|---|
| `name` | STRING (primary key) | Unique tool name |
| `description` | STRING | Human/searchable description |
| `tool_type` | STRING | `composio` or `code` |
| `plan` | VARIANT | For composio tools: the ordered list of `{toolkit, action, arg_mapping, purpose}` steps |
| `code` | STRING | For code tools: the pure-logic Python source |
| `args_schema` | VARIANT | The tool's input schema |
| `embedding` | VECTOR(FLOAT, 1536) | Embedding of name + description |
| `usage_count` | INT | Times reused |
| `created_at` | TIMESTAMP | Creation time |

**Steps:**

1. Write `schema.sql` creating the `tools` table above. Run it once against Snowflake.
2. Write the connection module — opens a Snowflake connection from `config.py` values,
   used by every registry function.
3. Write `save_tool(...)`: insert/merge a tool. Compute the embedding **in Python**
   (OpenAI `text-embedding-3-small`, 1536 dims) from the name + description, then
   build the INSERT so the vector appears in the SQL text as a list cast —
   `[...]::VECTOR(FLOAT, 1536)`. Remember the binding caveat (Section 3): the vector
   cannot be a bind parameter, it must be inlined into the SQL string.
4. Write `load_tool(name)`: fetch one tool's full record by exact name.
5. Write `search_tool(query, k=5)`: embed the query **in Python** (same model and
   dimensions), inline the query vector into the SQL as a `[...]::VECTOR(FLOAT, 1536)`
   cast, rank rows by `VECTOR_COSINE_SIMILARITY` descending, return the top `k` with
   their scores.
6. Define a `SIMILARITY_THRESHOLD` constant in `config.py` — a search result counts as a
   "cache hit" only if its score is at or above the threshold. Tuned to **0.35** from
   observed `text-embedding-3-small` scores (genuine matches ~0.45-0.75, unrelated
   ~0.05-0.15); revisit as the registry grows.

**Verification gate — proceed when:**

- [ ] `schema.sql` ran; the `tools` table exists in Snowflake
- [ ] You can save 3 distinct tools (e.g. a composio Gmail-fetch plan, a composio
      GitHub-issue plan, a code CSV-to-JSON tool)
- [ ] `load_tool` returns the exact saved record for a known name, with `plan` round-tripping
- [ ] `search_tool("read my latest emails")` ranks the **Gmail** tool first with a clearly
      higher score than the unrelated tools
- [ ] `search_tool` for a nonsense/unrelated query returns top scores **below** the
      threshold (i.e. correctly reports "no match")
- [ ] Every registry function has a passing test

---

### Phase 2 — Composio integration layer

**Goal:** the system can create a Composio session, report which integrations the user
has connected, and hand an agent the Composio meta tools. **No low-level
`composio.tools.get()` / `get_raw_composio_tools()` — sessions and meta tools only**
(Section 3).

> **Rework note.** The existing `composio_layer/discovery.py` uses the discouraged
> low-level interface (`get_raw_composio_tools`, `connected_accounts.list()`). Replace it
> with the session-based layer below.

**Steps:**

1. **`client.py`** — build a `Composio(provider=CrewAIProvider())` instance from
   `config.COMPOSIO_API_KEY`, and create a session for `config.COMPOSIO_USER_ID`.
   **Pin the user's ACTIVE connected accounts** into the session via
   `connected_accounts={toolkit: [account_id]}` — a bare session does not surface them
   (Section 3). Cache and reuse the session for the process.
2. **`connected.py`** — `connected_toolkits()`: return a typed list of
   `{ name, slug, is_connected, account_id }` for the toolkits the user has connected.
   This is ToolForge's answer to *"which integrations have I connected?"* — the Planner
   and the frontend both use it. Read from `composio.connected_accounts.list()` filtered
   by the configured `user_id` and `status == "ACTIVE"` — **not** `session.toolkits()`,
   which was verified not to reflect stored connections (Section 3). One entry per
   toolkit; the active account wins over a stale one.
3. Expose `session_tools()` — a thin wrapper returning `session.tools()` (the meta tools
   as CrewAI `BaseTool`s) so the Planner and Composio Agent can be armed with them.
4. Wrap external calls with clear error handling — a bad API key, an unreachable
   Composio, an empty toolkit list all surface as explicit errors, never silent.

**Verification gate — proceed when:**

- [ ] A session is created successfully for the configured user ID
- [ ] `connected_toolkits()` lists your real connected account(s) with `is_connected=True`
      and reports un-connected toolkits as `is_connected=False`
- [ ] `session_tools()` returns CrewAI tools whose names include the Composio meta tools
      (`COMPOSIO_SEARCH_TOOLS`, `COMPOSIO_GET_TOOL_SCHEMAS`, `COMPOSIO_MULTI_EXECUTE_TOOL`,
      `COMPOSIO_REMOTE_WORKBENCH`)
- [ ] A missing/invalid `COMPOSIO_API_KEY` fails with a clear, named error
- [ ] Each function has a passing test (the connected-toolkits test may record/replay or
      mock the Composio response)

---

### Phase 3 — Code-tool validation sandbox

**Goal:** given a piece of **pure-logic** Python, run it safely and get back a clear
pass/fail with output. This sandbox is only for `code` tools — `composio` tools are
validated differently (Phase 4).

**Steps:**

1. Write `sandbox/workbench.py` with a single function: take tool code (plus a small
   test/exercise of it), send it to `COMPOSIO_REMOTE_WORKBENCH`, and return a
   `ValidationResult` (passed, stdout, stderr, error).
2. Map the Workbench response (`successful`, `stdout`, `stderr`, `error`) onto the
   `ValidationResult` model.
3. Handle the 3-minute timeout explicitly — a timeout is a failed validation with a clear
   error message, not a crash.
4. **Forbidden-import check.** Before running, scan the code's AST for imports of
   network / auth / protocol libraries (`requests`, `urllib`, `http`, `socket`,
   `imaplib`, `smtplib`, `poplib`, `ftplib`, `paramiko`, and similar). Any such import is
   an automatic `passed = False` with the message *"code tools must be pure logic — use a
   Composio plan for anything that touches an external service."* This is the structural
   guarantee that ToolForge never ships hand-rolled API code.
5. Keep this behind one function signature so the sandbox can be swapped later without
   touching the Flow.

**Verification gate — proceed when:**

- [ ] A known-good pure-logic snippet returns `passed = True` with expected stdout
- [ ] A snippet with a syntax error returns `passed = False` with the error captured
- [ ] A snippet that raises at runtime returns `passed = False` with the traceback captured
- [ ] A deliberately slow snippet returns `passed = False` with a timeout message (no crash)
- [ ] A snippet that imports `requests` (or `imaplib`) returns `passed = False` with the
      forbidden-import message — **without running**
- [ ] The function has a passing test for each case

---

### Phase 4 — The agents

**Goal:** Planner, Composio Agent, Code Builder, and Validator each work in isolation and
return typed output.

ToolForge has **four** agents. The old single generic "Builder" (`agents/builder.py`) is
replaced — that design produced raw API code and is the bug this revision fixes.

| Agent | Job |
|---|---|
| **Planner** | Composio-aware routing — decide registry / composio / build / needs-connection |
| **Composio Agent** | Build a Composio **plan** for a request, using the meta tools |
| **Code Builder** | Build a **pure-logic** code tool (no network, no credentials) |
| **Validator** | Confirm a built tool is sound before it is saved |

**Steps:**

1. Write the CrewAI tools in `tools/registry_tools.py` that wrap Phase 1 (`search_tool`,
   `load_tool`, `save_tool`) so an agent can call them.
2. **Planner.** Routes a request in two deliberate stages — the LLM judges, the code
   decides:
   1. **Registry check (code).** `find_match` runs first; a cache hit short-circuits to
      route `registry`.
   2. **Connected integrations (code).** `connected_toolkits()` gives the verified set of
      connected toolkits.
   3. **LLM judgment.** A CrewAI `Agent` armed with the read-only `COMPOSIO_SEARCH_TOOLS`
      meta tool judges only: is the request pure logic, and if not, which toolkit slugs
      does it need? It returns a typed *judgment* — **not** a route. The LLM is never
      asked whether a toolkit is connected: the Composio meta tools report connection
      status unreliably (Section 3) and a small model trusts that bad signal over any
      prompt instruction.
   4. **Route computation (code).** From the judgment plus the connected set, the route
      is computed deterministically into a `RoutingDecision`:
      - `build` — the judgment says pure logic, no external service.
      - `needs_connection` — needs toolkits, and some are not in the connected set;
        `missing_toolkits` lists them. Not a failure — a clear, actionable outcome.
      - `composio` — needs external services and every named toolkit is connected.
        **The default for anything touching an external service.**
      - `registry` — set only by the step-1 cache check.
3. **Composio Agent.** A CrewAI `Agent` armed with `session_tools()`. Given the request
   plus the Planner's discovery results, it uses `COMPOSIO_SEARCH_TOOLS` /
   `COMPOSIO_GET_TOOL_SCHEMAS` to converge on the exact action(s) and their argument
   shapes, and returns a typed **`ToolPlan`** — the ordered `{toolkit, action,
   arg_mapping, purpose}` steps. Discovery is **read-only**: assembling the plan does not
   fire any real action (real execution is Phase 6, gated). The plan's `name` is derived
   from the action slug(s) — e.g. `GMAIL_FETCH_EMAILS` → `gmail_fetch_emails`,
   multi-step → a short purpose name like `email_digest_to_doc`.
4. **Code Builder.** A CrewAI `Agent` for the `build` (pure-logic) route only. Given a
   `tool_spec`, it produces a typed `ToolRecord` (`tool_type="code"`). Its prompt forbids
   network calls, external APIs, and credential parameters; it must define exactly one
   `run_tool(user_input)`. Attach a **task guardrail** that compiles the code (and
   re-checks for forbidden imports), with `guardrail_max_retries` — the inner self-repair
   loop. Tool name: a short, meaningful `snake_case` identifier for *what the tool does*
   (validated against `^[a-z][a-z0-9_]{2,48}$`) — never a slug of the spec prose.
5. **Validator.** Given a built tool:
   - `code` tool → run it through the Phase 3 sandbox (which includes the
     forbidden-import check); return a typed `ValidationResult`.
   - `composio` tool → check the `ToolPlan` is sound **without firing actions**: the
     plan is non-empty, every step has a toolkit and an action slug, and every step's
     toolkit is connected. Deep schema / required-argument checking is the Composio
     Agent's job at build time, when it reads `COMPOSIO_GET_TOOL_SCHEMAS`. Return a
     `ValidationResult` describing any gap.

**Verification gate — proceed when:**

- [ ] Planner returns `registry` for a request matching a saved tool
- [ ] Planner returns `composio` for a request a **connected** toolkit covers (e.g. "read
      my latest emails" with Gmail connected)
- [ ] Planner returns `needs_connection`, naming the toolkit, for a request that needs an
      **un-connected** toolkit
- [ ] Planner returns `build` for a pure-logic request (e.g. "convert this CSV to JSON")
- [ ] Composio Agent returns a `ToolPlan` whose steps reference real action slugs and
      carry an `arg_mapping`
- [ ] Composio Agent is given **only** the read-only discovery meta tools
      (`COMPOSIO_SEARCH_TOOLS`, `COMPOSIO_GET_TOOL_SCHEMAS`) — it cannot fire a real
      action while building the plan
- [ ] Code Builder returns a `code` `ToolRecord` whose code compiles, defines `run_tool`,
      and imports nothing forbidden; its guardrail catches broken/forbidden output and retries
- [ ] Validator returns correct pass/fail for a good and a bad tool of **each** type
- [ ] Each agent has a passing test using its typed output

---

### Phase 5 — Flow orchestration

**Goal:** the full system wired together — branch on the route, loop on repair, persist
on success.

**Data contracts** (`state.py`, finalized here):

| Model | Key fields |
|---|---|
| `PlanStep` | `toolkit`, `action`, `arg_mapping`, `purpose` |
| `ToolPlan` | `steps: list[PlanStep]` |
| `RoutingDecision` | `route` (`registry`/`composio`/`build`/`needs_connection`), `tool_name`, `tool_spec`, `missing_toolkits`, `confidence` |
| `ToolRecord` | `name`, `description`, `tool_type` (`composio`/`code`), `plan: ToolPlan \| None`, `code: str \| None`, `args_schema` |
| `ValidationResult` | `passed`, `stdout`, `stderr`, `error` |
| `ToolForgeState` | `user_request`, `routing`, `tool_record`, `validation`, `retry_count`, `result` |

**Steps:**

1. Write `flow.py` as a `Flow[ToolForgeState]`.
2. `@start` → Planner runs, fills `routing`.
3. `@router` on the planner step → `"registry"`, `"composio"`, `"build"`, or
   `"needs_connection"`.
4. `@listen("registry")` → load the tool, execute it (Phase 6), fill `result`.
5. `@listen("composio")` → Composio Agent builds a `ToolPlan` → wrap it as a `composio`
   `ToolRecord`.
6. `@listen("build")` → Code Builder builds a `code` `ToolRecord`.
7. `@listen` on the composio/build steps (and on rebuild) → Validator runs, fills
   `validation`.
8. `@router` on the validator step → `"passed"`, `"rebuild"`, or `"give_up"` (give up
   when `retry_count` hits the cap; increment the counter on `"rebuild"`).
9. `@listen("rebuild")` → the matching builder runs again with `validation.error`
   injected into its prompt — the outer repair loop.
10. `@listen("passed")` → save the tool to the registry, execute it (Phase 6), fill
    `result`.
11. `@listen("needs_connection")` → fill `result` with a clear, structured message naming
    the toolkit(s) the user must connect (and, where available, the Composio connect
    link). No tool is built or saved.
12. Write the CLI dev runner — `src/toolforge/cli.py` + `__main__.py`, run as
    `python -m toolforge "<request>"`. It kicks off the Flow and prints the route and the
    result. Not the product surface (that is the Phase 11 frontend) — it drives and
    verifies the engine.

**Verification gate — proceed when:**

- [ ] **Cache hit:** a request matching a saved tool runs the fast path, never building
- [ ] **Composio path:** a request a connected toolkit covers builds + validates + saves a
      `composio` `ToolRecord` whose plan references Composio actions — **no raw API code**
- [ ] **Needs-connection path:** a request needing an un-connected toolkit returns a clear
      "connect X" result and saves nothing
- [ ] **Build path (pure logic), first-try pass:** a maths/parsing request builds a `code`
      tool, validates, saves
- [ ] **Build path with repair:** when validation fails, the error reaches the builder and
      it rebuilds; confirmed by inspecting the loop
- [ ] **Retry cap:** an unbuildable request stops after the cap with a clear failure, no
      infinite loop
- [ ] **Cache fills:** after a successful build, re-running the **same** request is a cache hit
- [ ] `python -m toolforge "<request>"` exercises each path
- [ ] An end-to-end test covers each path

---

### Phase 6 — Real tool execution

**Goal:** a stored or freshly built tool actually **runs** against the user's request and
returns a real answer.

The new piece is an **Executor**: it (1) works out the arguments the tool needs from the
request, (2) invokes the tool, (3) returns the real output.

**Steps:**

1. **Argument extraction.** An LLM step that, given the user request plus the tool's
   `description` and `args_schema`, produces the concrete arguments as typed structured
   output (a CrewAI agent with `output_pydantic`). For a composio plan, this resolves the
   `arg_mapping` for each step. If the request carries no usable arguments, return a typed
   "no arguments" result rather than guessing.
2. **Code-tool execution.** Run the tool in the Phase 3 sandbox: append an exercise that
   calls `run_tool(<extracted input>)` and prints the return value; capture stdout as the
   real result.
3. **Composio-tool execution.** Replay the `ToolPlan` through the Composio session — a
   single-step plan via `COMPOSIO_MULTI_EXECUTE_TOOL`, a multi-step plan via the same meta
   tool or `COMPOSIO_REMOTE_WORKBENCH` for chaining. Composio injects auth; ToolForge
   passes only the resolved arguments. **Side-effect warning:** this fires the *real*
   action (a real email read, a real issue created). It is therefore **opt-in** — gated
   behind the `ALLOW_COMPOSIO_EXECUTION` config flag (default off). When the flag is off,
   the Executor returns the *prepared* plan (action slugs + resolved arguments) without
   firing it. Tests never fire a real action.
4. **Wire into the Flow.** The registry / composio / build / `passed` steps call the real
   Executor; `state.result` becomes the tool's actual output (or the prepared-plan summary
   when Composio execution is gated off).
5. **CLI.** `python -m toolforge "<request>"` prints the real result.

**Verification gate — proceed when:**

- [ ] A cache-hit on a `code` tool returns the **actual computed answer**
- [ ] A freshly built `code` tool, after build → validate → save, runs and returns a real result
- [ ] A `composio` tool, with `ALLOW_COMPOSIO_EXECUTION` **on**, replays its plan through
      the session and returns the real Composio result — with auth handled by Composio and
      **no credential** anywhere in the call
- [ ] With `ALLOW_COMPOSIO_EXECUTION` **off**, a `composio` tool returns the prepared plan
      and fires **nothing** — asserted by a test
- [ ] Argument extraction handles a request with no extractable arguments without crashing
      or hallucinating values
- [ ] Each Executor path has a passing test

---

### Phase 7 — Multi-step requests (request decomposition)

**Goal:** a request that needs more than one tool is split into ordered atomic
sub-tasks; each is routed and run through the existing pipeline, with earlier
outputs wired into later steps.

Until now a request maps to exactly one tool. A compound request — *"get my
GitHub repos and put them in a document"* — needs two: vector search on the whole
prompt matches a single saved tool and the second step is silently dropped. This
phase adds a **decomposition** stage ahead of the Planner.

**Two tiers of multi-step, kept separate:**

- *Sub-task tier (new)* — the request is decomposed into ordered atomic sub-tasks,
  each satisfied by one ToolForge tool. ToolForge owns this.
- *Composio-plan tier (Phase 4/6)* — a single `composio` tool's `ToolPlan` still
  holds its own ordered Composio-action steps, run via `COMPOSIO_MULTI_EXECUTE_TOOL`
  / the workbench. Unchanged.

This mirrors what the Composio docs already endorse — `COMPOSIO_SEARCH_TOOLS`
takes *multiple queries*, "split independent app/API actions into separate
queries" — applied one tier up, at ToolForge's registry-caching layer.

**Data contracts** (`state.py`):

| Model | Key fields |
|---|---|
| `SubTask` | `index`, `description`, `depends_on: list[int]`, `routing`, `tool_record`, `validation`, `result` |
| `RequestPlan` | `subtasks: list[SubTask]` |
| `ToolForgeState` (extended) | adds `plan: RequestPlan`, `current_index`; `result` becomes the final joined result |

**Steps:**

1. **Decomposer** — `agents/decomposer.py`, `decompose_request(request) -> RequestPlan`.
   A CrewAI agent with `output_pydantic` splits the request into an ordered list of
   atomic sub-tasks (each resolvable by one tool), declaring `depends_on` for any
   sub-task that needs an earlier one's output. A single-step request returns a
   one-item list — no behavior change. Runs once per request, before any vector search.
2. **Plan pass.** Route every sub-task (`plan()` per `description`). Routing is
   capability-based and data-independent, so it can be done before any execution.
   Store each `SubTask.routing`.
3. **needs_connection gate.** If any sub-task routes `needs_connection`, abort before
   executing anything — report every missing toolkit. Never half-execute then fail.
4. **Execute pass.** Iterate sub-tasks in dependency order. Each runs the existing
   pipeline — registry cache hit / build a code tool / build a Composio plan — then
   validates and executes.
5. **Wire outputs.** Before a sub-task runs, gather the `result` of each sub-task in
   its `depends_on` and pass them as `context` to `execute_tool`; argument extraction
   resolves the downstream tool's inputs from that context. Accumulation lives in Flow
   state (`subtasks[i].result`), not in the executor — the executor stays a
   single-tool runner.
6. **Join.** The final `state.result` is the ordered join of every sub-task's result.

**Flow restructure** (`flow.py`): one CrewAI loop level. `@start` decompose →
plan-pass → `@router` gate (`blocked` / `run`) → `run_subtask` (a CrewAI self-loop on
`current_index`) → join. The build→validate→retry cycle moves from a CrewAI self-loop
to a plain inner loop inside `run_subtask`, so sub-task iteration is the only CrewAI
loop (CrewAI's docs show single self-loops, never nested ones).

**Files touched:** `agents/decomposer.py` (new), `state.py`, `flow.py`,
`executor.py` (`context` parameter), `agents/__init__.py`, `cli.py`,
`tests/test_decomposer.py` (new), `tests/test_flow.py`.

**Verification gate — proceed when:**

- [ ] A single-step request decomposes to a one-item plan and behaves exactly as before
- [ ] A two-tool request ("get my GitHub repos and put them in a document") decomposes
      into two ordered sub-tasks
- [ ] Step 1's output reaches step 2 — the second sub-task's execution receives the
      first's result as `context`
- [ ] A `needs_connection` on any sub-task (even the last) aborts the run before
      anything executes, naming the toolkit(s)
- [ ] A per-sub-task cache hit takes the registry fast path
- [ ] The final result contains every sub-task's output, in order
- [ ] An end-to-end test covers the single-step and multi-step paths

---

### Phase 8 — Interactive tool reuse & opt-in save

**Goal:** registry tools are reused only when the user explicitly picks one;
newly built tools are saved only when the user confirms; every saved tool — code
or Composio — is stored **generalized**, so it is reusable for future requests
rather than welded to the original prompt.

Three behavior changes:

- **Reuse is opt-in.** Today the Planner auto-routes a registry cache hit. Now,
  per sub-task, the registry's top matches are *surfaced* to the user, who picks
  one or skips. Nothing cached runs without an explicit pick.
- **Saving is opt-in, success-only.** Today a built tool auto-saves. Now, after
  a freshly built tool runs successfully end to end, the user is prompted to
  save it; it is saved only on explicit confirmation. A failed, un-executed, or
  cache-picked tool is never offered.
- **Tools are saved generalized.** Code tools currently bake the original
  request's specifics (counts, names, filters) into the code body — unusable for
  any other request. Every saved tool now exposes its variable parts as schema
  parameters, bound at runtime from the new request.

### The interaction layer (`interaction.py`)

The two prompts go through a `ToolForgeInteraction` protocol, dependency-injected
into the Flow, so the engine stays headless:

* `pick_tool(query, matches) -> ToolRecord | None` — `None` means skip.
* `confirm_save(tool, result) -> bool`.

Implementations: **`NonInteractive`** (the engine default — `pick_tool` always
returns `None`, `confirm_save` always `False`, so headless runs and tests never
block and never reuse); **`ConsoleInteraction`** (the CLI — blocking stdin
prompts). The Phase 11 frontend adds an async implementation built on CrewAI's
`HumanFeedbackProvider` / `HumanFeedbackPending` / `Flow.from_pending` /
`resume` pause-and-resume machinery (Source: `learn/human-feedback-in-flows.md`).

### Generalization — one contract for both tool types

Every saved `ToolRecord` carries a populated `args_schema` and a **generalized
`description`** (capability-level — "List a GitHub user's repositories", not
"list my last 10 repos"). The executor resolves runtime arguments for **both**
tool types through **one schema-driven path** (`_extract_args`); no tool type
hardcodes prompt-specific values. Code tools expose a `run_tool(args)` entry
point; Composio tools' plan steps receive the resolved args. The generalized
`description` is what `save_tool` embeds (`name + description`), so the vector
embedding — and future search — reflects the *reusable* tool, not one prompt.

**Steps:**

1. **`interaction.py`** — the `ToolForgeInteraction` protocol, `NonInteractive`
   (default), and `ConsoleInteraction`. The Flow takes an interaction by
   dependency injection; `run_toolforge` / the CLI choose which to install.
2. **Reuse prompt.** Per sub-task, before planning, run `search_tool(description,
   k=3)` and call `interaction.pick_tool` with the top matches (name,
   description, score). A pick loads and uses that tool; a skip falls through to
   the Planner.
3. **Drop the auto-registry route.** The Planner no longer runs `find_match` or
   emits `route="registry"` — reuse is entirely user-driven via the prompt above.
4. **Save prompt.** After a freshly built tool runs successfully (validation
   passed, execution returned a non-error result), call `interaction.confirm_save`;
   `save_tool` only on `True`. Never offered for a cache-picked, failed, or
   un-executed tool.
5. **Generalized builders.** The Code Builder emits a generalized `run_tool(args)`
   plus a populated `args_schema` and a capability-level `description`; its prompt
   forbids hardcoding the request's specific values. The Composio Agent persists
   each tool's `args_schema` and likewise emits a generalized `description`.
6. **Unified extraction.** Replace the split `_extract_code_input` /
   `_resolve_composio_args` with one schema-driven `_extract_args(tool, request,
   context)` that resolves arguments for code and Composio tools alike.

**Data contracts** (`state.py`): `SubTask` gains `matches: list[ToolMatch]` (the
surfaced top-3, for observability), `from_cache: bool` (picked vs built — gates
the save prompt), and `saved: bool`.

**Files touched:** `interaction.py` (new), `state.py`, `flow.py`,
`agents/planner.py`, `agents/code_builder.py`, `agents/composio_agent.py`,
`executor.py`, `cli.py`, `tests/test_interaction.py` (new), `tests/test_flow.py`.

**Verification gate — proceed when:**

- [ ] No cached tool runs without an explicit pick; under `NonInteractive` every
      run builds fresh
- [ ] The reuse prompt surfaces the top-3 matches with name, description, and score
- [ ] Skipping the prompt builds a fresh tool as normal
- [ ] A freshly built tool that runs successfully offers a save prompt and is
      saved only on explicit confirmation
- [ ] A failed or un-executed tool, and a cache-picked tool, are **never** offered
      for saving
- [ ] A saved code tool runs correctly for a **different** request's values —
      generalized parameters proven
- [ ] A saved tool's `description` is capability-level (no original-prompt
      specifics), so its embedding matches varied future requests
- [ ] Each new component has a passing test

---

### Phase 9 — Observability layer (the event stream)

**Goal:** every interesting thing the engine does becomes a structured event on a
per-run stream — without changing how the engine behaves.

**The event contract** (`events.py`, added to `state.py`'s family of models):

`ToolForgeEvent` — one uniform shape for every event:

| Field | Type | Purpose |
|---|---|---|
| `run_id` | STRING | Which run this belongs to |
| `seq` | INT | Monotonic counter within the run (ordering) |
| `ts` | FLOAT | Unix timestamp |
| `source` | STRING | `flow` / `agent` / `tool` / `llm` / `registry` / `composio` / `sandbox` |
| `name` | STRING | Specific event, e.g. `MethodExecutionStarted`, `search_tool`, `COMPOSIO_SEARCH_TOOLS` |
| `status` | STRING | `started` / `finished` / `failed` / `info` |
| `label` | STRING | One-line human summary for the timeline |
| `flow_node` | STRING \| None | Flow method name, so the graph can highlight it |
| `data` | DICT | Structured payload (route, scores, query id, plan steps, stdout tail…) |

**Steps:**

1. **Event hub** (`events.py`). Build an `EventHub` mapping `run_id → queue.Queue`
   (`queue.Queue` is thread-safe — the Flow may run on a background thread). Methods:
   `open_run() → run_id`, `emit(event)`, `subscribe(run_id) → generator`, `close_run(run_id)`.
   Add a `current_run_id` **`contextvar`** and an `emit(source, name, status, label, **data)`
   helper that reads it. **If no run is open, `emit` is a silent no-op** — the engine must
   still run headless.
2. **CrewAI listener** (`observability.py`). Write `ToolForgeEventListener(BaseEventListener)`.
   In `setup_listeners` register handlers for the events in Section 3: flow start/finish,
   `MethodExecution*` (→ `flow_node`), `AgentExecution*`, `ToolUsage*` (this is where the
   **Composio meta-tool calls** surface), `LLMCall*`, and `LLMGuardrail*`. Each handler
   translates the CrewAI event into a `ToolForgeEvent` and calls `event_hub.emit`.
   **Create the listener instance at module import** (Section 3 — or it is garbage
   collected and goes silent).
3. **Custom emitters.** The CrewAI bus does not see ToolForge's own helper calls. Add
   `emit(...)` calls in: `registry.search_tool` (query, candidate names, scores, `sfqid`,
   hit/miss vs threshold), `registry.save_tool` (tool name, `sfqid`),
   `composio_layer.connected.connected_toolkits` (which toolkits, connected or not — **no
   credentials, no account secrets**), `sandbox.workbench` (start, then finish with
   `passed` + stdout tail).
4. **Redaction.** One choke point that strips anything matching a secret pattern from
   every `data` payload before it leaves `emit`. Test it.

**Verification gate — proceed when:**

- [ ] `ToolForgeEvent` imports; `EventHub` opens, serves, and closes per-run queues
- [ ] Running the Flow via `python -m toolforge "<request>"` with a run open produces an
      ordered event sequence covering: flow start → each Flow method start/finish → Planner
      agent + its LLM calls + its `COMPOSIO_SEARCH_TOOLS` tool calls → registry search
      (with scores) → route chosen → flow finish
- [ ] A **composio-route** run shows the Composio Agent's `COMPOSIO_SEARCH_TOOLS` /
      `COMPOSIO_GET_TOOL_SCHEMAS` calls as `ToolUsage*` events
- [ ] A **build-with-repair** run shows Code Builder, Validator, sandbox, and
      `LLMGuardrail*` events, and the repair loop is visible in `seq` order
- [ ] No secret value appears in any event payload (asserted by a test)
- [ ] Running the engine with **no run open** behaves identically to before (headless,
      pytest) — `emit` is a proven no-op
- [ ] The listener has a test asserting the expected event sequence for a cache-hit run

---

### Phase 10 — Backend API (FastAPI + SSE)

**Goal:** the engine is reachable over HTTP, and a browser can stream a run's events live.

**Steps:**

1. Write `server/runner.py`: `start_run(request) → run_id`. It opens a run in the event
   hub, sets the `current_run_id` contextvar, launches the Flow on a background task /
   thread, and on completion emits a terminal event and closes the run. A Flow exception
   becomes a `failed` event — never a dropped stream.
2. Write `server/app.py` (FastAPI):
   - `POST /run` — body `{request}` → starts a run, returns `{run_id}` immediately
     (non-blocking).
   - `GET /events/{run_id}` — an SSE endpoint (`sse-starlette` `EventSourceResponse`)
     that drains `event_hub.subscribe(run_id)`, sending each `ToolForgeEvent` as JSON.
     Closes cleanly on the terminal event. Unknown `run_id` → 404.
   - `GET /registry` — returns the current tools from Snowflake (name, description,
     `tool_type`, usage count).
   - `GET /integrations` — returns `connected_toolkits()` so the frontend can show which
     apps the user has connected.
3. CORS: allow the Vite dev server origin in development.
4. In production, serve the built frontend (`frontend/dist`) as static files at `/`.
5. v1 limitation (Section 3): the CrewAI bus is global — serve **one run at a time**, or
   reject a second `POST /run` while one is active, and document it.

**Verification gate — proceed when:**

- [ ] `POST /run` returns a `run_id` without blocking on the Flow
- [ ] `GET /events/{run_id}` streams the full event sequence and ends with the terminal event
- [ ] `GET /registry` returns the tools currently in Snowflake
- [ ] `GET /integrations` returns the connected/un-connected toolkits
- [ ] A Flow error surfaces as a `failed` event on the stream, not a 500 mid-stream
- [ ] An unknown `run_id` returns 404; bad input returns a clear 4xx
- [ ] API tests (FastAPI `TestClient`) cover every route and the error cases

---

### Phase 11 — Frontend (React + Vite)

**Goal:** a single-page app that makes a run legible at a glance — the route taken, every
step, the Composio discovery and execution, the repair loop, the registry search.

**Steps:**

1. Scaffold `frontend/` with Vite (React + TypeScript). Set `VITE_API_URL` to the backend.
2. **`useEventStream(runId)`** — a hook wrapping the browser `EventSource`. Opens
   `GET /events/{runId}`, parses each `ToolForgeEvent`, appends to an ordered list, and
   closes on the terminal event.
3. **`RequestBar`** — input + submit; calls `POST /run`, then mounts the stream.
4. **`FlowGraph`** — a fixed node layout matching the Flow methods (planner → router →
   registry / composio / build / needs-connection → validator → router → save). Each node
   has a state (`idle` / `active` / `done` / `failed`) driven by `flow` events via
   `flow_node`. The **branch actually taken** is drawn distinctly from the branches that
   were not; the repair edge animates on each rebuild. Animate with `transform` /
   `opacity` only (compositor-friendly — see web rules).
5. **`EventTimeline`** — a live, scrolling, time-stamped log of every event, color-coded
   by `source`, each row expandable to show its `data` (scores, **Composio search
   results and plan steps**, stdout tail, query id).
6. **`RegistryPanel`** — calls `GET /registry` to list saved tools and `GET /integrations`
   to show which apps are connected; when a registry search event arrives, shows the
   ranked candidates and their scores against the `SIMILARITY_THRESHOLD` line, so a cache
   hit vs miss is obvious.
7. **Design.** This is a developer observability tool — commit to a deliberate direction
   (a dark technical "console" aesthetic with a real monospaced/typographic pairing,
   intentional hierarchy, designed hover/focus/active states). Define design tokens in
   `styles/tokens.css`. Not a default template. Semantic HTML; respect
   `prefers-reduced-motion`; keyboard accessible.

**Verification gate — done when:**

- [ ] `npm install` and `npm run build` succeed; `npm run dev` serves the app
- [ ] Submitting a request shows the `FlowGraph` nodes activating in order
- [ ] The route taken (registry / composio / build / needs-connection) is visually
      distinct from the untaken branches
- [ ] `EventTimeline` shows live agent / tool / LLM / registry entries with timestamps and
      expandable detail, **including the Composio meta-tool calls**
- [ ] A build-with-repair run visibly loops the builder↔validator in graph and timeline
- [ ] `RegistryPanel` lists tools, shows connected integrations, and shows search scores
      against the threshold
- [ ] `prefers-reduced-motion` is respected; the app is keyboard-navigable; layout holds
      at 768 and 1440 with no overflow
- [ ] A component / E2E test covers the happy-path run

---

## 6. Cross-cutting requirements

Apply these in every phase, not as a separate phase:

- **Composio-first — never hand-roll an integration.** Anything touching an external
  service goes through a Composio session. ToolForge **never** generates code that
  imports an API client or network/protocol library, and **never** requests a credential.
  The Phase 3 forbidden-import check enforces this structurally.
- **Sessions + meta tools, not the low-level interface.** The Composio layer uses
  `composio.create()`, `session.toolkits()`, and `session.tools()`. Do not introduce
  `composio.tools.get()` / `composio.tools.execute()` / `get_raw_composio_tools()` — the
  Composio docs explicitly discourage them (Section 3).
- **Tests first.** Write the failing test, then the code, then make it pass. Aim for
  meaningful coverage of each component — especially the branch and loop logic.
- **Engine stays headless.** Nothing under `src/toolforge/` may import FastAPI, React, or
  HTTP machinery. The engine must run and pass its tests with nothing subscribed.
- **Every layer emits events.** Registry, Composio layer, sandbox, and agents publish to
  the event hub. Emitting an event must never change behavior and must never break a run
  when no listener is attached.
- **Config, never hardcoded.** All keys, account details, the similarity threshold, the
  retry cap, the embedding model name, `ALLOW_COMPOSIO_EXECUTION`, and the API host/port
  live in `config.py` / `.env`. No secrets in the repo.
- **No secrets ever leave the engine.** No credentials in generated tool code or tool
  plans (the Validator rejects any), and no secret value in any event payload (the
  redaction choke point in Phase 9 enforces this).
- **Errors are explicit.** Every external call (Snowflake, Composio, the LLM) handles
  failure with a clear message and never silently swallows it; a failure surfaces as a
  `failed` event, not a dropped stream.
- **Tools are named for what they do.** Every saved tool gets a short, meaningful
  `snake_case` name — for composio tools, derived from the action slug(s); for code
  tools, an LLM-named purpose. Never a truncated slug of the request text.
- **Small commits.** One logical change per commit, conventional-commit messages.

---

## 7. Definition of done

ToolForge is complete when:

- [ ] All twelve phase gates are checked
- [ ] A brand-new request that needs a **connected** integration builds a Composio plan,
      validates, saves, and runs it end-to-end — **with Composio handling auth and no
      hand-written API code** — and the frontend shows every step live
- [ ] Repeating that request is served from the Snowflake cache without rebuilding
- [ ] A request needing an **un-connected** integration returns a clear "connect X" result
- [ ] A pure-logic request builds and runs a `code` tool
- [ ] A request that cannot be built fails cleanly after the retry cap, shown in the UI
- [ ] No generated tool imports a network/auth library or requests a credential
- [ ] The flow graph, event timeline, and registry panel together explain a run with no
      need to read logs
- [ ] No secrets in the repository or in any event payload; config validated at startup
- [ ] Tests pass for every engine component, the backend API, and the frontend happy path

---

## 8. Suggested build order summary

```
Phase 0  Scaffold + config            ─┐
Phase 1  Snowflake registry            │  1, 2, 3 are
Phase 2  Composio layer (sessions)     │  independent —
Phase 3  Code-tool sandbox            ─┘  build in any order
Phase 4  Agents          (needs 1, 2, 3)
Phase 5  Flow            (needs 4)
Phase 6  Tool execution  (needs 5 — real invocation, real results)
Phase 7  Decomposition   (needs 6 — multi-step requests)
Phase 8  Reuse & save    (needs 7 — interactive reuse, opt-in save, generalized tools)
Phase 9  Observability   (needs 8 — instruments the engine)
Phase 10 Backend API     (needs 9 — streams the events)
Phase 11 Frontend        (needs 10 — renders the stream)
```
