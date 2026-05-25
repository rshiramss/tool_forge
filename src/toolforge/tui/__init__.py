"""ToolForge Textual TUI.

A phase-built front end over the headless engine. See ``buildtui.md`` for the
overall architecture and the phase plan; this package adds nothing to the
engine's surface for Phases 1–8.
"""

from toolforge.tui.app import ToolForgeApp

__all__ = ["ToolForgeApp"]
