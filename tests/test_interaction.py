"""Phase 8 verification — the interaction layer.

Pure unit tests — no API keys, no network.

Run with:  pytest -v tests/test_interaction.py
"""

from toolforge.interaction import ConsoleInteraction, NonInteractive
from toolforge.state import ToolMatch, ToolRecord


def _match(name: str, score: float) -> ToolMatch:
    tool = ToolRecord(name=name, description="does a thing", tool_type="code", code="x")
    return ToolMatch(tool=tool, score=score)


def test_noninteractive_never_reuses_or_saves():
    """The default interaction picks nothing and saves nothing."""
    interaction = NonInteractive()
    assert interaction.pick_tool("query", [_match("a", 0.99)]) is None
    assert interaction.confirm_save(_match("a", 0.99).tool, "ok") is False


def test_console_pick_returns_the_chosen_tool(monkeypatch):
    """Entering a match's number returns that tool."""
    monkeypatch.setattr("builtins.input", lambda *_: "2")
    matches = [_match("first", 0.8), _match("second", 0.7)]
    picked = ConsoleInteraction().pick_tool("query", matches)
    assert picked is not None and picked.name == "second"


def test_console_pick_skips_on_blank_input(monkeypatch):
    """Pressing Enter (blank) skips reuse — builds fresh."""
    monkeypatch.setattr("builtins.input", lambda *_: "")
    assert ConsoleInteraction().pick_tool("query", [_match("a", 0.9)]) is None


def test_console_pick_skips_on_out_of_range(monkeypatch):
    """A number outside the match list skips rather than crashing."""
    monkeypatch.setattr("builtins.input", lambda *_: "9")
    assert ConsoleInteraction().pick_tool("query", [_match("a", 0.9)]) is None


def test_console_pick_with_no_matches_returns_none():
    """No matches → no prompt, no reuse."""
    assert ConsoleInteraction().pick_tool("query", []) is None


def test_console_confirm_save(monkeypatch):
    """'y' confirms a save; anything else declines."""
    tool = _match("a", 0.9).tool
    monkeypatch.setattr("builtins.input", lambda *_: "y")
    assert ConsoleInteraction().confirm_save(tool, "ok") is True
    monkeypatch.setattr("builtins.input", lambda *_: "n")
    assert ConsoleInteraction().confirm_save(tool, "ok") is False
