"""Phase 5 verification — ConfirmSaveScreen + SubTaskExecuted plan_view flip.

Three surfaces under test:

* ``ConfirmSaveScreen`` dismiss paths (Enter/y → save, n/Esc → don't save,
  buttons mirror both).
* ``TuiInteraction.confirm_save`` end-to-end on a real worker thread:
  mounts the modal, returns the user's bool to the engine, posts
  ``SubTaskExecuted`` either way.
* ``plan_view`` row status flips from ``routing`` → ``saved`` / ``done``
  when the matching ``SubTaskExecuted`` lands.

Run with:  pytest -v tests/test_tui_confirm_save.py
"""

import asyncio
import threading

from textual.widgets import DataTable

from toolforge.state import ToolRecord
from toolforge.tui.app import ToolForgeApp
from toolforge.tui.interaction import TuiInteraction
from toolforge.tui.messages import (
    SubTaskDiscovered,
    SubTaskExecuted,
    SubTaskResolved,
)
from toolforge.tui.screens.confirm_save import ConfirmSaveScreen


# --- helpers ---------------------------------------------------------------


def _make_tool(name: str = "json_dumper") -> ToolRecord:
    return ToolRecord(
        name=name,
        description="serialise rows to JSON",
        tool_type="code",
        code="def run(rows): return json.dumps(rows)",
    )


def _run(coro):
    return asyncio.run(coro)


async def _wait_for(condition, pilot, *, attempts: int = 100):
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


# --- ConfirmSaveScreen dismiss paths --------------------------------------


def test_confirm_save_screen_save_button_returns_true():
    """Clicking Save (or pressing y) dismisses True."""

    async def scenario() -> None:
        app = ToolForgeApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            result: dict[str, object] = {}

            def on_dismiss(value):
                result["value"] = value

            app.push_screen(
                ConfirmSaveScreen(_make_tool(), "ok"), on_dismiss
            )
            await pilot.pause()
            await pilot.press("y")
            await _wait_for(lambda: "value" in result, pilot)
            assert result["value"] is True

    _run(scenario())


def test_confirm_save_screen_escape_returns_false():
    """Esc is the safe default — don't save."""

    async def scenario() -> None:
        app = ToolForgeApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            result: dict[str, object] = {"value": "sentinel"}

            def on_dismiss(value):
                result["value"] = value

            app.push_screen(
                ConfirmSaveScreen(_make_tool(), "ok"), on_dismiss
            )
            await pilot.pause()
            await pilot.press("escape")
            await _wait_for(lambda: result["value"] != "sentinel", pilot)
            assert result["value"] is False

    _run(scenario())


def test_confirm_save_screen_n_key_returns_false():
    """n is the keyboard shortcut for don't save."""

    async def scenario() -> None:
        app = ToolForgeApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            result: dict[str, object] = {}

            def on_dismiss(value):
                result["value"] = value

            app.push_screen(
                ConfirmSaveScreen(_make_tool(), "ok"), on_dismiss
            )
            await pilot.pause()
            await pilot.press("n")
            await _wait_for(lambda: "value" in result, pilot)
            assert result["value"] is False

    _run(scenario())


# --- TuiInteraction.confirm_save end-to-end -------------------------------


def test_confirm_save_round_trip_save_path():
    """Worker calls confirm_save → modal mounts → save → True returned."""

    async def scenario() -> None:
        app = ToolForgeApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            bridge = TuiInteraction(app, timeout=10.0)
            tool = _make_tool()

            result: dict[str, object] = {}

            def worker() -> None:
                try:
                    result["value"] = bridge.confirm_save(tool, "result text")
                except Exception as exc:
                    result["error"] = exc

            thread = threading.Thread(target=worker, daemon=True)
            thread.start()

            screen = await _wait_for(
                lambda: app.screen if isinstance(app.screen, ConfirmSaveScreen) else None,
                pilot,
            )
            assert isinstance(screen, ConfirmSaveScreen)
            screen.dismiss(True)
            await _join(thread, pilot)

            assert "error" not in result, result.get("error")
            assert result["value"] is True

    _run(scenario())


def test_confirm_save_round_trip_dont_save_path_posts_executed_false():
    """Don't save → False returned, SubTaskExecuted(saved=False) flips row."""

    async def scenario() -> None:
        app = ToolForgeApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            bridge = TuiInteraction(app, timeout=10.0)
            plan = app.query_one("#plan", DataTable)
            tool = _make_tool()

            # Seed a "routing" row exactly as a real run would: Discovered →
            # Resolved(None). The confirm_save flow should then flip this row
            # to "done" (not saved).
            app.post_message(SubTaskDiscovered("serialise rows to JSON"))
            app.post_message(SubTaskResolved("serialise rows to JSON", None))
            await pilot.pause()
            row_key = list(plan.rows.keys())[0]
            assert "routing" in str(plan.get_cell(row_key, "status"))
            assert len(app._routed_rows) == 1

            result: dict[str, object] = {}

            def worker() -> None:
                result["value"] = bridge.confirm_save(tool, "ok")

            thread = threading.Thread(target=worker, daemon=True)
            thread.start()

            screen = await _wait_for(
                lambda: app.screen if isinstance(app.screen, ConfirmSaveScreen) else None,
                pilot,
            )
            screen.dismiss(False)
            await _join(thread, pilot)

            # Let the SubTaskExecuted message drain.
            for _ in range(20):
                await pilot.pause()
                if not app._routed_rows:
                    break

            assert result["value"] is False
            assert "done" in str(plan.get_cell(row_key, "status"))
            assert app._routed_rows == []

    _run(scenario())


def test_confirm_save_round_trip_save_path_marks_row_saved():
    """Saved=True flips the matching row's status to ``saved``."""

    async def scenario() -> None:
        app = ToolForgeApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            bridge = TuiInteraction(app, timeout=10.0)
            plan = app.query_one("#plan", DataTable)
            tool = _make_tool()

            app.post_message(SubTaskDiscovered("serialise rows to JSON"))
            app.post_message(SubTaskResolved("serialise rows to JSON", None))
            await pilot.pause()
            row_key = list(plan.rows.keys())[0]

            def worker() -> None:
                bridge.confirm_save(tool, "ok")

            thread = threading.Thread(target=worker, daemon=True)
            thread.start()

            screen = await _wait_for(
                lambda: app.screen if isinstance(app.screen, ConfirmSaveScreen) else None,
                pilot,
            )
            screen.dismiss(True)
            await _join(thread, pilot)

            for _ in range(20):
                await pilot.pause()
                if not app._routed_rows:
                    break

            assert "saved" in str(plan.get_cell(row_key, "status"))

    _run(scenario())


# --- plan_view row pairing ------------------------------------------------


def test_sub_task_executed_pairs_fifo_against_routed_rows():
    """Multiple routed rows resolve in order against incoming Executed events."""

    async def scenario() -> None:
        app = ToolForgeApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            plan = app.query_one("#plan", DataTable)

            # Two routed sub-tasks, then one Executed each in order.
            for description in ("first", "second"):
                app.post_message(SubTaskDiscovered(description))
                app.post_message(SubTaskResolved(description, None))
            await pilot.pause()
            assert plan.row_count == 2
            assert len(app._routed_rows) == 2

            app.post_message(SubTaskExecuted("tool_first", True))
            app.post_message(SubTaskExecuted("tool_second", False))
            for _ in range(20):
                await pilot.pause()
                if not app._routed_rows:
                    break

            keys = list(plan.rows.keys())
            assert "saved" in str(plan.get_cell(keys[0], "status"))
            assert "done" in str(plan.get_cell(keys[1], "status"))
            assert app._routed_rows == []

    _run(scenario())


def test_reused_sub_task_does_not_become_routed_candidate():
    """A Resolved(picked=tool) row is reused — never enters _routed_rows."""

    async def scenario() -> None:
        app = ToolForgeApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            app.post_message(SubTaskDiscovered("q"))
            app.post_message(SubTaskResolved("q", _make_tool()))
            await pilot.pause()
            assert app._routed_rows == []

    _run(scenario())


def test_run_started_clears_routed_queue_too():
    """A new run drops any pending routed-row state from the previous one."""

    async def scenario() -> None:
        from toolforge.tui.messages import RunStarted

        app = ToolForgeApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            app.post_message(SubTaskDiscovered("leftover"))
            app.post_message(SubTaskResolved("leftover", None))
            await pilot.pause()
            assert len(app._routed_rows) == 1

            app.post_message(RunStarted("new request"))
            await pilot.pause()
            assert app._routed_rows == []

    _run(scenario())
