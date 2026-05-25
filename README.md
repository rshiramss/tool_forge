# ToolForge

A self-extending agent that builds, tests, and caches its own tools.

![ToolForge TUI](docs/screenshots/tui.svg)

Launch the terminal UI with `python -m toolforge.tui`.

## What it does

ToolForge is an agent that **builds its own tools on demand and remembers them**.

When a request comes in, ToolForge first checks whether it already has a tool for the
job. If it does, it runs it. If it does not, it builds one, tests it in a sandbox, saves
it, and runs it. Every request that misses the cache makes the system permanently
smarter.

A ToolForge "tool" is one of two things:

- **A Composio plan** — an ordered list of Composio tool calls. Anything that touches an
  external service (email, GitHub, calendars, Slack) is reached through Composio, which
  handles all authentication. ToolForge never hand-writes API code or asks for a
  credential.
- **A code tool** — a small piece of pure-logic Python that touches no external service:
  maths, parsing, format conversion, date arithmetic.

The registry of every tool ever built lives in Snowflake, which also powers the
"do I already have this?" semantic search.

## Architecture

Four moving parts: **CrewAI** orchestrates, **Composio** connects to the outside world,
**Snowflake** is the long-term memory, and an **LLM** does the thinking.

```mermaid
graph TD
    USER["User request"] --> DECOMP["Decomposer<br/>split into ordered sub-tasks"]
    DECOMP --> PLANNER["Planner<br/>route each sub-task"]

    PLANNER --> REG[("Snowflake registry<br/>semantic search")]
    REG -->|cache hit| EXEC["Executor<br/>run the tool"]
    REG -->|cache miss| ROUTE{Route}

    ROUTE -->|external service| COMPOSIO["Composio Agent<br/>build a Composio plan"]
    ROUTE -->|pure logic| BUILDER["Code Builder<br/>build a code tool"]
    ROUTE -->|missing integration| CONN["needs_connection<br/>ask user to connect app"]

    COMPOSIO --> VALIDATOR["Validator"]
    BUILDER --> VALIDATOR
    VALIDATOR -->|fails| BUILDER
    VALIDATOR -->|passes| SAVE["Save tool to Snowflake"]
    SAVE --> EXEC
    EXEC --> RESULT["Result to user"]
    CONN --> RESULT

    classDef agent fill:#d4edda,stroke:#28a745,color:#000;
    classDef ext fill:#cce5ff,stroke:#004085,color:#000;
    class DECOMP,PLANNER,COMPOSIO,BUILDER,VALIDATOR agent;
    class REG ext;
```

The three core agents:

| Agent | Job |
|---|---|
| **Planner** | Reads the request, decides: reuse, build a Composio plan, build a code tool, or report a missing integration |
| **Builder** | Builds a new tool when none exists (Composio Agent or Code Builder) |
| **Validator** | Tests the new tool in a sandbox before it is saved |

## Tech stack

| Technology | Role |
|---|---|
| **Python 3.11+** | Engine language |
| **CrewAI** | Agents and Flow orchestration |
| **Composio** | Integration discovery, credential handling, remote sandbox |
| **Snowflake** | Tool registry — storage and vector search |
| **OpenAI** | Text embeddings for registry search |
| **Groq** | LLM reasoning for the agents |

## Prerequisites

- Python 3.11 or newer
- A Snowflake account (a free trial account works; Cortex is not required)
- A Composio API key with at least one connected account
- A Groq API key and an OpenAI API key

## Setup

1. Install dependencies (installs the `toolforge` package in editable mode plus dev
   tools):

   ```bash
   pip install -r requirements.txt
   ```

2. Create the environment file and fill in real values:

   ```bash
   cp .env.example .env
   ```

   `config.py` asserts every variable is present at startup and fails fast with a clear
   message if one is missing.

3. Create the Snowflake registry table — run the DDL once against your account:

   ```bash
   snowsql -f src/toolforge/registry/schema.sql
   ```

4. (Optional) Verify the Snowflake connection:

   ```bash
   python scripts/check_snowflake.py
   ```

## Running it

Run a request through ToolForge with the CLI:

```bash
python -m toolforge "convert this CSV to JSON"
```

The CLI prints the decomposition plan, the route each sub-task took, and the result.

## Testing

```bash
pytest
```

Slow tests (such as the real 3-minute sandbox timeout) are excluded by default. Run them
with:

```bash
pytest -m slow
```

## Project structure

```
src/toolforge/         The engine — headless, no HTTP
  config.py            Loads and validates env at startup
  state.py             Pydantic data contracts shared by all steps
  agents/              Planner, decomposer, Composio agent, code builder, validator
  registry/            Snowflake tool registry — save, load, search
  composio_layer/      Composio session and connected-toolkit detection
  sandbox/             Code-tool validation sandbox (Composio Workbench)
  executor.py          Runs a tool against the request
  flow.py              The CrewAI orchestration graph
  cli.py               python -m toolforge dev runner
tests/                 One module per engine component
scripts/               Operational scripts
docs/                  Architecture and build documentation
```
