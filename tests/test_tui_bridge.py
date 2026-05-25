"""Phase 3 verification — the TuiInteraction threading bridge.

These pilots run the real ``ToolForgeApp`` inside Textual's headless test
harness and spawn a *real* background thread to play the role of the engine
worker. ``call_from_thread`` raises if invoked from the app's own thread, so
fake-worker shortcuts that pump messages from the asyncio loop will not
exercise the bridge correctly — only a real thread does.

Run with:  pytest -v tests/test_tui_bridge.py
"""

import asyncio
import threading
import time

import pytest

from toolforge.tui.app import ToolForgeApp
from toolforge.tui.interaction import (
    EchoModalScreen,
    TuiInteraction,
    _Cancelled,
)


def _run(coro):
    """Run an async pilot from a plain (sync) pytest test.

    The project does not depend on pytest-asyncio; ``asyncio.run`` is the
    smallest hammer that makes ``run_test()`` usable here.
    """
    return asyncio.run(coro)


async def _wait_for_modal(app: ToolForgeApp, pilot, *, attempts: int = 100):
    """Pump the event loop until the active screen is the bridge modal."""
    for _ in range(attempts):
        await pilot.pause()
        if isinstance(app.screen, EchoModalScreen):
            return app.screen
        await asyncio.sleep(0.01)
    raise AssertionError("EchoModalScreen never mounted")


async def _join(thread: threading.Thread, pilot, *, attempts: int = 200) -> None:
    """Pump the event loop until the worker thread exits."""
    for _ in range(attempts):
        if not thread.is_alive():
            return
        await pilot.pause()
        await asyncio.sleep(0.01)
    raise AssertionError("worker thread never exited")


def test_modal_round_trip_unblocks_worker_with_value():
    """Worker starts → modal mounts → dismiss → worker returns the value."""

    async def scenario() -> None:
        app = ToolForgeApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            bridge = TuiInteraction(app)

            result: dict[str, object] = {}

            def worker() -> None:
                try:
                    result["value"] = bridge.ask_echo("yes or no?")
                except Exception as exc:
                    result["error"] = exc

            thread = threading.Thread(target=worker, daemon=True)
            thread.start()

            screen = await _wait_for_modal(app, pilot)
            assert isinstance(screen, EchoModalScreen)

            # Dismiss with a recognisable value; the worker must wake with it.
            screen.dismiss("yes")
            await _join(thread, pilot)

            assert "error" not in result, result.get("error")
            assert result["value"] == "yes"
            # Registration must be cleared on the normal-completion path.
            assert app._active_modal is None

    _run(scenario())


def test_timeout_raises_cancelled_when_no_answer_arrives():
    """No dismiss within the timeout → worker raises ``_Cancelled``."""

    async def scenario() -> None:
        app = ToolForgeApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            # Tiny timeout so the test finishes in milliseconds.
            bridge = TuiInteraction(app, timeout=0.2)

            result: dict[str, object] = {}

            def worker() -> None:
                try:
                    result["value"] = bridge.ask_echo("you will time out")
                except _Cancelled as exc:
                    result["cancelled"] = str(exc)
                except Exception as exc:
                    result["error"] = exc

            thread = threading.Thread(target=worker, daemon=True)
            thread.start()

            # Make sure the modal actually mounts before we let the timeout
            # fire — otherwise we would be testing the wrong code path.
            await _wait_for_modal(app, pilot)
            await _join(thread, pilot)

            assert "error" not in result, result.get("error")
            assert "value" not in result
            assert result.get("cancelled") == "prompt timed out"
            assert app._active_modal is None

    _run(scenario())


def test_unmount_releases_pending_worker_with_cancelled():
    """App tears down with a modal open → worker raises ``_Cancelled``.

    Verifies the ``_SHUTDOWN_SENTINEL`` / ``on_unmount`` path: no pinned
    thread, no orphaned event, the run failure is observable to the worker.
    """

    async def scenario() -> None:
        app = ToolForgeApp()
        # Long timeout so the test fails loudly if shutdown does *not*
        # release the worker — we never want to fall back to the timeout.
        bridge = TuiInteraction(app, timeout=30.0)

        result: dict[str, object] = {}

        def worker() -> None:
            try:
                result["value"] = bridge.ask_echo("shutdown me")
            except _Cancelled as exc:
                result["cancelled"] = str(exc)
            except Exception as exc:
                result["error"] = exc

        thread = threading.Thread(target=worker, daemon=True)

        async with app.run_test() as pilot:
            await pilot.pause()
            thread.start()
            await _wait_for_modal(app, pilot)
            assert app._active_modal is not None
            # Exiting the ``async with`` block unmounts the app, which fires
            # ``on_unmount`` and should release the waiter.

        # Outside the context the app is torn down; the thread must exit
        # quickly. A real shutdown leak would hang here indefinitely — guard
        # with a wall-clock deadline so a failure surfaces as an assertion.
        deadline = time.monotonic() + 5.0
        while thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert not thread.is_alive(), "worker thread was not released on unmount"

        assert "error" not in result, result.get("error")
        assert "value" not in result
        assert result.get("cancelled") == "app shutting down"

    _run(scenario())


@pytest.mark.skip(reason="developer aid; uncomment to drive the modal by hand")
def test_dev_aid_launch_app() -> None:  # pragma: no cover
    ToolForgeApp().run()
