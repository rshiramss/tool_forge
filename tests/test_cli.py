"""CLI entry-point verification.

The fast tests monkeypatch `run_toolforge`, so they need no API keys. The
end-to-end test runs the real flow and is skipped when keys are absent; it
cleans up any tool it builds.

Run with:  pytest -v tests/test_cli.py
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

import toolforge.cli as cli_module
from toolforge import config
from toolforge.cli import main
from toolforge.registry.client import cursor
from toolforge.state import RequestPlan, RoutingDecision, SubTask, ToolForgeState

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC = _REPO_ROOT / "src"


# --- fast tests (no API keys needed) --------------------------------------

def test_cli_no_request_shows_usage(capsys):
    """With no request, the CLI prints usage and exits non-zero."""
    code = main([])
    assert code == 1
    assert "Usage" in capsys.readouterr().err


def test_cli_formats_plan_and_result(capsys, monkeypatch):
    """A successful run prints the decomposition plan and the result."""
    canned = ToolForgeState(
        user_request="x",
        plan=RequestPlan(subtasks=[
            SubTask(
                index=0,
                description="square a number",
                routing=RoutingDecision(route="build", tool_spec="x"),
            )
        ]),
        result="the answer is 49",
    )
    monkeypatch.setattr(
        cli_module, "run_toolforge", lambda request, interaction=None: canned
    )

    code = main(["do", "something"])
    out = capsys.readouterr().out
    assert code == 0
    assert "Plan: 1 sub-task" in out
    assert "[build] square a number" in out
    assert "the answer is 49" in out


def test_cli_handles_errors_readably(capsys, monkeypatch):
    """An engine failure surfaces as a readable message, not a traceback."""
    def boom(request, interaction=None):
        raise RuntimeError("snowflake connection refused")

    monkeypatch.setattr(cli_module, "run_toolforge", boom)

    code = main(["do", "something"])
    err = capsys.readouterr().err
    assert code == 1
    assert "ToolForge failed" in err
    assert "snowflake connection refused" in err
    assert "Traceback" not in err  # no raw stack trace


def test_cli_module_is_invokable():
    """`python -m toolforge` runs (with no args it prints usage, exits 1)."""
    env = {**os.environ, "PYTHONPATH": str(_SRC)}
    result = subprocess.run(
        [sys.executable, "-m", "toolforge"],
        capture_output=True, text=True, env=env, cwd=str(_REPO_ROOT),
        timeout=60,
    )
    assert result.returncode == 1
    assert "Usage" in result.stderr


# --- end-to-end test (needs API keys) -------------------------------------

pytestmark = []


def _tool_names() -> set[str]:
    with cursor() as cur:
        cur.execute("SELECT name FROM tools")
        return {row[0] for row in cur.fetchall()}


@pytest.mark.skipif(
    not (
        config.get("OPENAI_API_KEY")
        and config.get("COMPOSIO_API_KEY")
        and config.get("SNOWFLAKE_PASSWORD")
    ),
    reason="OPENAI / COMPOSIO / Snowflake not all configured",
)
def test_cli_runs_end_to_end(capsys, monkeypatch):
    """The CLI builds and runs a request end to end.

    Stdin is stubbed to empty input — skip every reuse prompt, decline every
    save prompt — so the CLI's ConsoleInteraction never blocks.
    """
    monkeypatch.setattr("builtins.input", lambda *_: "")
    before = _tool_names()
    try:
        code = main(["compute", "the", "factorial", "of", "an", "integer"])
        out = capsys.readouterr().out
        assert code == 0
        assert "Result:" in out
        assert "[build]" in out          # built fresh (reuse was skipped)
    finally:
        for name in _tool_names() - before:
            with cursor() as cur:
                cur.execute("DELETE FROM tools WHERE name = %s", (name,))
