"""Phase 6 verification — the Executor.

Integration tests: argument extraction uses the OpenAI LLM, code execution
uses the Composio Workbench sandbox. Skipped when those are not configured.

Composio execution is gated behind ALLOW_COMPOSIO_EXECUTION. The off-path test
fires nothing (asserted). The on-path test runs a real action and is therefore
skipped unless that flag is explicitly enabled.

Run with:  pytest -v tests/test_executor.py
"""

import pytest

import toolforge.executor as executor_module
from toolforge import config
from toolforge.executor import execute_tool
from toolforge.state import PlanStep, ToolPlan, ToolRecord

pytestmark = pytest.mark.skipif(
    not (config.get("OPENAI_API_KEY") and config.get("COMPOSIO_API_KEY")),
    reason="OPENAI / COMPOSIO not configured — executor tests skipped",
)


def _code_tool(
    name: str, description: str, code: str, args_schema: dict | None = None
) -> ToolRecord:
    return ToolRecord(
        name=name,
        description=description,
        tool_type="code",
        code=code,
        args_schema=args_schema or {},
    )


# --- code-tool execution --------------------------------------------------

def test_code_tool_computes_a_real_answer():
    """A generalized code tool resolves args from the request and computes."""
    tool = _code_tool(
        "square_number",
        "Return the square of a number",
        "def run_tool(args):\n    return args.get('number', 0) ** 2\n",
        args_schema={"number": {"type": "integer", "description": "number to square"}},
    )
    result = execute_tool(tool, "compute the square of 7")
    assert "49" in result


def test_code_tool_with_no_resolvable_args_does_not_crash():
    """A request with no usable value still runs (run_tool tolerates missing keys)."""
    tool = _code_tool(
        "double_number",
        "Return double of a number",
        "def run_tool(args):\n    return args.get('number', 0) * 2\n",
        args_schema={"number": {"type": "integer", "description": "number to double"}},
    )
    result = execute_tool(tool, "run the doubling tool")
    assert isinstance(result, str) and result


def test_code_tool_generalizes_across_requests():
    """One saved code tool serves different requests' values — generalization."""
    tool = _code_tool(
        "square_number",
        "Return the square of a number",
        "def run_tool(args):\n    return args.get('number', 0) ** 2\n",
        args_schema={"number": {"type": "integer", "description": "number to square"}},
    )
    assert "49" in execute_tool(tool, "square of 7")
    assert "81" in execute_tool(tool, "what is 9 squared")


def test_execute_tool_rejects_empty_request():
    """An empty request fails fast."""
    tool = _code_tool("noop", "does nothing", "def run_tool(args):\n    return args\n")
    with pytest.raises(ValueError):
        execute_tool(tool, "")


# --- composio-tool execution (gated) --------------------------------------

# A read-only action — safe to fire even when execution is enabled (no mutation).
_COMPOSIO_TOOL = ToolRecord(
    name="github_list_repositories",
    description="List the authenticated user's GitHub repositories",
    tool_type="composio",
    plan=ToolPlan(
        steps=[
            PlanStep(
                toolkit="github",
                action="GITHUB_LIST_REPOSITORIES_FOR_THE_AUTHENTICATED_USER",
                arg_mapping={},
                purpose="List the user's repositories",
            )
        ]
    ),
)


def test_composio_tool_off_prepares_plan_and_fires_nothing(monkeypatch):
    """With ALLOW_COMPOSIO_EXECUTION off, the Executor prepares the plan and
    fires no real Composio action."""
    monkeypatch.setattr(config, "ALLOW_COMPOSIO_EXECUTION", False)
    monkeypatch.setattr(
        executor_module, "_resolve_composio_args",
        lambda tool, request, context="": [
            ("GITHUB_LIST_REPOSITORIES_FOR_THE_AUTHENTICATED_USER", {})
        ],
    )

    def _fail_if_fired(tool, steps):
        raise AssertionError("a real Composio action fired with the flag off")

    monkeypatch.setattr(executor_module, "_fire_composio", _fail_if_fired)

    result = execute_tool(_COMPOSIO_TOOL, "list my GitHub repositories")
    assert "NOT executed" in result
    assert "GITHUB_LIST_REPOSITORIES_FOR_THE_AUTHENTICATED_USER" in result


@pytest.mark.skipif(
    not config.ALLOW_COMPOSIO_EXECUTION,
    reason="ALLOW_COMPOSIO_EXECUTION is off — real-action execution not tested",
)
def test_composio_tool_on_executes_for_real():
    """With the flag on, the Executor replays the plan through Composio (a
    read-only action — no mutation)."""
    result = execute_tool(_COMPOSIO_TOOL, "list my GitHub repositories")
    assert "executed" in result.lower()
