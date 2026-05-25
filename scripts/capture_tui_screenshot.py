"""Capture an SVG screenshot of the ToolForge TUI for the README.

Runs the app headless via Textual's ``run_test`` pilot at a 120x35 cell size,
seeds the plan DataTable with a realistic mid-run set of rows, then writes
an SVG to ``docs/screenshots/tui.svg``.

Usage:  python scripts/capture_tui_screenshot.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

# Ensure ``src/`` is importable when run from the repo root.
_PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_PROJECT_ROOT / "src"))

from textual.widgets import DataTable, Input  # noqa: E402

from toolforge import config as config_module  # noqa: E402

# Patch the validator before importing the app: avoids ConfigErrorScreen
# popping up if the local .env is incomplete and keeps the screenshot focused
# on the main layout.
config_module.validate = lambda *_: None  # type: ignore[assignment]
# Pin the badge so the screenshot is deterministic — DRY-RUN is the safe
# default that the project itself ships with.
config_module.ALLOW_COMPOSIO_EXECUTION = False  # type: ignore[assignment]

from toolforge.tui.app import (  # noqa: E402
    _STATUS_DONE,
    _STATUS_PLANNING,
    _STATUS_REUSED,
    _STATUS_SAVED,
    ToolForgeApp,
)

_OUTPUT = _PROJECT_ROOT / "docs" / "screenshots" / "tui.svg"


def _seed_plan(app: ToolForgeApp) -> None:
    """Populate plan_view with a representative mid-run set of rows."""
    plan = app.query_one("#plan", DataTable)
    plan.clear()
    rows = [
        ("1", "fetch the CSV from the inbox", "composio", _STATUS_DONE),
        ("2", "parse rows into dicts", "reused", _STATUS_REUSED),
        ("3", "serialise rows to JSON", "build", _STATUS_SAVED),
        ("4", "write JSON to disk", "build", _STATUS_PLANNING),
    ]
    for row in rows:
        plan.add_row(*row)


async def _capture() -> None:
    app = ToolForgeApp()
    async with app.run_test(size=(120, 35)) as pilot:
        await pilot.pause()
        # Set a request in the input bar + as the sub-title to make the
        # screenshot tell a story without needing surrounding caption text.
        request = "convert this CSV to JSON"
        app.query_one("#request", Input).value = request
        app.sub_title = request
        _seed_plan(app)
        # Drop a result line that mirrors what a successful run would render.
        from toolforge.tui.app import _Panel
        app.query_one("#result", _Panel).update(
            '[{"name": "alice"}, {"name": "bob"}]'
        )
        await pilot.pause()
        _OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        app.save_screenshot(filename=_OUTPUT.name, path=str(_OUTPUT.parent))


def main() -> int:
    asyncio.run(_capture())
    print(f"wrote {_OUTPUT.relative_to(_PROJECT_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
