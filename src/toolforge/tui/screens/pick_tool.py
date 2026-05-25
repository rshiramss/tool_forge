"""PickToolScreen — the reuse-or-build-fresh prompt.

Mounted by ``TuiInteraction.pick_tool`` when the registry surfaced one or
more matches for a sub-task. Dismisses with the picked ``ToolRecord`` (reuse)
or ``None`` (build fresh).

Keyboard:

* ``↑`` / ``↓`` — navigate the matches (default ``ListView`` bindings).
* ``Enter`` — reuse the highlighted match (``ListView.Selected`` event).
* ``Esc`` — build fresh.

Mouse / buttons:

* "Reuse selected" — reuse whatever is highlighted.
* "Build fresh"  — same as ``Esc``.
"""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Label, ListItem, ListView, Static

from toolforge.state import ToolMatch, ToolRecord


class PickToolScreen(ModalScreen["ToolRecord | None"]):
    """Modal that asks the user to reuse a cached tool, or build fresh."""

    # Esc must build fresh — it is the universal "no answer" gesture and the
    # ``pick_tool`` protocol uses ``None`` for exactly that. Show it in the
    # footer so the binding is discoverable.
    BINDINGS = [
        Binding("escape", "build_fresh", "Build fresh"),
    ]

    DEFAULT_CSS = """
    PickToolScreen {
        align: center middle;
    }

    #pick-tool-dialog {
        width: 80%;
        max-width: 90;
        height: auto;
        max-height: 80%;
        background: $surface;
        border: thick $primary;
        padding: 1 2;
    }

    #pick-tool-title {
        text-style: bold;
        margin-bottom: 1;
    }

    #pick-tool-subtitle {
        color: $text-muted;
        margin-bottom: 1;
    }

    #pick-tool-list {
        height: auto;
        max-height: 20;
        border: round $accent;
        margin-bottom: 1;
    }

    #pick-tool-list > ListItem {
        padding: 0 1;
    }

    #pick-tool-buttons {
        height: auto;
        align-horizontal: right;
    }

    #pick-tool-buttons Button {
        margin-left: 1;
    }
    """

    def __init__(self, query: str, matches: list[ToolMatch]) -> None:
        super().__init__()
        # Defensive copy: matches is engine-owned data, we do not mutate it
        # but other consumers might. ``self._matches`` is what
        # ``ListView.index`` is mapped back through.
        self._matches: list[ToolMatch] = list(matches)
        self._query = query

    # --- layout ----------------------------------------------------------

    def compose(self) -> ComposeResult:
        items = [
            ListItem(
                Static(self._format_match(match)),
                id=f"match-{position}",
            )
            for position, match in enumerate(self._matches)
        ]
        yield Vertical(
            Label("Reuse a cached tool?", id="pick-tool-title"),
            Label(f'Sub-task: "{self._query}"', id="pick-tool-subtitle"),
            ListView(*items, id="pick-tool-list", initial_index=0),
            Horizontal(
                Button("Build fresh", id="build-fresh"),
                Button("Reuse selected", id="reuse", variant="primary"),
                id="pick-tool-buttons",
            ),
            id="pick-tool-dialog",
        )

    @staticmethod
    def _format_match(match: ToolMatch) -> str:
        # Two lines: header + description. Keeps each match visually
        # distinct in the ListView while staying scannable in 80-col
        # terminals (the minimum supported size — see buildtui §8.1).
        return (
            f"[b]{match.tool.name}[/b]   "
            f"[dim]similarity {match.score:.2f}[/dim]\n"
            f"  {match.tool.description}"
        )

    def on_mount(self) -> None:
        # Move focus to the list so arrow keys / enter work without the
        # user having to tab first.
        self.query_one("#pick-tool-list", ListView).focus()

    # --- actions / events -----------------------------------------------

    def action_build_fresh(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "build-fresh":
            self.dismiss(None)
        elif event.button.id == "reuse":
            self._dismiss_with_highlighted()

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        # Triggered by Enter on a row.
        self._dismiss_with_index(event.index)

    # --- internals -------------------------------------------------------

    def _dismiss_with_highlighted(self) -> None:
        list_view = self.query_one("#pick-tool-list", ListView)
        self._dismiss_with_index(list_view.index)

    def _dismiss_with_index(self, index: int | None) -> None:
        # Out-of-range / None is treated as "build fresh" rather than
        # crashing — the user gave us a no-op, honour it as such.
        if index is None or not (0 <= index < len(self._matches)):
            self.dismiss(None)
            return
        self.dismiss(self._matches[index].tool)
