"""ConfigErrorScreen — friendly screen for missing-config on mount.

``ToolForgeApp.on_mount`` runs ``config.validate(...)`` for every section the
engine needs (composio / openai / snowflake). On ``ConfigError`` it pushes
this screen instead of crashing — the user sees the exact missing-variable
message and can dismiss to inspect the UI (a run would still fail at the
first ``require()`` call, but seeing the layout first beats a traceback).
"""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Static


class ConfigErrorScreen(ModalScreen[None]):
    """Display a ``ConfigError`` message at startup."""

    BINDINGS = [
        Binding("escape", "dismiss_screen", "Close"),
        Binding("enter", "dismiss_screen", "Close", show=False),
    ]

    DEFAULT_CSS = """
    ConfigErrorScreen {
        align: center middle;
    }

    #config-error-dialog {
        width: 80%;
        max-width: 90;
        height: auto;
        max-height: 80%;
        background: $surface;
        border: thick $error;
        padding: 1 2;
    }

    #config-error-title {
        text-style: bold;
        color: $error;
        margin-bottom: 1;
    }

    #config-error-body {
        max-height: 15;
        margin-bottom: 1;
    }

    #config-error-hint {
        color: $text-muted;
        margin-bottom: 1;
    }

    #config-error-buttons {
        height: auto;
        align-horizontal: right;
    }
    """

    def __init__(self, message: str) -> None:
        super().__init__()
        self._message = message

    def compose(self) -> ComposeResult:
        yield Vertical(
            Static("Configuration error", id="config-error-title"),
            VerticalScroll(
                Static(self._message),
                id="config-error-body",
            ),
            Static(
                "Fix the project .env and restart the app.",
                id="config-error-hint",
            ),
            Horizontal(
                Button("OK", id="ok", variant="primary"),
                id="config-error-buttons",
            ),
            id="config-error-dialog",
        )

    def on_mount(self) -> None:
        self.query_one("#ok", Button).focus()

    def action_dismiss_screen(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "ok":
            self.dismiss(None)
