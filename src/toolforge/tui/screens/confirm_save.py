"""ConfirmSaveScreen — the save-this-freshly-built-tool prompt.

Mounted by ``TuiInteraction.confirm_save`` after a freshly built sub-task has
executed successfully. Dismisses with ``True`` (save it to the registry) or
``False`` (drop it on the floor). The engine's gate (``not from_cache and
_executed_ok``) lives in ``flow.run_subtask``; this screen never sees
already-cached or failed tools.

Keyboard:

* ``Enter`` / ``y`` — save.
* ``n`` / ``Esc``   — don't save (the safe default for "no answer").

Mouse / buttons:

* "Save"       — dismiss True.
* "Don't save" — dismiss False.
"""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Label, Static

from toolforge.state import ToolRecord

# Long tool results would push the buttons off-screen, especially on the 80x24
# minimum supported terminal. Truncate the preview so the dialog stays usable;
# the full result already lives in the engine state and renders in result_view.
_RESULT_PREVIEW_LIMIT = 800


def _truncated_result(result: str) -> str:
    text = result.strip() or "(no output)"
    if len(text) <= _RESULT_PREVIEW_LIMIT:
        return text
    remaining = len(text) - _RESULT_PREVIEW_LIMIT
    return f"{text[:_RESULT_PREVIEW_LIMIT]}\n\n… ({remaining} more characters)"


class ConfirmSaveScreen(ModalScreen[bool]):
    """Modal that asks whether to save a freshly built tool to the registry."""

    BINDINGS = [
        Binding("escape", "dont_save", "Don't save"),
        Binding("n", "dont_save", "Don't save", show=False),
        Binding("y", "save", "Save", show=False),
    ]

    DEFAULT_CSS = """
    ConfirmSaveScreen {
        align: center middle;
    }

    #confirm-save-dialog {
        width: 80%;
        max-width: 90;
        height: auto;
        max-height: 80%;
        background: $surface;
        border: thick $primary;
        padding: 1 2;
    }

    #confirm-save-title {
        text-style: bold;
        margin-bottom: 1;
    }

    #confirm-save-meta {
        margin-bottom: 1;
    }

    #confirm-save-result-label {
        color: $text-muted;
    }

    #confirm-save-result-box {
        height: auto;
        max-height: 12;
        border: round $accent;
        padding: 0 1;
        margin-bottom: 1;
    }

    #confirm-save-buttons {
        height: auto;
        align-horizontal: right;
    }

    #confirm-save-buttons Button {
        margin-left: 1;
    }
    """

    def __init__(self, tool: ToolRecord, result: str) -> None:
        super().__init__()
        self._tool = tool
        self._result = result

    # --- layout ----------------------------------------------------------

    def compose(self) -> ComposeResult:
        meta_lines = [
            f"[b]Name:[/b] {self._tool.name}",
            f"[b]Type:[/b] {self._tool.tool_type}",
            f"[b]Description:[/b] {self._tool.description}",
        ]
        yield Vertical(
            Label("Save this tool to the registry?", id="confirm-save-title"),
            Static("\n".join(meta_lines), id="confirm-save-meta"),
            Label("Run output:", id="confirm-save-result-label"),
            VerticalScroll(
                Static(_truncated_result(self._result)),
                id="confirm-save-result-box",
            ),
            Horizontal(
                Button("Don't save", id="dont-save"),
                Button("Save", id="save", variant="primary"),
                id="confirm-save-buttons",
            ),
            id="confirm-save-dialog",
        )

    def on_mount(self) -> None:
        # Focus the primary action so Enter is the discoverable confirm.
        self.query_one("#save", Button).focus()

    # --- actions / events -----------------------------------------------

    def action_save(self) -> None:
        self.dismiss(True)

    def action_dont_save(self) -> None:
        self.dismiss(False)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "save":
            self.dismiss(True)
        elif event.button.id == "dont-save":
            self.dismiss(False)
