"""Entry point for ``python -m toolforge.tui``.

Constructs and runs :class:`ToolForgeApp`. Kept intentionally thin — every
behavioural choice lives in :mod:`toolforge.tui.app`.
"""

import sys

from toolforge.tui.app import ToolForgeApp


def main() -> int:
    """Run the TUI. Returns a process exit code."""
    ToolForgeApp().run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
