"""TooSmallScreen — blocks interaction when the terminal is below the floor.

The app supports a minimum of 80×24 cells (buildtui §8.1 — the classic VT100
floor). Below that, modals clip and ``plan_view`` columns truncate uselessly.
``ToolForgeApp.on_resize`` pushes this screen when the size drops below the
floor and pops it when the terminal grows back to ≥ 80×24.

The screen is informational and blocking — it does not stop an in-flight
engine worker (a running engine keeps running), but it prevents the user from
seeing a broken layout while they resize.
"""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.reactive import reactive
from textual.screen import ModalScreen
from textual.widgets import Static


class TooSmallScreen(ModalScreen[None]):
    """Show required vs current size; auto-dismisses on resize ≥ the floor."""

    DEFAULT_CSS = """
    TooSmallScreen {
        align: center middle;
        background: $surface;
    }

    #too-small-dialog {
        width: auto;
        height: auto;
        background: $surface;
        border: thick $warning;
        padding: 1 2;
    }

    #too-small-title {
        text-style: bold;
        color: $warning;
        margin-bottom: 1;
    }

    #too-small-current {
        margin-bottom: 1;
    }

    #too-small-hint {
        color: $text-muted;
    }
    """

    # Live size — the app pushes the latest values on every resize so the
    # numbers update without having to remount the screen.
    width: reactive[int] = reactive(0)
    height: reactive[int] = reactive(0)

    def __init__(
        self,
        *,
        width: int,
        height: int,
        min_width: int,
        min_height: int,
    ) -> None:
        super().__init__()
        self._min_width = min_width
        self._min_height = min_height
        self.width = width
        self.height = height

    def compose(self) -> ComposeResult:
        yield Vertical(
            Static("Terminal is too small", id="too-small-title"),
            Static(id="too-small-current"),
            Static(
                "Resize to continue. The app keeps running in the background.",
                id="too-small-hint",
            ),
            id="too-small-dialog",
        )

    def on_mount(self) -> None:
        self._refresh_current()

    def watch_width(self, _value: int) -> None:
        # ``query_one`` raises before mount; the reactive default writes
        # happen during __init__ which is fine because we only update the UI
        # once mounted. Guarding makes the watcher robust either way.
        if self.is_mounted:
            self._refresh_current()

    def watch_height(self, _value: int) -> None:
        if self.is_mounted:
            self._refresh_current()

    def _refresh_current(self) -> None:
        self.query_one("#too-small-current", Static).update(
            f"Required: {self._min_width}×{self._min_height}\n"
            f"Current:  {self.width}×{self.height}"
        )
