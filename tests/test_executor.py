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
        executor_module, "_resolve_one_step",
        lambda step, persisted, request, upstream, prior_outputs: {},
    )

    def _fail_if_fired(slug, args, tool_name):
        raise AssertionError("a real Composio action fired with the flag off")

    monkeypatch.setattr(executor_module, "_fire_one", _fail_if_fired)

    result = execute_tool(_COMPOSIO_TOOL, "list my GitHub repositories")
    assert "NOT executed" in result
    assert "GITHUB_LIST_REPOSITORIES_FOR_THE_AUTHENTICATED_USER" in result


def test_composio_step_two_sees_step_one_output(monkeypatch):
    """Step 2's arg resolver must see step 1's structured response — this is
    the fix for the Gmail chaining bug where step 2's ``message_id`` was empty
    because all step args were resolved before step 1 ran."""
    monkeypatch.setattr(config, "ALLOW_COMPOSIO_EXECUTION", True)

    two_step = ToolRecord(
        name="gmail_extract_subjects",
        description="Fetch recent emails then read each by id",
        tool_type="composio",
        plan=ToolPlan(
            steps=[
                PlanStep(
                    toolkit="gmail",
                    action="GMAIL_FETCH_EMAILS",
                    arg_mapping={},
                    purpose="List recent email IDs",
                ),
                PlanStep(
                    toolkit="gmail",
                    action="GMAIL_FETCH_MESSAGE_BY_MESSAGE_ID",
                    arg_mapping={"message_id": "from step 1"},
                    purpose="Read each email by ID",
                ),
            ]
        ),
    )

    seen_prior_for_step_two: list[dict] = []

    def fake_resolve(step, persisted, request, upstream, prior_outputs):
        if step.action == "GMAIL_FETCH_EMAILS":
            return {"max_results": 5}
        # Step 2: capture what the resolver saw so we can assert on it.
        seen_prior_for_step_two.extend(prior_outputs)
        # And demonstrate the resolver CAN pull the messageId out now.
        msg_id = ""
        for entry in prior_outputs:
            resp = entry.get("response", {})
            messages = resp.get("messages", [])
            if messages:
                msg_id = messages[0].get("messageId", "")
                break
        return {"message_id": msg_id}

    def fake_fire(slug, args, tool_name):
        if slug == "GMAIL_FETCH_EMAILS":
            return {"messages": [{"messageId": "abc123"}]}, None
        return {"subject": "Hello"}, None

    monkeypatch.setattr(executor_module, "_resolve_one_step", fake_resolve)
    monkeypatch.setattr(executor_module, "_fire_one", fake_fire)

    result = execute_tool(two_step, "extract subjects from my last 5 emails")
    assert "STRUCTURED_OUTPUTS:" in result
    assert "abc123" in result
    # Step 2's resolver saw step 1's actual response data:
    assert any(
        entry.get("response", {}).get("messages") == [{"messageId": "abc123"}]
        for entry in seen_prior_for_step_two
    )


def test_composio_chain_stops_on_step_error(monkeypatch):
    """If step 1 errors, the chain stops — step 2 never fires."""
    monkeypatch.setattr(config, "ALLOW_COMPOSIO_EXECUTION", True)

    two_step = ToolRecord(
        name="halt_on_error",
        description="Two-step plan; step 1 will fail",
        tool_type="composio",
        plan=ToolPlan(
            steps=[
                PlanStep(toolkit="gmail", action="STEP_ONE", purpose="fail here"),
                PlanStep(toolkit="gmail", action="STEP_TWO", purpose="should not run"),
            ]
        ),
    )

    fired: list[str] = []

    monkeypatch.setattr(
        executor_module, "_resolve_one_step",
        lambda step, persisted, request, upstream, prior_outputs: {},
    )

    def fake_fire(slug, args, tool_name):
        fired.append(slug)
        if slug == "STEP_ONE":
            return {}, "boom"
        return {"ok": True}, None

    monkeypatch.setattr(executor_module, "_fire_one", fake_fire)

    result = execute_tool(two_step, "run two steps")
    assert fired == ["STEP_ONE"]               # step 2 never fired
    assert "boom" in result
    assert "1 error(s)" in result


@pytest.mark.skipif(
    not config.ALLOW_COMPOSIO_EXECUTION,
    reason="ALLOW_COMPOSIO_EXECUTION is off — real-action execution not tested",
)
def test_composio_tool_on_executes_for_real():
    """With the flag on, the Executor replays the plan through Composio (a
    read-only action — no mutation)."""
    result = execute_tool(_COMPOSIO_TOOL, "list my GitHub repositories")
    assert "executed" in result.lower()
