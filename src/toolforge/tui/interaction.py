"""The threading bridge — a ToolForgeInteraction backed by Textual modals.

The engine runs on a background worker thread (see ``app.run_engine``); it
calls ``interaction.pick_tool`` / ``confirm_save`` and **blocks waiting for a
return value** — the synchronous CrewAI Flow cannot continue without one.

But Textual widgets and screens may only be touched on the event-loop (main)
thread. This module is the bridge: each interaction method asks the main
thread to mount a modal, then blocks on a ``threading.Event`` until the modal
dismisses with a value — exactly what the blocking Flow expects.

See ``buildtui.md`` §6 for the full design rationale.

Phase 3 ships the bridge plus a throwaway ``EchoModalScreen`` so the round
trip can be exercised end-to-end before the real ``PickToolScreen`` /
``ConfirmSaveScreen`` arrive in Phases 4 / 5.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Label

from toolforge.state import ToolMatch, ToolRecord
from toolforge.tui.messages import (
    SubTaskDiscovered,
    SubTaskExecuted,
    SubTaskResolved,
)
from toolforge.tui.screens.confirm_save import ConfirmSaveScreen
from toolforge.tui.screens.pick_tool import PickToolScreen

if TYPE_CHECKING:
    from toolforge.tui.app import ToolForgeApp


# Cap on how long the worker will block for a human answer. Long enough for a
# slow human; short enough that a never-firing callback (mount failure, app
# shutdown without the unmount path firing, etc.) cannot hang the worker —
# and the app — forever. Tests override this via the ``timeout`` constructor
# argument.
_PROMPT_TIMEOUT_SECONDS = 15 * 60

# Posted into the ``holder`` by the app's unmount path so a waiting worker
# wakes, sees the sentinel, and raises ``_Cancelled`` instead of returning a
# real value from a now-dead screen. Identity comparison is intentional —
# any user value, including ``None``, must be distinguishable.
_SHUTDOWN_SENTINEL: object = object()


class _Cancelled(Exception):
    """Raised inside the worker when a prompt cannot complete normally.

    Two paths reach here: the prompt timed out (no answer within
    ``_PROMPT_TIMEOUT_SECONDS``), or the app is shutting down underneath the
    waiting worker. Either way the engine's current step crashes with a clear
    cause and the worker's ``except Exception`` posts ``RunFailed``.
    """


class EchoModalScreen(ModalScreen[str]):
    """Throwaway modal — proves the bridge round-trips a value.

    Used only by Phase 3 tests and the dev probe ``TuiInteraction.ask_echo``.
    Phases 4 and 5 replace it with the real ``PickToolScreen`` and
    ``ConfirmSaveScreen``, at which point this class can be deleted.
    """

    def __init__(self, prompt: str) -> None:
        super().__init__()
        self._prompt = prompt

    def compose(self) -> ComposeResult:
        yield Vertical(
            Label(self._prompt, id="echo-prompt"),
            Button("Yes", id="yes"),
            Button("No", id="no"),
            id="echo-modal",
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        # The button's id is the value returned to the bridge — the Phase-3
        # test asserts that the worker thread sees exactly this string.
        self.dismiss(event.button.id or "")


class TuiInteraction:
    """``ToolForgeInteraction`` backed by Textual modal screens.

    Each method is called on the engine worker thread and blocks it until the
    user answers on the UI thread — exactly the contract the synchronous
    Flow expects.

    Phase 3 wires the bridge plumbing only. The real ``pick_tool`` /
    ``confirm_save`` modals arrive in Phases 4 / 5; until then those methods
    behave like ``NonInteractive`` (never reuse, never save) so a TUI built
    with ``TuiInteraction`` still runs end-to-end against the engine.
    """

    def __init__(
        self,
        app: "ToolForgeApp",
        *,
        timeout: float = _PROMPT_TIMEOUT_SECONDS,
    ) -> None:
        self._app = app
        self._timeout = timeout
        # Serialises modal prompts. Today the Flow asks one question at a
        # time, but the ``ToolForgeInteraction`` protocol does not enforce
        # that. The lock makes the bridge tolerant of a future engine that
        # calls pick_tool / confirm_save from parallel sub-tasks: concurrent
        # prompts queue instead of corrupting the shared ``holder``.
        self._modal_lock = threading.Lock()

    # --- ToolForgeInteraction --------------------------------------------

    def pick_tool(
        self, query: str, matches: list[ToolMatch]
    ) -> ToolRecord | None:
        """Ask the user whether to reuse a cached tool for ``query``.

        Always posts ``SubTaskDiscovered`` on entry so ``plan_view`` can
        materialise a row for this sub-task immediately (Layer-2 progress —
        see buildtui §9.2). Posts ``SubTaskResolved`` on exit, with the
        chosen tool (or ``None`` for build-fresh) so the row's status flips.

        No matches ⇒ no modal mounts, return ``None`` directly. This keeps
        the common "registry miss" path interruption-free.
        """
        self._app.post_message(SubTaskDiscovered(query))
        if not matches:
            self._app.post_message(SubTaskResolved(query, None))
            return None
        try:
            picked = self._ask(PickToolScreen(query, matches))
        except _Cancelled:
            # Re-raise after notifying the UI so plan_view's row does not
            # stay stuck in the "planning…" state. The worker's exception
            # handler will post RunFailed.
            self._app.post_message(SubTaskResolved(query, None))
            raise
        self._app.post_message(SubTaskResolved(query, picked))
        return picked

    def confirm_save(self, tool: ToolRecord, result: str) -> bool:
        """Ask the user whether to save a freshly built tool.

        The engine guarantees this is only called for non-cached sub-tasks
        whose execution succeeded (see ``flow.run_subtask``), so the prompt
        is always meaningful — no need to second-guess it here.

        Posts ``SubTaskExecuted`` on completion (whether or not the user
        saved) so plan_view can flip the matching row's status from
        ``routing`` to ``saved`` / ``done``. On a bridge cancel (timeout or
        app shutdown), still posts ``SubTaskExecuted(saved=False)`` so the
        row does not stay stuck before the worker's ``except`` posts
        ``RunFailed``.
        """
        try:
            saved = self._ask(ConfirmSaveScreen(tool, result))
        except _Cancelled:
            self._app.post_message(SubTaskExecuted(tool.name, False))
            raise
        saved_bool = bool(saved)
        self._app.post_message(SubTaskExecuted(tool.name, saved_bool))
        return saved_bool

    # --- Phase-3 probe ---------------------------------------------------

    def ask_echo(self, prompt: str) -> str:
        """Round-trip probe used by Phase 3 tests.

        Demonstrates the full worker-to-UI handshake without depending on the
        real modals shipped in Phases 4 / 5. Delete alongside
        ``EchoModalScreen`` once those land.
        """
        return self._ask(EchoModalScreen(prompt))

    # --- the bridge ------------------------------------------------------

    def _ask(self, screen: ModalScreen[Any]) -> Any:
        """Show a modal on the UI thread; block this thread for the answer.

        The handshake (see buildtui §6):

        1. Acquire the modal lock so concurrent prompts queue.
        2. Allocate a one-shot ``holder`` and a ``threading.Event``.
        3. ``call_from_thread`` mounts the screen and registers the modal
           with the app so the unmount path can find it.
        4. Block on ``answered.wait(timeout=…)``.
        5. On wake: clear the registration, distinguish a real answer from
           the shutdown sentinel, return or raise accordingly.

        ``answered.wait()`` returning ``False`` means the timeout fired —
        the screen never dismissed and never will. Raise ``_Cancelled`` so
        the engine's current step fails cleanly instead of pinning the
        worker thread (and the run) on a dead event.
        """
        with self._modal_lock:
            answered = threading.Event()
            holder: dict[str, Any] = {"value": None}

            def on_dismiss(value: Any) -> None:
                # Runs on the UI thread. Write the value *before* setting the
                # event so the worker, on wake, always sees a populated
                # holder. ``threading.Event.set`` is a memory barrier on
                # CPython, but ordering is also what the code reads naturally.
                holder["value"] = value
                answered.set()

            def show() -> None:
                # Runs on the UI thread (via call_from_thread).
                self._app.register_active_modal(screen, answered, holder)
                self._app.push_screen(screen, on_dismiss)

            self._app.call_from_thread(show)

            if not answered.wait(timeout=self._timeout):
                # Best-effort cleanup. The screen is almost certainly still
                # mounted — the unmount path never fired. Raising still gives
                # the run a clean failure path; the orphaned modal, if any,
                # is the app's problem to clear via its tracked-modal hook.
                self._app.clear_active_modal(screen)
                raise _Cancelled("prompt timed out")

            self._app.clear_active_modal(screen)

            if holder["value"] is _SHUTDOWN_SENTINEL:
                raise _Cancelled("app shutting down")

            return holder["value"]
