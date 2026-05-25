"""Custom Textual messages posted by the engine worker.

The engine runs on a background thread (``ToolForgeApp.run_engine``); it cannot
touch widgets directly. It communicates with the UI thread by posting these
messages — ``post_message`` is one of the few thread-safe Textual primitives
(see ``docs_textual/guide/workers.md``).

Phase 2 ships three lifecycle messages. Later phases add ``SubTaskDiscovered``,
``SubTaskResolved``, ``SubTaskExecuted``, ``PromptTimedOut`` (Phase 4 / 5) and
the ``EngineEvent`` family (Phase 9).
"""

from textual.message import Message

from toolforge.state import ToolForgeState, ToolRecord


class RunStarted(Message):
    """The engine worker has just begun a run."""

    def __init__(self, request: str) -> None:
        self.request = request
        super().__init__()


class RunFinished(Message):
    """The engine returned successfully; carries the final state."""

    def __init__(self, state: ToolForgeState) -> None:
        self.state = state
        super().__init__()


class RunFailed(Message):
    """The engine raised; carries a human-readable message.

    Configuration errors and unexpected exceptions both flow through this
    message so the UI has exactly one failure code path to render.
    """

    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__()


# --- Layer-2 progress: row-by-row plan_view fill (Phase 4) ------------------
#
# ``reuse_or_plan`` calls ``interaction.pick_tool`` exactly once per sub-task,
# unconditionally — see ``flow.py``. The bridge exploits that: it posts
# ``SubTaskDiscovered`` on entry to ``pick_tool`` and ``SubTaskResolved`` on
# exit. The app appends one ``plan_view`` row per Discovered and flips its
# status on Resolved. Net effect: rows materialise during the planning phase
# instead of all at once at the end of the run.
#
# These are *not* per-step events — those are Phase 9 (``EngineEvent``).
# Layer 2 is the cheap version that needs no engine change.


class SubTaskDiscovered(Message):
    """A sub-task has just entered the planning phase.

    Posted by ``TuiInteraction.pick_tool`` before the modal (if any) mounts,
    so a new row appears in ``plan_view`` the moment the engine starts
    thinking about it.
    """

    def __init__(self, query: str) -> None:
        self.query = query
        super().__init__()


class SubTaskResolved(Message):
    """The user has answered the reuse prompt for the sub-task.

    ``picked is None`` means "build fresh" (or there were no matches to
    offer, in which case no modal mounted). ``picked is not None`` means a
    cached tool will be reused.
    """

    def __init__(self, query: str, picked: ToolRecord | None) -> None:
        self.query = query
        self.picked = picked
        super().__init__()


class SubTaskExecuted(Message):
    """A freshly built sub-task has finished running and been offered for save.

    Posted by ``TuiInteraction.confirm_save`` after the user answers the save
    prompt. The app uses this to flip the matching plan_view row's status
    from ``routing`` to ``done`` / ``saved``.

    Only emitted for non-cached sub-tasks that executed successfully — that
    is the same gate the engine applies before calling ``confirm_save`` (see
    ``flow.run_subtask``). Reused tools and failed runs never reach this.
    """

    def __init__(self, tool_name: str, saved: bool) -> None:
        self.tool_name = tool_name
        self.saved = saved
        super().__init__()
