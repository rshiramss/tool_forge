# ToolForge — Architecture Review

> Review of the envisioned ToolForge agent system against the existing repository code
> and the CrewAI / Composio documentation. Date: 2026-05-21.

---

## 1. The system in plain English

ToolForge is a **self-extending agent**. Instead of shipping a fixed tool catalog, it
builds tools on demand and remembers them.

The flow:

1. **User request** arrives (e.g. "What's the weather in Menlo Park?").
2. **Planner agent** — the router. Does a **semantic search** against the Snowflake
   **tool registry**: "do I already have a tool that does this?"
3. **Cache hit** → registry has a matching tool → load it, run it, return result.
   Fast path. No LLM building.
4. **Cache miss** → no tool exists → hand off to **Builder agent**.
5. **Builder** inspects **Composio integrations + action signatures** (the input/output
   schema of each available action), then generates the tool: code + argument
   definitions.
6. **Validator agent** runs the generated tool — real tests, real execution — and checks
   it works.
7. **Validation fails** → error traces go *back* to Builder → Builder fixes and
   regenerates → Validator re-checks. Loop until pass or retry cap.
8. **Validation passes** → save tool into the Snowflake registry (future requests now
   cache-hit it) → execute → return result.

Core idea: **registry = cache, Builder = cache-miss handler, Validator = quality gate,
loop = self-repair.** Every miss makes the system permanently smarter.

---

## 2. Current code vs. the vision — the gaps

The committed code is a **flat 3-agent Crew**, sequential, single-pass. It cannot do the
architecture above.

| Vision step | What code does now | Gap |
|---|---|---|
| Semantic registry search | `list_tools()` dumps **all** tools into Planner's prompt | No semantic search; doesn't scale past ~dozens of tools |
| Cache hit → execute | `load_tool(name)` exists but **is never called** | No fast path. Always runs full plan→build→verify |
| Cache miss → Builder | Always runs Builder regardless | No branching |
| Builder↔Validator retry loop | Crew runs **once**, linear | No loop. Validation failure just returns `rejected` |
| Validator runs tests | Verifier "runs it mentally or via `exec()`" | No real sandboxed execution |
| Builder uses Composio action signatures | Hardcoded weather example in prompt; Composio only used to `list()` accounts | Builder is not Composio-driven |
| Structured handoff between agents | Regex scrapes Python out of free-text (`_extract_python_code`) | Brittle. No typed contract |

**Root cause:** `Crew` + `Process.sequential` is the wrong primitive. It's a straight
pipeline. The envisioned system is a **graph with a branch and a cycle**. That is exactly
what CrewAI **Flows** are for.

---

## 3. CrewAI features that fit

| Feature | Doc | Role in ToolForge |
|---|---|---|
| **Flows** (`@start`, `@router`, `@listen`, `or_`/`and_`) | `concepts/flows.md` | The orchestration backbone. Replaces the flat Crew. `@router` gives the cache-hit/miss branch and the Builder↔Validator loop |
| **Structured Flow State** (`Flow[PydanticModel]`) | `concepts/flows.md` | One typed object carries `user_request`, `registry_hit`, `generated_code`, `validation_errors`, `retry_count` across every step. Kills the regex scraping |
| **`@persist`** | `concepts/flows.md` | Checkpoints flow state to SQLite — survives crashes, supports resume/fork. Useful for long build loops |
| **`output_pydantic` / `output_json`** | `concepts/tasks.md` | Planner returns typed `RoutingDecision{reuse, tool_name, spec}`; Validator returns `ValidationResult{passed, errors}`. Replaces `_extract_python_code` / `_validate_generated_tool` string hacks |
| **Task Guardrails** (`guardrail`, `guardrails`, `guardrail_max_retries`) | `concepts/tasks.md` | The **inner** validation loop. Attach a guardrail to the Builder task: it AST-checks/compiles output, returns `(False, errors)` on failure → CrewAI auto-feeds errors back to the agent and retries up to N times. `_validate_generated_tool` becomes a guardrail function |
| **`CodeInterpreterTool` / `allow_code_execution=True`** | `concepts/tools.md` | Validator **actually runs** the generated tool in a Docker sandbox instead of "mentally" |
| **Memory** (`Memory`, embedder config, `self.recall`/`self.remember`, scopes) | `concepts/flows.md`, `concepts/memory.md` | Semantic recall built into every Flow. Either *is* the registry or sits in front of Snowflake as the vector layer |
| **Custom Tools** (`BaseTool`, `@tool`) | `concepts/tools.md` | Wrap `search_registry`, `load_tool`, `save_tool` as real tools the Planner can *call*, instead of pre-stuffing the prompt |
| **Tool caching** (`cache_function`) | `concepts/tools.md` | Per-tool result cache — complements the registry cache at the execution layer |
| **`agent.kickoff(response_format=Model)`** | `concepts/flows.md` | Run a single agent inside a Flow method with typed output — lighter than a full Crew per step |

### The two loops are different primitives — on purpose

- **Inner loop** (Builder fixes its own malformed code): Task **Guardrail** with
  `guardrail_max_retries`.
- **Outer loop** (Validator runs it, it fails at runtime, Builder rebuilds): Flow
  **`@router`** — Validator returns `"failed"`, a `@listen("failed")` method routes back
  to the build step, retry counter in state caps it.

---

## 4. Composio features that fit

| Feature | Doc | Role in ToolForge |
|---|---|---|
| **Session** (`composio.create(user_id)`) | `docs/how-composio-works.md` | Runtime context: which user's connected accounts, which toolkits, auth state |
| **`COMPOSIO_SEARCH_TOOLS`** (meta tool) | `docs/tools-and-toolkits.md` | Planner discovers whether a **Composio** action already covers the request — a *second* cache layer before Builder even runs |
| **`COMPOSIO_GET_TOOL_SCHEMAS`** | `reference/meta-tools.md` | **This is the "action signatures."** Returns exact input schema for an action. Builder feeds this to generate correct arguments |
| **`COMPOSIO_MULTI_EXECUTE_TOOL`** | `docs/tools-and-toolkits.md` | Execute the chosen action(s) |
| **CrewAI Provider** (`composio_crewai`, `CrewAIProvider`) | `docs/providers/crewai.md` | `Composio(provider=CrewAIProvider())` → `session.tools()` returns ready CrewAI `BaseTool`s. Official bridge |
| **`composio.tools.proxy()`** | `docs/proxy-execute.md` | Call **any HTTP endpoint** with auth injected server-side. **Replaces the homegrown `resolve_api_key` + Skyfire key juggling** — no credentials ever land in generated code |
| **Direct execution** (`composio.tools.get/execute`) | `docs/proxy-execute.md` | Programmatic schema fetch + run, when ToolForge drives it instead of an agent |
| **Workbench** (`COMPOSIO_REMOTE_WORKBENCH`) | `docs/tools-and-toolkits.md` | Remote Python sandbox — an alternative to local Docker for the Validator |
| **Triggers / webhooks** | `docs/triggers.md` | Future: event-driven tool runs (e.g. "on new email, run tool X") |

### The key reframe

With Composio in the loop, **the Builder usually shouldn't generate raw HTTP code at
all.** Composio already wraps 500+ apps. Tools split into two tiers:

- **Tier A — Composio-backed.** The "tool" is just a saved record:
  `{toolkit, action_slug, argument_mapping}`. Builder picks the action via
  `SEARCH_TOOLS`, reads the signature via `GET_TOOL_SCHEMAS`, defines the arg mapping.
  No code generation, far fewer validation failures.
- **Tier B — custom-generated code.** Only for APIs Composio doesn't cover. This is where
  Builder writes Python + Validator sandbox-runs it + the repair loop matters.

Most requests should resolve to Tier A. Code generation becomes the exception, not the
default — which makes the whole system dramatically more reliable.

---

## 5. Recommended architecture

Convert `main.py` from a `Crew` into a **Flow**. Agents stay as agents
(Planner / Builder / Validator) — they're invoked *inside* Flow methods.

```python
from pydantic import BaseModel
from crewai.flow.flow import Flow, start, router, listen, or_

MAX_BUILD_RETRIES = 3

class ToolForgeState(BaseModel):
    user_request: str = ""
    routing: RoutingDecision | None = None     # reuse? composio? build?
    tool_record: ToolRecord | None = None      # code or {toolkit, action, args}
    validation: ValidationResult | None = None # passed / errors / traces
    retry_count: int = 0
    result: str = ""

class ToolForgeFlow(Flow[ToolForgeState]):

    @start()
    def plan(self):
        # Planner agent: semantic search Snowflake registry + COMPOSIO_SEARCH_TOOLS
        self.state.routing = planner.kickoff(..., response_format=RoutingDecision)

    @router(plan)
    def route(self):
        r = self.state.routing
        if r.registry_hit:  return "cache_hit"     # Tier 0: existing ToolForge tool
        if r.composio_hit:  return "composio_tool" # Tier A: wrap a Composio action
        return "build"                             # Tier B: generate code

    @listen("cache_hit")
    def run_existing(self):
        self.state.result = execute_tool(load_tool(self.state.routing.tool_name))

    @listen("composio_tool")
    def wrap_composio(self):
        # Builder reads COMPOSIO_GET_TOOL_SCHEMAS, defines arg mapping, save_tool()
        ...

    @listen("build")
    def build(self):
        # Builder agent. Task carries a guardrail (AST/compile check) +
        # guardrail_max_retries -> inner self-repair loop
        self.state.tool_record = builder.kickoff(..., response_format=ToolRecord)

    @listen(or_("build", "rebuild"))
    def validate(self):
        # Validator agent with allow_code_execution=True -> real sandbox run
        self.state.validation = validator.kickoff(..., response_format=ValidationResult)

    @router(validate)
    def check(self):
        if self.state.validation.passed:                 return "passed"
        if self.state.retry_count >= MAX_BUILD_RETRIES:   return "give_up"
        self.state.retry_count += 1
        return "rebuild"   # outer loop: error traces in state -> back to build

    @listen("rebuild")
    def rebuild(self):
        # Builder runs again, validation.errors injected into its prompt
        self.state.tool_record = builder.kickoff(...with self.state.validation.errors...)

    @listen("passed")
    def persist_and_run(self):
        save_tool(self.state.tool_record)          # registry now caches it
        self.state.result = execute_tool(self.state.tool_record)
```

### Agent lifecycle mapping

| Lifecycle stage | Owner | CrewAI / Composio mechanism |
|---|---|---|
| Receive request | `@start() plan` | Flow entry point |
| Route (3-way: registry / Composio / build) | Planner agent + `@router` | semantic registry search + `COMPOSIO_SEARCH_TOOLS` |
| Generate tool | Builder agent | `COMPOSIO_GET_TOOL_SCHEMAS` for signatures; Task **guardrail** = inner repair loop |
| Validate | Validator agent | `CodeInterpreterTool` / `allow_code_execution`; returns typed `ValidationResult` |
| Repair on failure | `@router check` → `@listen("rebuild")` | outer loop, retry counter in Flow state |
| Persist | `persist_and_run` | `save_tool` to Snowflake; `@persist` checkpoints flow state |
| Execute + return | `run_existing` / `persist_and_run` | `proxy()` or Composio execute or generated code |

---

## 6. Open decisions

1. **Registry semantic search** — current `list_tools()` has no vectors. Options:
   Snowflake **Cortex Search Service**, or a `VECTOR` column +
   `VECTOR_COSINE_SIMILARITY(EMBED_TEXT(...))`; or use CrewAI **Memory** (LanceDB) as the
   vector layer and keep Snowflake as system-of-record.
2. **Skyfire vs Composio proxy** — they overlap. Composio `proxy()` injects auth
   server-side and removes keys from generated code entirely. Decide whether Skyfire
   stays (payment-metered APIs) or Composio fully replaces the credential path.
3. **Sandbox** — local Docker (`CodeInterpreterTool`) vs Composio **Workbench**.
   Workbench needs no local Docker but is remote.
4. **Tier A vs Tier B ratio** — lean hard on Composio-backed tools; treat raw code
   generation as the fallback.

---

## 7. Doc-source references

CrewAI docs reviewed (`docs_crew/`):
`concepts/flows.md`, `concepts/tasks.md`, `concepts/tools.md`, `concepts/processes.md`,
`concepts/testing.md`, `concepts/memory.md`.

Composio docs reviewed (`docs_composio/`):
`docs/tools-and-toolkits.md`, `docs/how-composio-works.md`, `docs/providers.md`,
`docs/providers/crewai.md`, `docs/proxy-execute.md`, `reference/meta-tools.md`.
