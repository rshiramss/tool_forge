"""BlockedScreen — shown when a run cannot proceed without a Composio connect.

The engine's router (``flow.gate``) returns ``"blocked"`` when any sub-task's
Planner decision is ``RoutingDecision(route="needs_connection", ...)``. The
TUI detects this *structurally* — by inspecting ``subtask.routing.route`` on
every sub-task — never by parsing the engine's prose result. Sniffing prose
("does the word 'blocked' appear in ``state.result``?") is exactly the
brittle coupling ``RoutingDecision`` exists to avoid.

This screen is informational, not a prompt. It does not return a value; the
user dismisses it (Esc / OK) and the main screen returns with an empty
plan_view and result_view — there is no partial plan to render, because
nothing was executed.
"""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Label, Static

# The "go connect these" landing page. Hard-coded rather than read from
# config because there is exactly one Composio dashboard and its URL has
# been stable for the project's lifetime; if that ever changes, this constant
# is a one-line edit.
_COMPOSIO_DASHBOARD = "https://app.composio.dev"


class BlockedScreen(ModalScreen[None]):
    """Show which Composio toolkits must be connected before the run retries."""

    BINDINGS = [
        Binding("escape", "dismiss_screen", "Close"),
        Binding("enter", "dismiss_screen", "Close", show=False),
    ]

    DEFAULT_CSS = """
    BlockedScreen {
        align: center middle;
    }

    #blocked-dialog {
        width: 80%;
        max-width: 90;
        height: auto;
        max-height: 80%;
        background: $surface;
        border: thick $warning;
        padding: 1 2;
    }

    #blocked-title {
        text-style: bold;
        color: $warning;
        margin-bottom: 1;
    }

    #blocked-toolkits {
        margin-bottom: 1;
    }

    #blocked-hint {
        color: $text-muted;
        margin-bottom: 1;
    }

    #blocked-buttons {
        height: auto;
        align-horizontal: right;
    }
    """

    def __init__(self, missing_toolkits: list[str]) -> None:
        super().__init__()
        # Sort + dedupe so the order is stable across runs and the same
        # toolkit cannot appear twice if multiple sub-tasks reference it.
        self._missing_toolkits = sorted({t for t in missing_toolkits if t})

    # --- layout ----------------------------------------------------------

    def compose(self) -> ComposeResult:
        if self._missing_toolkits:
            toolkit_lines = "\n".join(
                f"  • [b]{toolkit}[/b]" for toolkit in self._missing_toolkits
            )
        else:
            # Defensive fallback: the engine should never gate "blocked"
            # without populating missing_toolkits, but if it ever did the
            # screen still tells the user *something*.
            toolkit_lines = "  • (toolkit list unavailable — check the dashboard)"

        yield Vertical(
            Label(
                "This request needs Composio toolkits that aren't connected.",
                id="blocked-title",
            ),
            Static(toolkit_lines, id="blocked-toolkits"),
            Static(
                f"Connect them at {_COMPOSIO_DASHBOARD}, then retry.\n"
                "Nothing was executed.",
                id="blocked-hint",
            ),
            Horizontal(
                Button("OK", id="ok", variant="primary"),
                id="blocked-buttons",
            ),
            id="blocked-dialog",
        )

    def on_mount(self) -> None:
        self.query_one("#ok", Button).focus()

    # --- actions / events -----------------------------------------------

    def action_dismiss_screen(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "ok":
            self.dismiss(None)
