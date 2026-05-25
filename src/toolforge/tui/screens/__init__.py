"""Modal screens used by the TUI bridge.

Each screen returns a typed value via ``dismiss(value)``; ``TuiInteraction``
mounts the screen on the UI thread and blocks the engine worker thread on a
``threading.Event`` until the dismiss callback fires (see
``tui/interaction.py``).
"""
