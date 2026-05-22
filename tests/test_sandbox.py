"""Phase 3 verification — validation sandbox.

Integration tests: they run code in Composio's remote Workbench. Skipped when
Composio is not configured. The genuine 3-minute timeout test is marked `slow`
and excluded from the default run (see pyproject.toml).

Run with:         pytest -v tests/test_sandbox.py
Include timeout:  pytest -v -m slow tests/test_sandbox.py
"""

import pytest

from toolforge import config
from toolforge.sandbox import validate_code

pytestmark = pytest.mark.skipif(
    not (config.get("COMPOSIO_API_KEY") and config.get("COMPOSIO_USER_ID")),
    reason="Composio not configured — sandbox tests skipped",
)


def test_good_code_passes():
    """A known-good snippet passes, with its stdout captured."""
    result = validate_code('print("toolforge sandbox ok")')
    assert result.passed is True
    assert "toolforge sandbox ok" in result.stdout


def test_syntax_error_fails():
    """A snippet with a syntax error fails, with the error captured."""
    result = validate_code("def broken(:\n    pass")
    assert result.passed is False
    assert result.stderr or result.error


def test_runtime_error_fails():
    """A snippet that raises at runtime fails, with the traceback captured."""
    result = validate_code('raise RuntimeError("boom")')
    assert result.passed is False
    assert (
        "boom" in result.stderr
        or "RuntimeError" in result.stderr
        or "boom" in result.error
    )


def test_exercise_is_appended_and_run():
    """The optional exercise snippet runs against the tool code."""
    code = "def run_tool(x):\n    return x * 2"
    exercise = "print('result:', run_tool(21))"
    result = validate_code(code, exercise=exercise)
    assert result.passed is True
    assert "result: 42" in result.stdout


def test_empty_code_raises():
    """Empty code fails fast without calling the sandbox."""
    with pytest.raises(ValueError):
        validate_code("")


def test_network_import_is_rejected():
    """A tool importing `requests` is rejected — code tools must be pure logic."""
    result = validate_code("import requests\nprint(requests)")
    assert result.passed is False
    assert "requests" in result.error
    assert "Composio plan" in result.error


def test_imaplib_import_is_rejected():
    """The original bug: an email tool importing `imaplib` is rejected outright."""
    result = validate_code("import imaplib\n\ndef run_tool(x):\n    return x")
    assert result.passed is False
    assert "imaplib" in result.error


def test_from_import_of_a_network_module_is_rejected():
    """`from urllib.request import ...` is caught too, not just plain imports."""
    result = validate_code("from urllib.request import urlopen\nprint(urlopen)")
    assert result.passed is False
    assert "urllib" in result.error


def test_pure_logic_stdlib_imports_are_allowed():
    """Pure-logic stdlib imports (json, math) are not forbidden."""
    code = "import json, math\n"
    exercise = "print(json.dumps({'v': math.factorial(5)}))"
    result = validate_code(code, exercise=exercise)
    assert result.passed is True
    assert '"v": 120' in result.stdout


@pytest.mark.slow
def test_timeout_is_a_failure_not_a_crash():
    """Code exceeding the 180s sandbox limit returns passed=False, not a crash."""
    result = validate_code("import time\ntime.sleep(200)")
    assert result.passed is False
    assert result.error or result.stderr
