# Building a ToolForge TUI

> A Textual terminal UI as a new front end over the existing headless engine.
> Plan only — no code yet. Date: 2026-05-22.

---

## 1. Why a TUI, and why it fits cleanly

ToolForge today is a **headless engine** with one thin front end: `cli.py`. The
engine is reached through a single function:

```python
run_toolforge(user_request: str, interaction=None) -> ToolForgeState
```

Two facts make a TUI a small, low-risk addition rather than a rewrite:

1. **The engine never prints and never reads stdin.** All user interaction is
   funnelled through an injected object that satisfies the `ToolForgeInteraction`
   protocol (`src/toolforge/interaction.py`). The engine has exactly **two**
   human decision points, both expressed as protocol methods:
   - `pick_tool(query, matches)` — reuse a cached tool, or build fresh.
   - `confirm_save(tool, result)` — save a freshly built tool to the registry.
2. **`cli.py` is already just one implementation.** `ConsoleInteraction` is the
   stdin/stdout version; `NonInteractive` is the headless default. A TUI is
   simply a **third implementation** of the same protocol, plus a Textual app to
   host it.

So the TUI is an *additive* surface. `cli.py`, the engine, and the tests are
untouched. The only genuinely new design problem is bridging Textual's async
event loop to the engine's blocking, synchronous `run_toolforge` call — section
6 solves exactly that.

> Note: `docs/build.md` sketches a future React/Vite web front end for "Phase
> 11". A TUI is an alternative to that surface, not a replacement for the
> engine. Both would attach at the same `ToolForgeInteraction` seam.

---

## 2. How the whole system ties together end-to-end

The TUI does **not** talk to Composio, Snowflake, CrewAI, or the LLM directly.
It talks only to the engine. The engine owns every external system. Knowing
where each one sits is what lets the TUI surface the right thing at the right
moment.

```
┌──────────────┐   run_toolforge(request, interaction=TuiInteraction)
│  Textual TUI │──────────────────────────────────────────────────────┐
│  (this doc)  │                                                       │
└──────▲───────┘                                                       ▼
       │  modals + status              ┌───────────────────────────────────┐
       │  (pick-tool, save-confirm)    │   CrewAI Flow  (flow.py)           │
       │                               │                                   │
       │   ToolForgeInteraction         │  decompose ─▶ reuse_or_plan ─▶ gate │
       └───────── protocol ─────────────┤      │            │           │   │
                                        │      │            │        run ×N │
                                        │      ▼            ▼           ▼   │
                                        │   LLM agents   Snowflake   Composio│
                                        │  (Planner,     registry    toolkits│
                                        │   Decomposer,  semantic    + remote│
                                        │   Builder,     search +    sandbox │
                                        │   Validator)   save        (Workbench)
                                        └───────────────────────────────────┘
```

**The request lifecycle, and where each system appears:**

| Stage | Engine step | External system | What the TUI shows / does |
|---|---|---|---|
| 1. Decompose | `decompose` | **LLM** (CrewAI agent) | Status: "Decomposing request…" |
| 2. Reuse search | `reuse_or_plan` | **Snowflake** — vector search over the tool registry produces `subtask.matches` | For each sub-task with matches, the TUI raises the **pick-tool modal** |
| 3. Route | `reuse_or_plan` → `plan()` | **LLM** decides `composio` / `build` / `needs_connection` | Status: "Planning sub-task N…" |
| 4. Gate | `gate` / `report_blocked` | **Composio** — `needs_connection` means a toolkit isn't connected | The TUI shows a **blocked screen** listing toolkits to connect |
| 5. Build + validate | `run_subtask` → `_resolve_tool` | **Composio** (toolkit discovery) + **Composio Workbench** (remote sandbox validates code tools) | Status: "Building / validating sub-task N…" |
| 6. Execute | `run_subtask` → `execute_tool` | **Composio** fires the plan *only if* `ALLOW_COMPOSIO_EXECUTION` is on; otherwise the prepared plan is returned | Status badge shows **LIVE** vs **DRY-RUN** |
| 7. Save | `run_subtask` → `confirm_save` | **Snowflake** — a confirmed tool is written back to the registry | The TUI raises the **save-confirm modal** |
| 8. Finish | `finish` | — | The TUI renders the final `ToolForgeState` (plan + result) |

The three things worth restating, because they shape the UI:

- **CrewAI** owns control flow. `Flow.kickoff()` is **blocking and synchronous**
  (confirmed in `docs_crew/concepts/flows.md`). That is the entire reason for
  the thread-worker bridge in section 6.
- **Snowflake** is the memory. Its search results become `subtask.matches` —
  the raw material for the pick-tool modal — and `save_tool` is the write path
  behind save-confirm.
- **Composio** is the hands. It supplies toolkits, runs the validation sandbox,
  and is the reason a run can be *blocked* (`needs_connection`) or *dry-run*
  (`ALLOW_COMPOSIO_EXECUTION` off). The TUI surfaces both states; it never
  changes them.

---

## 3. The integration seam (the one contract that matters)

Everything the TUI does hangs off this protocol, which already exists:

```python
# src/toolforge/interaction.py — unchanged
@runtime_checkable
class ToolForgeInteraction(Protocol):
    def pick_tool(self, query: str, matches: list[ToolMatch]) -> ToolRecord | None: ...
    def confirm_save(self, tool: ToolRecord, result: str) -> bool: ...
```

The TUI adds one new implementation, `TuiInteraction`, and the engine is invoked
exactly as the CLI invokes it:

```python
state = run_toolforge(request, interaction=TuiInteraction(app))
```

No engine file changes. The protocol is the whole API surface between the TUI
and ToolForge.

---

## 4. File structure

A new self-contained package, parallel to the engine. Nothing else moves.

```
src/toolforge/
  tui/
    __init__.py
    __main__.py          # `python -m toolforge.tui` — entry point
    app.py               # ToolForgeApp(App) — root app, layout, the engine worker
    interaction.py       # TuiInteraction — implements ToolForgeInteraction
    messages.py          # custom Textual Messages — RunStarted, RunFinished, RunFailed,
                         #   SubTaskDiscovered, SubTaskResolved, SubTaskExecuted,
                         #   PromptTimedOut (and EngineEvent forward-decl for Phase 9)
    screens/
      __init__.py
      pick_tool.py        # PickToolScreen(ModalScreen[ToolRecord | None])
      confirm_save.py     # ConfirmSaveScreen(ModalScreen[bool])
      blocked.py          # BlockedScreen — needs_connection report
    widgets/
      __init__.py
      request_bar.py      # the input row
      plan_view.py        # renders RequestPlan / sub-tasks + routes
      result_view.py      # renders the final joined result
    styles.tcss          # Textual CSS
```

Each file stays small and single-purpose (per the project's many-small-files
rule). `app.py` is the only file that touches both Textual and the engine.

---

## 5. Key components

### 5.1 `ToolForgeApp(App)` — the root app

Responsibilities, and nothing more:

- Lay out the screen (section 8).
- Validate config on mount (`config.validate(...)`), failing into a friendly
  error screen instead of a traceback.
- Take a request from the input bar and hand it to the engine worker.
- Hold a reactive `is_running` flag that disables the input and shows a
  `LoadingIndicator` while a run is in flight.
- Handle the custom messages posted by the worker (`RunStarted`, `RunFinished`,
  `RunFailed`) and update `plan_view` / `result_view` accordingly.
- Own key bindings: `enter` to submit, `ctrl+c` / `q` to quit.

### 5.2 The engine worker — running blocking code without freezing the UI

`Flow.kickoff()` blocks. Calling it on Textual's event-loop thread would freeze
the entire UI. Textual's answer is a **thread worker** (`docs_textual/guide/workers.md`):

```python
# app.py (shape, not final code)
@work(thread=True, exclusive=True)
def run_engine(self, request: str) -> None:
    """Runs on a background thread. The Flow blocks here, the UI stays live."""
    self.post_message(RunStarted(request))
    try:
        state = run_toolforge(request, interaction=TuiInteraction(self))
    except ConfigError as exc:
        self.post_message(RunFailed(f"Configuration error: {exc}"))
    except Exception as exc:                       # surface, never crash the UI
        self.post_message(RunFailed(str(exc)))
    else:
        self.post_message(RunFinished(state))
```

Results flow back as **thread-safe messages** (`post_message`), handled by
`on_run_finished` / `on_run_failed` on the app.

`exclusive=True` would let a second submission replace an in-flight run — but a
**Textual thread worker cannot be force-killed**: cancellation only sets a flag,
and a thread blocked inside `Flow.kickoff()` keeps running until the call
returns. So for v1 the app **disables the request input for the duration of a
run** (the reactive `is_running` flag). Only one run ever exists at a time;
mid-run replacement and the orphaned-modal hazard it creates (section 6) are
simply not reachable. `exclusive=True` stays as defence-in-depth, not as the
cancellation mechanism. Real cancellation is deferred — see Phase 8.

### 5.3 `TuiInteraction` — the bridge

This is the heart of the design. It implements `ToolForgeInteraction`, so its
methods are called **from the worker thread, synchronously**, by the engine —
and it must return a value the blocking Flow can keep running on. See section 6.

### 5.4 Modal screens — the two prompts as UI

- `PickToolScreen(ModalScreen[ToolRecord | None])` — lists the registry matches;
  `dismiss(tool)` on selection, `dismiss(None)` on "build fresh".
- `ConfirmSaveScreen(ModalScreen[bool])` — shows the tool and its result;
  `dismiss(True)` / `dismiss(False)`.
- `BlockedScreen` — not a prompt; an informational screen for the
  `needs_connection` outcome.

`ModalScreen[T]` with `dismiss(value: T)` is Textual's built-in
"modal that returns a value" mechanism (`docs_textual/api/screen.md`).

### 5.5 Display widgets

- `plan_view` — a `DataTable` (or styled `Static` list): one row per sub-task,
  showing index, description, route (`reused` / `composio` / `build`), and a
  live status cell.
- `result_view` — a `Markdown` or `RichLog` widget rendering `state.result`.

---

## 6. The threading bridge — how prompts cross from worker to UI

This is the only non-obvious part of the whole design, so it gets its own
section.

**The problem.** The engine calls `interaction.pick_tool(...)` on the **worker
thread** and blocks waiting for a return value (the synchronous Flow cannot
continue without it). But Textual widgets and screens may only be touched on the
**event-loop (main) thread**. The worker therefore must: (a) ask the main thread
to show a modal, and (b) block itself until the user answers.

**The solution.** A `threading.Event` plus `App.call_from_thread`.

- `App.call_from_thread(fn, ...)` runs `fn` on the main thread and blocks the
  caller until `fn` returns (`docs_textual/api/app.md`,
  `docs_textual/guide/workers.md`).
- `push_screen(screen, callback)` mounts a screen and registers `callback` to
  receive the screen's dismiss value when it closes.

Combining them:

```python
# tui/interaction.py (shape, not final code)
import threading

# Cap on how long the worker will block for a human answer. Long enough for a
# slow human; short enough that a never-firing callback (mount failure, app
# shutdown, orphan modal) does not hang the worker — and the app — forever.
_PROMPT_TIMEOUT_SECONDS = 15 * 60


class _Cancelled(Exception):
    """Raised inside the worker when the app is shutting down or the modal was
    dismissed without an answer (e.g. orphaned during a forced cancel)."""


class TuiInteraction:
    """ToolForgeInteraction backed by Textual modal screens.

    Each method is called on the engine worker thread and blocks it until the
    user answers on the UI thread — exactly the contract the synchronous Flow
    expects.
    """

    def __init__(self, app: "ToolForgeApp") -> None:
        self._app = app
        # Serialises modal prompts. The Flow today asks one question at a time
        # (see "Concurrency assumption" below), but the ToolForgeInteraction
        # protocol does NOT enforce that. The lock makes the bridge tolerant of
        # a future engine that calls pick_tool / confirm_save from parallel
        # sub-tasks: concurrent prompts queue instead of corrupting each other.
        self._modal_lock = threading.Lock()

    def pick_tool(self, query, matches):
        if not matches:
            return None                            # nothing to offer — build fresh
        self._app.post_message(SubTaskDiscovered(query))   # fill plan_view live
        return self._ask(PickToolScreen(query, matches))

    def confirm_save(self, tool, result):
        return self._ask(ConfirmSaveScreen(tool, result))

    def _ask(self, screen):
        """Show a modal on the UI thread; block this thread for the answer."""
        with self._modal_lock:
            answered = threading.Event()
            holder: dict = {"value": None}

            def show() -> None:                    # runs on the main thread
                def on_dismiss(value) -> None:
                    holder["value"] = value
                    answered.set()
                # Track the active modal so the app can pop it on shutdown /
                # forced cancel — see "Orphaned modals" below.
                self._app.register_active_modal(screen, answered)
                self._app.push_screen(screen, on_dismiss)

            self._app.call_from_thread(show)       # mount, return fast
            if not answered.wait(timeout=_PROMPT_TIMEOUT_SECONDS):
                # No answer arrived in the budget — treat as a safe non-answer
                # so the worker unblocks instead of pinning the UI forever. The
                # app logs and surfaces this as a failed run.
                self._app.post_message(PromptTimedOut(screen))
                raise _Cancelled("prompt timed out")
            self._app.clear_active_modal(screen)
            if holder["value"] is _SHUTDOWN_SENTINEL:
                raise _Cancelled("app shutting down")
            return holder["value"]
```

**Why this is safe and simple:**

- `call_from_thread(show)` returns as soon as the modal is *mounted* — it does
  not wait for the user. The actual wait is a plain `threading.Event.wait()`,
  which is exactly what the blocking Flow wants.
- `dismiss(value)` on the main thread fires `on_dismiss`, which sets the event;
  the worker wakes and returns the value into the Flow. One direction, one
  value, no shared mutable state beyond the one-shot `holder`.
- The `_Cancelled` exception bubbles up out of `pick_tool` / `confirm_save`,
  crashes the Flow's current step with a clear cause, and is caught by the
  worker's `except Exception` — which posts `RunFailed`. The UI stays alive.

**Concurrency assumption — documented, then defended.** Today the Flow asks
exactly one question at a time: `pick_tool` is called once per sub-task inside
`reuse_or_plan`'s serial loop; `confirm_save` once per freshly built sub-task
inside `run_subtask`. The worker blocks fully between calls, so two modals are
never *intended* to be open at once. But the `ToolForgeInteraction` protocol
does not enforce that, and a future engine refactor (e.g. running independent
sub-tasks in parallel) would silently break the bridge. The `_modal_lock`
serialises prompts at the bridge layer, so concurrent calls queue instead of
fighting over a shared `holder`. Cheap insurance against an invariant that
lives on the engine side.

**Timeout — no infinite waits.** `answered.wait()` is bounded by
`_PROMPT_TIMEOUT_SECONDS`. If the callback never fires — a mount failure, an
app shutting down underneath the worker, or an orphaned modal that section 5.2
should have made unreachable but in principle hasn't — the worker raises
`_Cancelled`, the run is marked failed, and the UI never hangs. The exact
budget is a knob (default 15 min, plenty for a human; tune if needed).

**Orphaned modals — actively closed, not assumed away.** A v1 run cannot be
replaced mid-flight (section 5.2), so an orphaned modal *should* not arise.
But it can still happen on **app shutdown** (the user presses `q` while a
modal is up) and would arise on any **future cancellation path**. The app
therefore tracks the currently-shown bridge modal via
`register_active_modal(screen, answered_event)` and on `App.on_unmount` (or any
future "force-cancel-current-run" action) it:
1. `pop_screen()`s the tracked modal on the main thread, and
2. sets `holder["value"] = _SHUTDOWN_SENTINEL` and `answered.set()` so the
   waiting worker thread unblocks immediately and raises `_Cancelled` instead
   of staring at a dead event.

Net effect: there is **no path that leaves a modal stuck on screen or a worker
pinned on a dead event** — not via timeout, not via shutdown, not via a future
cancel button.

This avoids CrewAI's `@human_feedback` / `Flow.from_pending` / `resume`
pause-and-resume machinery entirely. That machinery (documented in
`docs_crew/learn/human-feedback-in-flows.md`) is built for *out-of-process*
feedback — webhooks, Slack, email — where the process may exit between question
and answer. A TUI is **in-process**: the worker thread can simply block. Using
the existing `ToolForgeInteraction` seam is smaller, needs zero engine changes,
and keeps the two decisions as typed values (`ToolRecord | None`, `bool`) rather
than free-text feedback an LLM has to re-interpret.

---

## 7. How each user prompt surfaces

### 7.1 Pick-tool (reuse a cached tool)

1. `reuse_or_plan` calls `search_tool(...)` → Snowflake returns up to 3
   `ToolMatch` objects on `subtask.matches`.
2. Engine (worker thread) calls `interaction.pick_tool(description, matches)`.
3. `TuiInteraction._ask` mounts `PickToolScreen` on the UI thread; the worker
   blocks.
4. `PickToolScreen` shows the sub-task description and a selectable list — each
   row: tool name, similarity score, description — plus a "Build fresh" option.
5. User selects a row → `dismiss(match.tool)`; or picks "Build fresh" /
   presses Esc → `dismiss(None)`.
6. The value returns through the bridge; the engine sets `from_cache` and
   continues.

If `matches` is empty, `pick_tool` returns `None` immediately — **no modal**,
no interruption.

### 7.2 Save-confirm (save a freshly built tool)

1. After a freshly built tool runs successfully (`_executed_ok`), `run_subtask`
   calls `interaction.confirm_save(tool, result)`.
2. `ConfirmSaveScreen` shows the tool's name, type, description, and its run
   output, with **Save** / **Don't save** buttons.
3. `dismiss(True)` → engine calls `save_tool(tool)` (writes to Snowflake) and
   sets `subtask.saved = True`; `dismiss(False)` → nothing saved.

Reused tools and failed runs never reach this prompt — that gate lives in the
engine (`not subtask.from_cache and _executed_ok(...)`), and the TUI inherits it
for free.

### 7.3 Blocked (needs_connection) — informational, not a prompt

If the `gate` router returns `"blocked"`, `report_blocked` writes a message into
`state.result` and nothing executes. `RunFinished` carries that state.

**Detection is structural, never textual.** The app inspects each sub-task's
routing and treats the run as blocked iff:

```python
blocked = any(
    st.routing is not None and st.routing.route == "needs_connection"
    for st in state.plan.subtasks
)
```

It then collects `set().union(*(st.routing.missing_toolkits for st in ...))`
and shows `BlockedScreen` listing those toolkits with a pointer to the Composio
dashboard. The engine's `state.result` text is rendered in `result_view`
verbatim — but it is never parsed for control flow. Sniffing prose ("does
'blocked' appear in `result`?") is exactly the brittle coupling
`subtask.routing.route` exists to avoid.

---

## 8. Screen layout

A single primary screen; modals overlay it.

```
┌─ ToolForge ───────────────────────────────────────── DRY-RUN ─┐  Header
│                                                                │
│  Request:  [ convert this CSV to JSON________________ ] [Run]  │  request_bar
│                                                                │
├────────────────────────────────────────────────────────────────┤
│  Plan                                                           │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │ #  Description                 Route      Status          │  │  plan_view
│  │ 1  parse the CSV text          build      ✓ done          │  │  (DataTable)
│  │ 2  serialise rows to JSON      reused     ⟳ running        │  │
│  └──────────────────────────────────────────────────────────┘  │
├────────────────────────────────────────────────────────────────┤
│  Result                                                         │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │  [{"name": "...", ...}]                                   │  │  result_view
│  │                                                            │  │  (Markdown)
│  └──────────────────────────────────────────────────────────┘  │
│                                                                  │
├────────────────────────────────────────────────────────────────┤
│  enter Run   q Quit                                             │  Footer
└──────────────────────────────────────────────────────────────────┘

   ── overlaid when the engine asks a question ──
   ┌─ Reuse a tool? ──────────────────────────────┐
   │  Sub-task: "serialise rows to JSON"          │
   │                                              │
   │  > [1] json_serialiser     similarity 0.71   │   PickToolScreen
   │       Serialise a list of dicts to JSON      │   (ModalScreen)
   │    [2] dict_dumper         similarity 0.52   │
   │                                              │
   │  [ Reuse selected ]   [ Build fresh ]        │
   └──────────────────────────────────────────────┘
```

The header carries a **LIVE / DRY-RUN** badge read from
`config.ALLOW_COMPOSIO_EXECUTION`, so the operator always knows whether Composio
actions will actually fire.

Styling lives in `styles.tcss` (Textual CSS, referenced via `CSS_PATH`), keeping
layout and colour out of the Python.

### 8.1 Terminal size and resize

- **Designed-for size:** 100 cols × 30 rows. Comfortable on any standard
  terminal.
- **Minimum supported size:** **80 cols × 24 rows** (the classic VT100 floor).
  Below that, modals can clip and `plan_view` columns truncate uselessly.
- **Reflow:** Textual reflows automatically — `request_bar` is a single row,
  `plan_view` and `result_view` are flex regions that share the remaining
  vertical space (declared in `styles.tcss`). Long sub-task descriptions
  ellipsise inside `plan_view`; `result_view` scrolls. No fixed pixel sizes.
- **Below-minimum behaviour:** `ToolForgeApp.on_resize` checks
  `self.size.width >= 80 and self.size.height >= 24`. If the terminal drops
  below either floor the app pushes a non-modal `TooSmallScreen` that displays
  the required size and the current size, blocking interaction (but not the
  in-flight worker — a running engine keeps running). On resize back to the
  minimum the screen pops automatically.
- **Modals fit the floor:** `PickToolScreen` / `ConfirmSaveScreen` /
  `BlockedScreen` are sized in CSS as a fraction of viewport (`width: 80%;
  max-width: 90`); the matches list inside `PickToolScreen` is itself
  scrollable, so even 80×24 with three long-description matches renders
  cleanly.

---

## 9. Live progress — filling the plan table row by row

An empty `plan_view` that only populates at the end of a run feels broken — the
operator cannot tell the difference between "working" and "hung". The TUI needs
to show forward motion. Three layers, each adding more fidelity at a higher
cost:

### Layer 1 — coarse "I'm alive" (always on, no engine change)

A `LoadingIndicator` and a status line ("Running…") in the header while the
worker is alive. Costs nothing, ships from day one. Insufficient on its own.

### Layer 2 — per-sub-task rows from the bridge (no engine change)

`TuiInteraction.pick_tool` is called by `reuse_or_plan` **for every sub-task,
unconditionally** (see `flow.py`'s `reuse_or_plan` loop — it calls
`interaction.pick_tool(...)` for each `subtask`, regardless of whether matches
exist). The TUI exploits that:

- On entry to each `pick_tool` call, the bridge `post_message(SubTaskDiscovered(query))`
  (see the `pick_tool` body in section 6). The app appends a `plan_view` row
  with status `"planning…"`.
- When `pick_tool` returns, the bridge `post_message(SubTaskResolved(query, picked))`
  → row status flips to `"reused"` or `"routing…"`.
- On `confirm_save`, a `SubTaskExecuted` message flips the row to `"done"`.

Net effect: rows appear during the planning phase rather than after the run,
and the table is never blank for more than the decompose step. Still no engine
change.

### Layer 3 — true per-step status (small engine hook, later)

Layers 1+2 cover "is something happening" and "which sub-tasks exist". They do
**not** distinguish "building", "validating retry 2/3", "executing" inside a
single sub-task's `run_subtask`. For that, the engine has to emit events.

The smallest possible change: `run_toolforge(request, interaction=..., on_event=None)`
gains a third optional parameter — a `Callable[[EngineEvent], None]` defaulting
to a no-op — that the Flow calls at well-defined points
(`subtask_started`, `building`, `validating`, `executing`, `subtask_finished`).
The TUI passes a callback that `post_message`s; non-TUI callers (CLI, tests)
ignore it. Strictly additive, ~20 lines of engine change.

Alternative: subscribe to CrewAI's event bus instead of adding our own hook.
Cheaper engine change, noisier surface — the bus emits everything, the TUI
would have to filter. Decision deferred to Phase 9.

### What ships when

- **Phase 3** ships Layer 1.
- **Phase 4 / 5** ship Layer 2 (the bridge already posts messages — the only
  app work is consuming them into `plan_view`).
- **Phase 9** is Layer 3, and is the *only* part of the TUI that touches the
  engine.

---

## 10. Entry point and dependencies

- **Run it:** `python -m toolforge.tui` (a `tui/__main__.py` that constructs and
  runs `ToolForgeApp`). `cli.py` and `python -m toolforge` stay exactly as they
  are — the TUI is a second, parallel entry point.
- **Dependency:** add `textual` to `pyproject.toml` `dependencies` and to
  `requirements.txt`. No other new dependency.
- **Config:** the TUI reuses `config.validate(...)`; on a missing variable it
  shows the `ConfigError` message on a clean error screen instead of crashing.

---

## 11. What changes in existing code

| File | Change |
|---|---|
| `src/toolforge/tui/**` | **New** — the entire TUI package |
| `pyproject.toml` | Add `textual` to `dependencies` |
| `requirements.txt` | Add `textual` |
| Engine (`flow.py`, `interaction.py`, `executor.py`, `state.py`, `agents/`, `registry/`, …) | **None** for Phases 1–8. Phase 9 adds one optional `on_event` callable parameter (~20 lines, default no-op) to enable Layer 3 live progress. |
| `cli.py`, `tests/` | **None** |

The `ToolForgeInteraction` protocol was built for this. The TUI takes the seam
that already exists and, for the first eight phases, adds nothing to the
engine's surface.

---

## 12. Build phases

Each phase is independently shippable: the app launches and is useful at the
end of every phase, even if subsequent phases are never built. Phases 1–8 leave
the engine untouched. Only Phase 9 (optional) touches it.

Every phase lists what it ships, what it depends on, what it changes outside
`src/toolforge/tui/`, what its exit criteria are, and its rough cost.

### Phase 1 — Skeleton app (1–2 hours)

- **Ships:** `tui/app.py`, `tui/__main__.py`, `tui/styles.tcss`. A
  `ToolForgeApp` with header, footer, the request input bar, a placeholder
  plan area, a placeholder result area, and key bindings (`enter`, `q`,
  `ctrl+c`).
- **Out of `tui/`:** `pyproject.toml` and `requirements.txt` gain `textual`.
- **Exit:** `python -m toolforge.tui` opens the UI, accepts keystrokes, and
  quits cleanly. No engine call yet.

### Phase 2 — Engine worker, end-to-end with `NonInteractive` (2–3 hours)

- **Ships:** the `@work(thread=True)` worker calling
  `run_toolforge(request, interaction=NonInteractive())`; `RunStarted` /
  `RunFinished` / `RunFailed` messages; the `is_running` reactive that
  disables the input mid-run; a `LoadingIndicator` in the header (Layer 1
  progress). On `RunFinished`, `plan_view` and `result_view` render the final
  `ToolForgeState`.
- **Out of `tui/`:** none.
- **Exit:** a real request runs end-to-end against the engine, the plan and
  result render, errors surface as a failed-run banner rather than a crash.
  The TUI is now a functional headless front end, no prompts yet.

### Phase 3 — The threading bridge (2–3 hours)

- **Ships:** `tui/interaction.py` with `TuiInteraction`, the `_modal_lock`,
  the `_PROMPT_TIMEOUT_SECONDS` timeout, `_Cancelled`, the
  `register_active_modal` / `clear_active_modal` hooks on the app, and the
  `_SHUTDOWN_SENTINEL` / unmount path. A throwaway `EchoModalScreen` proves a
  modal can return a value into the blocked worker.
- **Out of `tui/`:** none.
- **Exit:** an automated test (Textual `run_test()` pilot) shows: a worker
  starts → bridge mounts a modal → user dismisses with a value → worker
  unblocks with that value. A separate test covers the timeout path. A third
  covers app-unmount-while-modal-open (worker receives `_Cancelled`, no
  pinned thread).

### Phase 4 — `PickToolScreen` and Layer-2 plan rows (2–3 hours)

- **Ships:** `tui/screens/pick_tool.py`. Lists `ToolMatch` rows with name,
  similarity score, description; "Build fresh" and "Reuse selected" buttons;
  keyboard nav (`↑`/`↓` + `enter`, `esc` for build fresh). `TuiInteraction`
  wires `pick_tool` and posts `SubTaskDiscovered` / `SubTaskResolved` (Layer 2)
  so `plan_view` fills row-by-row during the planning phase.
- **Out of `tui/`:** none.
- **Exit:** running a request whose registry hits something prompts for
  reuse; building fresh and reusing both work. `plan_view` rows appear
  incrementally — never empty for more than the decompose step.

### Phase 5 — `ConfirmSaveScreen` (1–2 hours)

- **Ships:** `tui/screens/confirm_save.py`. Shows tool name, type,
  description, and the run result. `Save` / `Don't save` buttons. Wires
  `confirm_save`. Posts `SubTaskExecuted` so `plan_view` status flips to
  `done` / `saved`.
- **Out of `tui/`:** none.
- **Exit:** a freshly built tool that runs successfully prompts to save; both
  outcomes round-trip to Snowflake / no-op correctly.

### Phase 6 — `BlockedScreen` and structural detection (1 hour)

- **Ships:** `tui/screens/blocked.py`. The app inspects
  `subtask.routing.route == "needs_connection"` (never `state.result` text),
  collects `missing_toolkits`, and shows the blocked screen. The screen
  points to the Composio dashboard.
- **Out of `tui/`:** none.
- **Exit:** a request that needs an un-connected toolkit shows the blocked
  screen, lists the toolkits, and does not show a partial plan or result.

### Phase 7 — Resize, styling, error screen, polish (2–3 hours)

- **Ships:** `tui/styles.tcss` final pass; the LIVE/DRY-RUN header badge
  driven by `config.ALLOW_COMPOSIO_EXECUTION`; `TooSmallScreen` triggered by
  `on_resize` below 80×24; a friendly error screen for `ConfigError` raised
  during mount; consistent modal sizing (section 8.1).
- **Out of `tui/`:** none.
- **Exit:** the UI looks intentional, behaves under resize, fails missing-
  config cleanly, and renders the LIVE / DRY-RUN state of the engine.

### Phase 8 — Tests and the first release of v1 (2–3 hours)

- **Ships:** unit tests for `TuiInteraction` (lock serialises, timeout
  raises, shutdown unblocks); Textual `run_test()` pilots for each modal and
  the blocked screen; a happy-path pilot that drives a fake-`Flow` end-to-end.
- **Out of `tui/`:** `tests/test_tui*.py`.
- **Exit:** `pytest` green; the v1 TUI ships. Engine still untouched. This is
  the natural stopping point — every concern from the review is resolved at
  v1.

### Phase 9 — Layer-3 live progress (engine hook, optional, ~half-day)

- **Ships:** `run_toolforge` (and `ToolForgeFlow.kickoff` plumbing) gain an
  optional `on_event: Callable[[EngineEvent], None] | None = None` parameter,
  defaulting to a no-op. Events emitted at: end of `decompose`,
  start/end of each `run_subtask`, each build retry, each validation result,
  each execute. The TUI passes a callback that posts a Textual message; the
  CLI and tests pass nothing and see zero behaviour change. `plan_view`
  status cells now update in real time at sub-task granularity.
- **Out of `tui/`:** `src/toolforge/flow.py` (add the parameter, thread it
  through), `src/toolforge/state.py` (new tiny `EngineEvent` model),
  `src/toolforge/cli.py` (no-op — does not pass `on_event`),
  `tests/test_flow.py` (one new test that the callback fires).
- **Exit:** live status visible during a real run; existing tests still
  green; the new event model is documented.

### Phase 10 — Stretch, only if needed

- **Run history pane:** a scrollable list of past requests in this session,
  selectable to re-render their plan/result. Pure TUI work.
- **Mid-run cancellation:** a `ctrl+x` action that cooperatively cancels the
  current run. Requires the engine to expose a cancellation hook (the
  thread-worker cannot be force-killed) — likely shares plumbing with
  Phase 9's `on_event`.
- **Connection helper:** for `needs_connection`, launch the Composio CLI /
  open a browser to the toolkit's connect page. Composio integration work,
  not Textual.

---

## 13. Open questions

- **Run history.** Keep one run on screen, or a scrollable history of past
  requests? Phases 1–9: one run. History is Phase 10.
- **Mid-run cancellation.** Phases 1–9 disable the input mid-run (see section
  5.2) so cancellation is not reachable. A cooperative cancel via an engine
  hook is Phase 10.
- **Layer-3 progress source.** Engine `on_event` callback vs. CrewAI event
  bus. Phase 9 will pick one and commit; the bridge (section 6) and Layer 2
  (section 9) are unaffected either way.
