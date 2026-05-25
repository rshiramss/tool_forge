"""Phase 4 verification — PickToolScreen + Layer-2 plan_view rows.

Two surfaces under test:

* ``PickToolScreen`` dismiss paths (Enter on a row, "Reuse selected" button,
  "Build fresh" button, Esc).
* ``TuiInteraction.pick_tool`` end-to-end: posts ``SubTaskDiscovered`` /
  ``SubTaskResolved``, mounts the modal when there are matches, returns the
  chosen tool through the worker thread, and skips the modal cleanly when
  the registry returned nothing.

Pilots follow the same real-thread pattern as the Phase-3 bridge tests:
``call_from_thread`` requires the worker to be on a different thread than the
app, so fake-worker shortcuts that pump from the event loop would not
exercise the bridge end-to-end.

Run with:  pytest -v tests/test_tui_pick_tool.py
"""

import asyncio
import threading

from textual.widgets import DataTable

from toolforge.state import ToolMatch, ToolRecord
from toolforge.tui.app import ToolForgeApp
from toolforge.tui.interaction import TuiInteraction
from toolforge.tui.messages import SubTaskDiscovered, SubTaskResolved
from toolforge.tui.screens.pick_tool import PickToolScreen


# --- helpers ---------------------------------------------------------------


def _make_match(name: str, score: float, description: str = "does a thing") -> ToolMatch:
    tool = ToolRecord(
        name=name, description=description, tool_type="code", code="pass"
    )
    return ToolMatch(tool=tool, score=score)


def _run(coro):
    return asyncio.run(coro)


async def _wait_for(condition, pilot, *, attempts: int = 100):
    """Pump the event loop until ``condition()`` is truthy. Returns its value."""
    for _ in range(attempts):
        value = condition()
        if value:
            return value
        await pilot.pause()
        await asyncio.sleep(0.01)
    raise AssertionError("condition was never met")


async def _join(thread: threading.Thread, pilot, *, attempts: int = 200) -> None:
    for _ in range(attempts):
        if not thread.is_alive():
            return
        await pilot.pause()
        await asyncio.sleep(0.01)
    raise AssertionError("worker thread never exited")


# --- PickToolScreen dismiss paths -----------------------------------------


def test_pick_tool_screen_enter_dismisses_with_highlighted_tool():
    """Enter on a row returns that row's tool."""

    async def scenario() -> None:
        app = ToolForgeApp()
        matches = [_make_match("first", 0.8), _make_match("second", 0.7)]
        async with app.run_test() as pilot:
            await pilot.pause()
            result: dict[str, object] = {}

            def on_dismiss(value):
                result["value"] = value

            app.push_screen(PickToolScreen("q", matches), on_dismiss)
            await pilot.pause()
            # Default highlight is row 0; press enter to select it.
            await pilot.press("enter")
            await _wait_for(lambda: "value" in result, pilot)
            assert isinstance(result["value"], ToolRecord)
            assert result["value"].name == "first"

    _run(scenario())


def test_pick_tool_screen_escape_dismisses_with_none():
    """Esc means build fresh — dismiss with None."""

    async def scenario() -> None:
        app = ToolForgeApp()
        matches = [_make_match("only", 0.9)]
        async with app.run_test() as pilot:
            await pilot.pause()
            result: dict[str, object] = {"value": "sentinel"}

            def on_dismiss(value):
                result["value"] = value

            app.push_screen(PickToolScreen("q", matches), on_dismiss)
            await pilot.pause()
            await pilot.press("escape")
            await _wait_for(lambda: result["value"] != "sentinel", pilot)
            assert result["value"] is None

    _run(scenario())


def test_pick_tool_screen_down_then_enter_picks_second_match():
    """Arrow keys move highlight; enter picks the new highlight."""

    async def scenario() -> None:
        app = ToolForgeApp()
        matches = [_make_match("first", 0.8), _make_match("second", 0.7)]
        async with app.run_test() as pilot:
            await pilot.pause()
            result: dict[str, object] = {}

            def on_dismiss(value):
                result["value"] = value

            app.push_screen(PickToolScreen("q", matches), on_dismiss)
            await pilot.pause()
            await pilot.press("down")
            await pilot.press("enter")
            await _wait_for(lambda: "value" in result, pilot)
            assert isinstance(result["value"], ToolRecord)
            assert result["value"].name == "second"

    _run(scenario())


# --- TuiInteraction.pick_tool end-to-end ----------------------------------


def test_pick_tool_empty_matches_skips_modal_and_fills_plan_row():
    """No matches ⇒ no modal mounts; the plan row still appears and flips.

    The user-visible contract for an empty registry result: a row materialises
    in plan_view (Layer-2 progress) and immediately moves out of the
    "planning…" state — no modal, no blocking.
    """

    async def scenario() -> None:
        app = ToolForgeApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            bridge = TuiInteraction(app, timeout=5.0)
            plan = app.query_one("#plan", DataTable)

            result: dict[str, object] = {}

            def worker() -> None:
                result["value"] = bridge.pick_tool("empty-query", [])

            thread = threading.Thread(target=worker, daemon=True)
            thread.start()
            await _join(thread, pilot)
            # Let the queued Discovered / Resolved messages drain.
            for _ in range(20):
                await pilot.pause()
                if plan.row_count >= 1 and not app._planning_rows:
                    break

            assert result["value"] is None
            # Modal never mounted — current screen is still the base screen.
            assert not isinstance(app.screen, PickToolScreen)
            # One row appeared and was resolved (queue drained, status flipped).
            assert plan.row_count == 1
            row_key = list(plan.rows.keys())[0]
            assert "routing" in str(plan.get_cell(row_key, "status"))
            assert app._planning_rows == []

    _run(scenario())


def test_pick_tool_with_matches_mounts_modal_and_returns_choice():
    """Real registry hit ⇒ modal mounts, user picks, worker returns tool."""

    async def scenario() -> None:
        app = ToolForgeApp()
        matches = [_make_match("alpha", 0.9), _make_match("beta", 0.6)]
        async with app.run_test() as pilot:
            await pilot.pause()
            bridge = TuiInteraction(app, timeout=10.0)

            result: dict[str, object] = {}

            def worker() -> None:
                try:
                    result["value"] = bridge.pick_tool("real-query", matches)
                except Exception as exc:
                    result["error"] = exc

            thread = threading.Thread(target=worker, daemon=True)
            thread.start()

            # Wait for the modal to actually mount on the UI thread.
            screen = await _wait_for(
                lambda: app.screen if isinstance(app.screen, PickToolScreen) else None,
                pilot,
            )
            assert isinstance(screen, PickToolScreen)
            screen.dismiss(matches[1].tool)
            await _join(thread, pilot)

            assert "error" not in result, result.get("error")
            assert isinstance(result["value"], ToolRecord)
            assert result["value"].name == "beta"

    _run(scenario())


# --- Layer-2 plan_view fill -----------------------------------------------


def test_plan_view_rows_appear_incrementally_during_planning():
    """SubTaskDiscovered appends a row; SubTaskResolved flips its status."""

    async def scenario() -> None:
        app = ToolForgeApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            plan = app.query_one("#plan", DataTable)
            assert plan.row_count == 0

            app.post_message(SubTaskDiscovered("first task"))
            await pilot.pause()
            assert plan.row_count == 1
            # Status cell should reflect the planning state, not the route.
            row_key = list(plan.rows.keys())[0]
            assert "planning" in str(plan.get_cell(row_key, "status"))

            app.post_message(SubTaskDiscovered("second task"))
            await pilot.pause()
            assert plan.row_count == 2

            # Resolve in order — first task reused, second built fresh.
            tool = ToolRecord(
                name="cached", description="d", tool_type="code", code="x"
            )
            app.post_message(SubTaskResolved("first task", tool))
            await pilot.pause()
            keys = list(plan.rows.keys())
            assert str(plan.get_cell(keys[0], "route")) == "reused"
            assert "from cache" in str(plan.get_cell(keys[0], "status"))

            app.post_message(SubTaskResolved("second task", None))
            await pilot.pause()
            assert "routing" in str(plan.get_cell(keys[1], "status"))
            # Queue must be drained once both are resolved.
            assert app._planning_rows == []

    _run(scenario())


def test_run_started_resets_plan_view():
    """A new run clears any leftover rows from the previous one."""

    async def scenario() -> None:
        from toolforge.tui.messages import RunStarted

        app = ToolForgeApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            plan = app.query_one("#plan", DataTable)

            app.post_message(SubTaskDiscovered("leftover"))
            await pilot.pause()
            assert plan.row_count == 1

            app.post_message(RunStarted("fresh request"))
            await pilot.pause()
            assert plan.row_count == 0
            assert app._planning_rows == []
            assert app.sub_title == "fresh request"

    _run(scenario())
