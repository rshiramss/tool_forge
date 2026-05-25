"""The root Textual application — Phases 1 → 4.

Phase 4 turns ``plan_view`` into a live ``DataTable``: one row per sub-task,
appended the moment ``TuiInteraction.pick_tool`` discovers the sub-task and
updated when the user answers the reuse prompt. This is "Layer-2" progress —
no engine change, just exploitation of the fact that ``reuse_or_plan`` calls
``pick_tool`` once per sub-task unconditionally (see buildtui §9.2).

The engine worker now uses ``TuiInteraction``: registry hits surface as a
``PickToolScreen`` modal that returns a ``ToolRecord`` (reuse) or ``None``
(build fresh) into the blocked worker thread.

Errors (including ``ConfigError``) still surface as a failed-run banner
instead of crashing the app — the UI stays alive across failures.
"""

import threading
from typing import Any

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.reactive import reactive
from textual.screen import ModalScreen
from textual.widgets import (
    DataTable,
    Footer,
    Header,
    Input,
    LoadingIndicator,
    Static,
)
from textual.widgets.data_table import RowKey

from toolforge import config
from toolforge.config import ConfigError
from toolforge.flow import run_toolforge
from toolforge.state import ToolForgeState
from toolforge.tui.interaction import _SHUTDOWN_SENTINEL, TuiInteraction
from toolforge.tui.screens.blocked import BlockedScreen
from toolforge.tui.screens.config_error import ConfigErrorScreen
from toolforge.tui.screens.too_small import TooSmallScreen
from toolforge.tui.messages import (
    RunFailed,
    RunFinished,
    RunStarted,
    SubTaskDiscovered,
    SubTaskExecuted,
    SubTaskResolved,
)

# Minimum supported terminal size (cells). Below this, modals clip and the
# DataTable columns truncate uselessly — see buildtui §8.1.
_MIN_WIDTH = 80
_MIN_HEIGHT = 24

# Config sections the engine touches. Validated once on mount so a missing
# variable shows on a clean error screen rather than at the first ``require``
# call deep inside a run.
_REQUIRED_CONFIG_SECTIONS = ("composio", "openai", "snowflake")

# Placeholder copy shown before any request has been submitted. Centralised
# so the plan and result panels stay in lockstep across phases.
_NO_RUN_YET = "(no run yet)"
_RUNNING_PLACEHOLDER = "(running…)"
_NO_RESULT = "(no result)"

# Single-character status glyphs in the plan_view "status" column. Kept short
# so the table fits on the 80-col minimum supported terminal.
_STATUS_PLANNING = "⟳ planning"
_STATUS_REUSED = "✓ from cache"
_STATUS_ROUTING = "⋯ routing"
_STATUS_DONE = "✓ done"
_STATUS_SAVED = "✓ saved"


class _Panel(Static):
    """A bordered, titled placeholder panel.

    Phase 7 replaces the result panel with a ``Markdown`` widget. Until then
    the result panel is a simple text holder. The plan panel is a
    ``DataTable`` as of Phase 4 — this class is now used for the result
    panel only.
    """


def _route_for(subtask) -> str:
    """Return a short, human-readable route label for a finalised sub-task."""
    if subtask.from_cache:
        return "reused"
    if subtask.routing is not None:
        return subtask.routing.route
    return "?"


class ToolForgeApp(App):
    """Root TUI application."""

    CSS_PATH = "styles.tcss"
    SUB_TITLE = "self-extending tool agent"

    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("ctrl+c", "quit", "Quit", show=False),
    ]

    # True while the engine worker is in flight. The watcher disables the
    # input and toggles the loading indicator — one source of truth for "busy".
    is_running: reactive[bool] = reactive(False)

    # Phase 3: the bridge-owned modal currently on screen, plus the
    # ``threading.Event`` / ``holder`` the waiting worker is sitting on.
    # ``None`` when no bridge modal is active. The single-slot design is
    # enforced by ``TuiInteraction._modal_lock`` — only one bridge modal can
    # be in flight at a time.
    _active_modal: (
        tuple[ModalScreen[Any], threading.Event, dict[str, Any]] | None
    ) = None

    # Phase 4: queue of plan_view rows added by ``SubTaskDiscovered`` and
    # awaiting a matching ``SubTaskResolved``. The engine processes sub-tasks
    # serially, so a FIFO queue is enough to pair each Resolved with the
    # oldest pending Discovered. Reset on every RunStarted.
    _planning_rows: list[RowKey]

    # Phase 5: rows that were Resolved with picked=None (i.e. routed to a
    # build / composio plan rather than reused). These are the candidates for
    # ``SubTaskExecuted`` — the engine calls ``confirm_save`` for any of them
    # that build and run successfully, in sub-task order. FIFO pairing again.
    _routed_rows: list[RowKey]

    def __init__(self) -> None:
        super().__init__()
        self._planning_rows = []
        self._routed_rows = []
        # Track which polish-time screens we have pushed so on_resize /
        # on_mount don't stack duplicates. ``too_small`` flips with the
        # terminal size; ``config_error`` is mounted at most once.
        self._too_small_screen: TooSmallScreen | None = None
        self._config_error_shown = False
        # The title carries the LIVE / DRY-RUN badge. Cached on construction
        # so the value the user sees matches what was true at app start
        # (changing the env mid-session would be confusing — restart instead).
        self._live_mode: bool = bool(config.ALLOW_COMPOSIO_EXECUTION)

    # --- title / header --------------------------------------------------

    @property
    def _title_with_badge(self) -> str:
        # Phase 7: the header reads ``ToolForge — LIVE`` (real Composio
        # actions will fire) or ``ToolForge — DRY-RUN`` (Executor returns
        # the prepared plan). Matches the contract in config.py.
        badge = "LIVE" if self._live_mode else "DRY-RUN"
        return f"ToolForge — {badge}"

    # --- layout ----------------------------------------------------------

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        yield Input(
            placeholder="Describe what you want — press Enter to submit",
            id="request",
        )
        yield LoadingIndicator(id="loading")
        plan_table = DataTable(
            id="plan",
            cursor_type="row",
            zebra_stripes=True,
            show_header=True,
        )
        plan_table.border_title = "Plan"
        yield Vertical(
            plan_table,
            self._build_panel("Result", _NO_RUN_YET, panel_id="result"),
            id="body",
        )
        yield Footer()

    @staticmethod
    def _build_panel(title: str, body: str, *, panel_id: str) -> _Panel:
        """Create a titled panel — the title rides on the panel's border."""
        panel = _Panel(body, id=panel_id)
        panel.border_title = title
        return panel

    def on_mount(self) -> None:
        """Initial focus + DataTable columns + polish-screen wiring.

        Reactive defaults do not fire the watcher on mount, so the indicator's
        initial display must be set here explicitly. The DataTable columns
        are added with string keys so ``update_cell(row_key, "status", ...)``
        is readable at the call site.

        Phase 7 additions:

        * Set the header title with the LIVE / DRY-RUN badge.
        * Validate config; on ``ConfigError`` push a friendly error screen
          rather than letting the engine raise mid-run with no UI explanation.
        """
        self.title = self._title_with_badge
        self.query_one("#request", Input).focus()
        self.query_one("#loading", LoadingIndicator).display = False
        plan = self.query_one("#plan", DataTable)
        plan.add_column("#", key="index", width=3)
        plan.add_column("Sub-task", key="description")
        plan.add_column("Route", key="route", width=10)
        plan.add_column("Status", key="status", width=14)
        self._validate_config_or_show_error()

    # --- config validation (Phase 7) -------------------------------------

    def _validate_config_or_show_error(self) -> None:
        try:
            config.validate(*_REQUIRED_CONFIG_SECTIONS)
        except ConfigError as exc:
            self._config_error_shown = True
            self.push_screen(ConfigErrorScreen(str(exc)))

    # --- request submission ---------------------------------------------

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """Kick off an engine run for the submitted request.

        Empty submissions are ignored. Re-submission while a run is in flight
        is silently ignored as well — the input is disabled by the
        ``is_running`` watcher, but this guard makes the contract explicit.
        """
        request = event.value.strip()
        if not request or self.is_running:
            return
        event.input.value = ""
        self.run_engine(request)

    # --- the engine worker ----------------------------------------------

    @work(thread=True, exclusive=True)
    def run_engine(self, request: str) -> None:
        """Run one ``run_toolforge`` call on a background thread.

        The synchronous Flow blocks here; the UI stays live because this runs
        off the event loop. Results flow back as thread-safe ``post_message``
        calls — never as direct widget access (see Textual workers guide,
        "Posting messages" section).

        Phase 4 swaps ``NonInteractive`` for ``TuiInteraction``: registry hits
        now surface the ``PickToolScreen`` modal, which dismisses with the
        chosen ``ToolRecord`` (reuse) or ``None`` (build fresh).

        ``ConfigError`` is caught separately so its message reads cleanly —
        every other exception is rendered as-is so the operator can debug.
        """
        self.post_message(RunStarted(request))
        try:
            state = run_toolforge(request, interaction=TuiInteraction(self))
        except ConfigError as exc:
            self.post_message(RunFailed(f"Configuration error: {exc}"))
        except Exception as exc:  # surface, never crash the UI
            self.post_message(RunFailed(str(exc)))
        else:
            self.post_message(RunFinished(state))

    # --- worker message handlers (UI thread) -----------------------------

    def on_run_started(self, event: RunStarted) -> None:
        self.is_running = True
        # Show the current request as the header sub-title — keeps the plan
        # table clean for actual sub-task rows.
        self.sub_title = event.request
        self._reset_plan_table()
        self.query_one("#result", _Panel).update(_RUNNING_PLACEHOLDER)

    def on_run_finished(self, event: RunFinished) -> None:
        self.is_running = False
        if self._is_blocked(event.state):
            # Nothing executed; never render a partial plan or echo the
            # engine's prose blocked-message into result_view — surface the
            # structured outcome via BlockedScreen instead.
            self._show_blocked(event.state)
            return
        self._render_final_plan(event.state)
        self.query_one("#result", _Panel).update(event.state.result or _NO_RESULT)

    def on_run_failed(self, event: RunFailed) -> None:
        self.is_running = False
        self.sub_title = "run failed"
        # Leave whatever Layer-2 rows we have so the operator can see how far
        # the run got, but flush both queues so the next run starts clean.
        self._planning_rows.clear()
        self._routed_rows.clear()
        self.query_one("#result", _Panel).update(f"Run failed:\n\n{event.message}")

    # --- Layer-2 plan_view fill (Phase 4) --------------------------------

    def on_sub_task_discovered(self, event: SubTaskDiscovered) -> None:
        """Append a row for a sub-task that has just entered planning."""
        plan = self.query_one("#plan", DataTable)
        position = plan.row_count + 1
        row_key = plan.add_row(
            str(position),
            event.query,
            "—",
            _STATUS_PLANNING,
        )
        self._planning_rows.append(row_key)

    def on_sub_task_resolved(self, event: SubTaskResolved) -> None:
        """Flip the oldest planning row to reflect the user's answer.

        FIFO matching is sound because the engine asks one question at a
        time. ``TuiInteraction._modal_lock`` guarantees the bridge cannot
        post two Resolved events before the matching Discovered events have
        landed in order. A routed row also joins ``_routed_rows`` so a later
        ``SubTaskExecuted`` can find it (Phase 5).
        """
        if not self._planning_rows:
            return
        row_key = self._planning_rows.pop(0)
        plan = self.query_one("#plan", DataTable)
        if event.picked is not None:
            plan.update_cell(row_key, "route", "reused")
            plan.update_cell(row_key, "status", _STATUS_REUSED)
        else:
            plan.update_cell(row_key, "route", "—")
            plan.update_cell(row_key, "status", _STATUS_ROUTING)
            self._routed_rows.append(row_key)

    def on_sub_task_executed(self, event: SubTaskExecuted) -> None:
        """Flip the oldest routed row to ``done`` or ``saved``.

        The engine only calls ``confirm_save`` for sub-tasks that were *not*
        reused and that executed successfully (``flow.run_subtask``), in
        sub-task order. FIFO pairing against ``_routed_rows`` therefore
        matches the right row — provided every routed sub-task either reaches
        confirm_save or fails the whole run. If a routed sub-task fails
        execution silently between sibling sub-tasks, the queue can drift by
        one; Phase 9's per-step ``EngineEvent`` removes that approximation.
        """
        if not self._routed_rows:
            return
        row_key = self._routed_rows.pop(0)
        plan = self.query_one("#plan", DataTable)
        plan.update_cell(
            row_key,
            "status",
            _STATUS_SAVED if event.saved else _STATUS_DONE,
        )

    # --- blocked detection (Phase 6, structural) -------------------------

    @staticmethod
    def _is_blocked(state: ToolForgeState) -> bool:
        """``True`` if any sub-task was routed to ``needs_connection``.

        Detection is *structural*: it reads ``subtask.routing.route`` only,
        never ``state.result`` text. The engine's prose message is for
        humans; the route enum is the contract.
        """
        if state.plan is None:
            return False
        return any(
            st.routing is not None and st.routing.route == "needs_connection"
            for st in state.plan.subtasks
        )

    @staticmethod
    def _collect_missing_toolkits(state: ToolForgeState) -> list[str]:
        """Union of all ``missing_toolkits`` across blocked sub-tasks."""
        if state.plan is None:
            return []
        missing: set[str] = set()
        for subtask in state.plan.subtasks:
            routing = subtask.routing
            if routing is not None and routing.route == "needs_connection":
                missing.update(routing.missing_toolkits)
        return sorted(missing)

    def _show_blocked(self, state: ToolForgeState) -> None:
        """Show BlockedScreen and clear plan / result.

        A blocked run produced no usable plan and no result — leaving the
        prior content on screen would mislead the operator. The Layer-2
        queues are dropped too so the next run starts clean.
        """
        self.sub_title = "blocked — connect toolkits"
        plan = self.query_one("#plan", DataTable)
        plan.clear()
        self._planning_rows.clear()
        self._routed_rows.clear()
        self.query_one("#result", _Panel).update(_NO_RESULT)
        self.push_screen(BlockedScreen(self._collect_missing_toolkits(state)))

    # --- plan_view helpers ----------------------------------------------

    def _reset_plan_table(self) -> None:
        """Clear plan_view rows and the Layer-2 queues before a new run."""
        plan = self.query_one("#plan", DataTable)
        plan.clear()
        self._planning_rows.clear()
        self._routed_rows.clear()

    def _render_final_plan(self, state: ToolForgeState) -> None:
        """Replace plan_view contents with the finalised plan.

        Layer-2 rows captured planning-time decisions ("reuse / not") but the
        Planner's route ("composio" / "build" / "needs_connection") is only
        decided afterwards. Rebuild from ``state.plan.subtasks`` so the
        post-run view is authoritative; Layer-2 rows were always meant as
        an intermediate, in-flight visualisation. ``subtask.saved`` (set by
        the engine when ``confirm_save`` returned True) drives the final
        status — ``saved`` vs ``done``.
        """
        plan = self.query_one("#plan", DataTable)
        plan.clear()
        self._planning_rows.clear()
        self._routed_rows.clear()
        if state.plan is None or not state.plan.subtasks:
            plan.add_row("—", "(decomposition did not complete)", "—", "—")
            return
        for subtask in state.plan.subtasks:
            description = subtask.description
            if subtask.depends_on:
                deps = ", ".join(str(d + 1) for d in subtask.depends_on)
                description = f"{description}  (after {deps})"
            plan.add_row(
                str(subtask.index + 1),
                description,
                _route_for(subtask),
                _STATUS_SAVED if subtask.saved else _STATUS_DONE,
            )

    # --- reactives ------------------------------------------------------

    def watch_is_running(self, running: bool) -> None:
        """Lock the input and reveal the spinner while a run is in flight."""
        self.query_one("#request", Input).disabled = running
        self.query_one("#loading", LoadingIndicator).display = running

    # --- resize floor (Phase 7) ------------------------------------------

    def on_resize(self, event) -> None:
        """Push / pop the TooSmallScreen as the terminal crosses the floor.

        Below 80×24 the layout is unusable; show TooSmallScreen so the user
        understands *why* the UI looks broken. Above the floor, dismiss it.
        A running engine worker is unaffected — it lives on a background
        thread and keeps progressing.
        """
        width = event.size.width
        height = event.size.height
        if width < _MIN_WIDTH or height < _MIN_HEIGHT:
            if self._too_small_screen is None:
                screen = TooSmallScreen(
                    width=width,
                    height=height,
                    min_width=_MIN_WIDTH,
                    min_height=_MIN_HEIGHT,
                )
                self._too_small_screen = screen
                self.push_screen(screen)
            else:
                # Already shown — just update the live numbers.
                self._too_small_screen.width = width
                self._too_small_screen.height = height
        else:
            if self._too_small_screen is not None:
                screen = self._too_small_screen
                self._too_small_screen = None
                # ``pop_screen`` only pops the top — if the user has stacked
                # another modal on top of TooSmallScreen (unlikely but
                # possible) we tolerate the no-op rather than blowing up.
                try:
                    if self.screen is screen:
                        self.pop_screen()
                except Exception:
                    pass

    # --- threading-bridge hooks (Phase 3) --------------------------------

    def register_active_modal(
        self,
        screen: ModalScreen[Any],
        answered: threading.Event,
        holder: dict[str, Any],
    ) -> None:
        """Track a bridge modal so ``on_unmount`` can release its waiter.

        Always called from the UI thread (the bridge wraps it in
        ``call_from_thread``). The single-slot invariant is enforced by
        ``TuiInteraction._modal_lock``; a stale registration here would mean
        the lock was bypassed, so we overwrite rather than ignore — the most
        recent modal is the one that needs releasing on shutdown.
        """
        self._active_modal = (screen, answered, holder)

    def clear_active_modal(self, screen: ModalScreen[Any]) -> None:
        """Drop the registration if it matches ``screen``.

        Matching by identity avoids clearing a newer modal in the unlikely
        event the bridge calls in a stale order.
        """
        active = self._active_modal
        if active is not None and active[0] is screen:
            self._active_modal = None

    def on_unmount(self) -> None:
        """Release a worker that is still waiting on a bridge modal.

        Without this, an app shutdown (the user presses ``q`` while a modal
        is up) would leave the engine worker pinned on a dead event until
        ``_PROMPT_TIMEOUT_SECONDS`` elapsed. By writing the sentinel into
        the holder before setting the event, the worker wakes, sees the
        sentinel, and raises ``_Cancelled`` (see ``interaction._ask``).

        Popping the screen is best-effort — the app is tearing down and the
        screen stack may already be gone; any exception here would mask the
        actual shutdown, so we suppress it.
        """
        active = self._active_modal
        if active is None:
            return
        screen, answered, holder = active
        self._active_modal = None
        holder["value"] = _SHUTDOWN_SENTINEL
        answered.set()
        try:
            self.pop_screen()
        except Exception:
            # The screen stack may already be torn down; the waiter has
            # been released, which is the contract that matters.
            pass
