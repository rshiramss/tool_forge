"""Phase 7 verification — LIVE/DRY-RUN badge, resize floor, ConfigError screen.

Each test stubs ``config.validate`` so the result is deterministic regardless
of the local ``.env``. The badge tests patch ``config.ALLOW_COMPOSIO_EXECUTION``
before constructing the app — the badge is cached on construction so the
user sees a single, stable value through the session (see ``_live_mode``).

Run with:  pytest -v tests/test_tui_polish.py
"""

import asyncio

from textual import events
from textual.geometry import Size

from toolforge import config as config_module
from toolforge.tui.app import ToolForgeApp
from toolforge.tui.screens.config_error import ConfigErrorScreen
from toolforge.tui.screens.too_small import TooSmallScreen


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


def _patch_validate_ok(monkeypatch):
    """No-op ``config.validate`` so on_mount does not push ConfigErrorScreen."""
    monkeypatch.setattr(config_module, "validate", lambda *_: None)


# --- LIVE / DRY-RUN badge --------------------------------------------------


def test_title_badge_reads_dry_run_when_composio_execution_disabled(monkeypatch):
    _patch_validate_ok(monkeypatch)
    monkeypatch.setattr(config_module, "ALLOW_COMPOSIO_EXECUTION", False)

    async def scenario() -> None:
        app = ToolForgeApp()
        assert app._live_mode is False
        async with app.run_test() as pilot:
            await pilot.pause()
            assert "DRY-RUN" in app.title
            assert "LIVE" not in app.title

    _run(scenario())


def test_title_badge_reads_live_when_composio_execution_enabled(monkeypatch):
    _patch_validate_ok(monkeypatch)
    monkeypatch.setattr(config_module, "ALLOW_COMPOSIO_EXECUTION", True)

    async def scenario() -> None:
        app = ToolForgeApp()
        assert app._live_mode is True
        async with app.run_test() as pilot:
            await pilot.pause()
            assert "LIVE" in app.title

    _run(scenario())


# --- TooSmallScreen on resize ---------------------------------------------


def test_resize_below_floor_pushes_too_small_screen(monkeypatch):
    _patch_validate_ok(monkeypatch)

    async def scenario() -> None:
        app = ToolForgeApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            assert app._too_small_screen is None
            # Simulate a resize event from below the floor.
            small = Size(60, 20)
            app.post_message(events.Resize(small, small))
            await _wait_for(
                lambda: isinstance(app.screen, TooSmallScreen), pilot
            )
            screen = app.screen
            assert isinstance(screen, TooSmallScreen)
            assert screen.width == 60
            assert screen.height == 20

    _run(scenario())


def test_resize_back_above_floor_pops_too_small_screen(monkeypatch):
    _patch_validate_ok(monkeypatch)

    async def scenario() -> None:
        app = ToolForgeApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            small = Size(70, 20)
            app.post_message(events.Resize(small, small))
            await _wait_for(
                lambda: isinstance(app.screen, TooSmallScreen), pilot
            )
            ok = Size(100, 30)
            app.post_message(events.Resize(ok, ok))
            await _wait_for(
                lambda: not isinstance(app.screen, TooSmallScreen), pilot
            )
            assert app._too_small_screen is None

    _run(scenario())


def test_resize_updates_displayed_size_without_remounting(monkeypatch):
    _patch_validate_ok(monkeypatch)

    async def scenario() -> None:
        app = ToolForgeApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            first = Size(60, 20)
            app.post_message(events.Resize(first, first))
            await _wait_for(
                lambda: isinstance(app.screen, TooSmallScreen), pilot
            )
            initial_screen = app.screen
            second = Size(70, 22)
            app.post_message(events.Resize(second, second))
            # Wait until the displayed numbers reflect the new size, but
            # crucially the *same* screen instance is still active — we
            # never push a duplicate TooSmallScreen.
            await _wait_for(
                lambda: app._too_small_screen is initial_screen
                and app._too_small_screen.width == 70
                and app._too_small_screen.height == 22,
                pilot,
            )
            assert app.screen is initial_screen

    _run(scenario())


# --- ConfigError screen ---------------------------------------------------


def test_config_error_on_mount_shows_friendly_screen(monkeypatch):
    """When config.validate raises, on_mount pushes ConfigErrorScreen."""

    def _raise(*_):
        raise config_module.ConfigError(
            "Missing required environment variables: COMPOSIO_API_KEY"
        )

    monkeypatch.setattr(config_module, "validate", _raise)

    async def scenario() -> None:
        app = ToolForgeApp()
        async with app.run_test() as pilot:
            screen = await _wait_for(
                lambda: app.screen if isinstance(app.screen, ConfigErrorScreen) else None,
                pilot,
            )
            assert isinstance(screen, ConfigErrorScreen)
            assert app._config_error_shown is True
            assert "COMPOSIO_API_KEY" in screen._message
            await pilot.press("escape")
            await _wait_for(
                lambda: not isinstance(app.screen, ConfigErrorScreen), pilot
            )

    _run(scenario())


def test_config_error_screen_is_skipped_when_validation_passes(monkeypatch):
    _patch_validate_ok(monkeypatch)

    async def scenario() -> None:
        app = ToolForgeApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            assert app._config_error_shown is False
            assert not isinstance(app.screen, ConfigErrorScreen)

    _run(scenario())
