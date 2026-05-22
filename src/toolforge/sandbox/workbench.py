"""Validation sandbox backed by Composio's remote Workbench.

The Workbench (`COMPOSIO_REMOTE_WORKBENCH`) is a persistent remote Python
sandbox, exposed as a meta tool on the Composio session. ToolForge sends a
piece of code there, runs it in isolation, and reads back the result to decide
whether the code works.

Syntax errors are caught locally with `compile()` first — the remote sandbox
silently treats an unparseable cell as a no-op, so it gives no signal for them.

Code tools must be **pure logic**. Before running anything, the code is scanned
for imports of network, auth, or protocol libraries; any such import is rejected
without ever reaching the sandbox. A tool that needs an external service must be
a Composio plan, not generated code.

The Workbench enforces a hard 3-minute (180s) execution cap. Hitting it is
reported as a failed validation — never as a crash.

`validate_code` is the single public entry point (see sandbox/__init__.py).
"""

import ast
from functools import lru_cache
from typing import Any

from toolforge.composio_layer.client import get_session
from toolforge.state import ValidationResult

_WORKBENCH_TOOL = "COMPOSIO_REMOTE_WORKBENCH"

# Substrings that suggest the sandbox time limit was hit.
_TIMEOUT_MARKERS = ("timeout", "time limit", "timed out")

# Top-level modules a pure-logic code tool must never import. Importing one
# means the tool is reaching an external service — that belongs in a Composio
# plan. Matched against the root of any imported module.
_FORBIDDEN_IMPORTS = frozenset({
    # stdlib network / protocol
    "socket", "ssl", "http", "urllib", "ftplib", "imaplib", "smtplib",
    "poplib", "nntplib", "telnetlib", "xmlrpc",
    # third-party HTTP / API clients
    "requests", "httpx", "urllib3", "aiohttp", "httplib2",
    "websocket", "websockets",
    # remote access / cloud SDKs
    "paramiko", "fabric", "boto3", "botocore",
})


def _attr(obj: Any, *names: str, default: Any = None) -> Any:
    """Read a field from a dict or an object, trying each name in order.

    Composio SDK return types vary; this tolerates both shapes.
    """
    for name in names:
        if isinstance(obj, dict):
            if name in obj:
                return obj[name]
        elif hasattr(obj, name):
            return getattr(obj, name)
    return default


@lru_cache(maxsize=1)
def _workbench_tool() -> Any:
    """Return the COMPOSIO_REMOTE_WORKBENCH tool from the Composio session.

    The session exposes the workbench as a CrewAI-wrapped meta tool; it is
    invoked by calling ``.run(...)`` on the wrapper.
    """
    for tool in get_session().tools():
        if getattr(tool, "name", "") == _WORKBENCH_TOOL:
            return tool
    raise RuntimeError(
        f"{_WORKBENCH_TOOL} not found in the Composio session's tools"
    )


def _to_validation_result(response: Any) -> ValidationResult:
    """Map a Workbench execution response onto a ValidationResult.

    The workbench returns ``{data: {stdout, stderr, results, error}, error,
    successful}``. A run failed if ``successful`` is False or ``error`` is set.
    """
    data = _attr(response, "data", default={}) or {}
    stdout = str(_attr(data, "stdout", default="") or "")
    stderr = str(_attr(data, "stderr", default="") or "")
    results = str(_attr(data, "results", default="") or "")
    error = str(
        _attr(response, "error", default="")
        or _attr(data, "error", default="")
        or ""
    )

    successful = _attr(response, "successful", default=None)
    if successful is None:
        successful = _attr(data, "successful", default=True)

    passed = successful is not False and not error

    # On failure the workbench puts the traceback detail in `results`; surface
    # it as stderr so a later rebuild step has something to work with.
    detail = stderr or (results if not passed else "")

    if not passed and not error:
        haystack = (stderr + " " + results).lower()
        if any(marker in haystack for marker in _TIMEOUT_MARKERS):
            error = "execution exceeded the sandbox's 3-minute (180s) time limit"

    return ValidationResult(passed=passed, stdout=stdout, stderr=detail, error=error)


def forbidden_import(script: str) -> str | None:
    """Return the first forbidden module the script imports, or None.

    Scans the AST for ``import`` and ``from ... import`` statements and matches
    the root module against ``_FORBIDDEN_IMPORTS``. Assumes the script already
    parses — syntax errors are handled before this is called.
    """
    try:
        tree = ast.parse(script)
    except SyntaxError:
        return None

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", 1)[0]
                if root in _FORBIDDEN_IMPORTS:
                    return root
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".", 1)[0]
            if root in _FORBIDDEN_IMPORTS:
                return root
    return None


def validate_code(code: str, exercise: str | None = None) -> ValidationResult:
    """Run a piece of Python in the sandbox and report whether it works.

    Args:
        code: The tool code to validate.
        exercise: Optional snippet appended after the code to exercise it
            (for example, a call to the tool's entry function).

    Returns:
        A ValidationResult with the pass/fail verdict and captured output.
        Code that imports a network/auth/protocol library fails here, before
        the sandbox is ever called.

    Raises:
        ValueError: if ``code`` is empty.
    """
    if not code or not code.strip():
        raise ValueError("validate_code: code must be a non-empty string")

    script = code if not exercise else f"{code}\n\n{exercise}\n"

    # Catch syntax errors locally — deterministic and fast. The remote sandbox
    # silently treats an unparseable cell as a no-op, so it gives no signal.
    try:
        compile(script, "<tool>", "exec")
    except SyntaxError as exc:
        return ValidationResult(
            passed=False,
            error=f"SyntaxError: {exc.msg} (line {exc.lineno})",
            stderr=str(exc),
        )

    # Pure-logic guard: a network/auth/protocol import means the tool is
    # reaching an external service. Reject it here, without running anything.
    forbidden = forbidden_import(script)
    if forbidden is not None:
        return ValidationResult(
            passed=False,
            error=(
                f"forbidden import '{forbidden}': code tools must be pure logic "
                "— use a Composio plan for anything that touches an external service"
            ),
        )

    try:
        response = _workbench_tool().run(
            code_to_execute=script,
            thought="Validate a generated ToolForge tool.",
            current_step="VALIDATING_TOOL",
        )
    except Exception as exc:  # network failure, HTTP timeout, SDK error
        # A sandbox failure is a failed validation — never crash the caller.
        return ValidationResult(
            passed=False,
            error=f"sandbox execution failed: {exc}",
        )

    return _to_validation_result(response)
