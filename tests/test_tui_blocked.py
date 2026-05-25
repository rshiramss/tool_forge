"""Phase 6 verification — BlockedScreen + structural needs_connection detection.

Two surfaces under test:

* ``BlockedScreen`` renders the missing toolkits, dedupes / sorts them, and
  dismisses cleanly on Esc / OK.
* ``ToolForgeApp.on_run_finished`` inspects ``subtask.routing.route`` (never
  ``state.result`` text) and shows ``BlockedScreen`` instead of rendering a
  partial plan / result when *any* sub-task is blocked.

Run with:  pytest -v tests/test_tui_blocked.py
"""

import asyncio

from textual.widgets import DataTable

from toolforge.state import (
    RequestPlan,
    RoutingDecision,
    SubTask,
    ToolForgeState,
)
from toolforge.tui.app import ToolForgeApp
from toolforge.tui.messages import RunFinished
from toolforge.tui.screens.blocked import BlockedScreen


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


def _blocked_state(missing_toolkits: list[str]) -> ToolForgeState:
    """A ToolForgeState that mimics a real ``flow.gate('blocked')`` outcome."""
    return ToolForgeState(
        user_request="send a slack message",
        plan=RequestPlan(
            subtasks=[
                SubTask(
                    index=0,
                    description="post to #general",
                    routing=RoutingDecision(
                        route="needs_connection",
                        missing_toolkits=missing_toolkits,
                        confidence=0.9,
                    ),
                ),
            ]
        ),
        # The engine writes a prose message here; the TUI must NOT inspect it
        # for control flow. The test populates it precisely so a regression
        # that starts sniffing this text would render it into result_view.
        result="This request needs Composio integrations that are not connected: slack.",
    )


def _happy_state() -> ToolForgeState:
    """A ToolForgeState with a normal route — must NOT show BlockedScreen."""
    return ToolForgeState(
        user_request="print 'hello'",
        plan=RequestPlan(
            subtasks=[
                SubTask(
                    index=0,
                    description="print hello",
                    routing=RoutingDecision(route="build", confidence=0.95),
                ),
            ]
        ),
        result="hello",
    )


# --- BlockedScreen rendering & dismiss paths -------------------------------


def test_blocked_screen_lists_missing_toolkits_sorted_and_deduped():
    """The dialog shows each unique toolkit exactly once, in sorted order."""

    async def scenario() -> None:
        app = ToolForgeApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            app.push_screen(
                BlockedScreen(["slack", "gmail", "slack", "", "github"]),
            )
            await pilot.pause()
            screen = app.screen
            assert isinstance(screen, BlockedScreen)
            assert screen._missing_toolkits == ["github", "gmail", "slack"]

    _run(scenario())


def test_blocked_screen_escape_dismisses():
    """Esc closes the screen and returns to the base view."""

    async def scenario() -> None:
        app = ToolForgeApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            app.push_screen(BlockedScreen(["slack"]))
            await pilot.pause()
            assert isinstance(app.screen, BlockedScreen)
            await pilot.press("escape")
            await _wait_for(
                lambda: not isinstance(app.screen, BlockedScreen), pilot
            )

    _run(scenario())


# --- Structural detection on RunFinished -----------------------------------


def test_run_finished_blocked_shows_screen_and_clears_plan_result():
    """A blocked run pushes BlockedScreen and renders nothing in the body."""

    async def scenario() -> None:
        app = ToolForgeApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            plan = app.query_one("#plan", DataTable)
            # Pre-seed a row so we can prove it gets cleared.
            from toolforge.tui.messages import (
                SubTaskDiscovered,
                SubTaskResolved,
            )
            app.post_message(SubTaskDiscovered("pre"))
            app.post_message(SubTaskResolved("pre", None))
            await pilot.pause()
            assert plan.row_count == 1

            app.post_message(RunFinished(_blocked_state(["slack"])))
            screen = await _wait_for(
                lambda: app.screen if isinstance(app.screen, BlockedScreen) else None,
                pilot,
            )
            assert isinstance(screen, BlockedScreen)
            assert screen._missing_toolkits == ["slack"]
            # Plan and result both empty — never partial, never the prose
            # blocked message.
            assert plan.row_count == 0
            result_text = str(
                app.query_one("#result").render()  # type: ignore[attr-defined]
            )
            assert "needs Composio" not in result_text
            assert "(no result)" in result_text
            assert app._planning_rows == []
            assert app._routed_rows == []

    _run(scenario())


def test_run_finished_happy_path_does_not_show_blocked_screen():
    """A non-blocked run renders the plan + result normally — no modal."""

    async def scenario() -> None:
        app = ToolForgeApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            app.post_message(RunFinished(_happy_state()))
            for _ in range(20):
                await pilot.pause()
            assert not isinstance(app.screen, BlockedScreen)
            plan = app.query_one("#plan", DataTable)
            assert plan.row_count == 1
            result_text = str(
                app.query_one("#result").render()  # type: ignore[attr-defined]
            )
            assert "hello" in result_text

    _run(scenario())


def test_blocked_detection_unions_toolkits_across_subtasks():
    """If two sub-tasks both need different toolkits, both must appear."""

    async def scenario() -> None:
        app = ToolForgeApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            state = ToolForgeState(
                user_request="mixed",
                plan=RequestPlan(
                    subtasks=[
                        SubTask(
                            index=0,
                            description="A",
                            routing=RoutingDecision(
                                route="needs_connection",
                                missing_toolkits=["slack"],
                            ),
                        ),
                        SubTask(
                            index=1,
                            description="B",
                            routing=RoutingDecision(
                                route="needs_connection",
                                missing_toolkits=["gmail", "slack"],
                            ),
                        ),
                    ]
                ),
            )
            app.post_message(RunFinished(state))
            screen = await _wait_for(
                lambda: app.screen if isinstance(app.screen, BlockedScreen) else None,
                pilot,
            )
            assert screen._missing_toolkits == ["gmail", "slack"]

    _run(scenario())


def test_blocked_detection_uses_routing_not_result_text():
    """``state.result`` text containing 'needs_connection' must not trigger."""

    async def scenario() -> None:
        app = ToolForgeApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            # Build a happy plan but a result string mentioning the trigger
            # phrase. Structural detection ignores the prose.
            state = _happy_state()
            state.result = (
                "Some user-visible explanation that mentions "
                "needs_connection — should NOT block."
            )
            app.post_message(RunFinished(state))
            for _ in range(20):
                await pilot.pause()
            assert not isinstance(app.screen, BlockedScreen)

    _run(scenario())
