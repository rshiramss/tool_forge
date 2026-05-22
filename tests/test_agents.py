"""Phase 4 verification — the four agents.

Integration tests: they use the OpenAI LLM, the Snowflake registry, the OpenAI
embedding API, and Composio. Skipped automatically when those are not all
configured. Registry-writing tests clean up after themselves.

Run with:  pytest -v tests/test_agents.py
"""

import pytest

from toolforge import config
from toolforge.agents import build_code_tool, build_composio_tool, plan, validate_tool
from toolforge.agents.composio_agent import _dedup_steps
from toolforge.naming import is_valid_tool_name
from toolforge.registry import save_tool
from toolforge.registry.client import cursor
from toolforge.state import PlanStep, ToolPlan, ToolRecord
from toolforge.tools import load_registry_tool, search_registry

pytestmark = pytest.mark.skipif(
    not (
        config.get("OPENAI_API_KEY")
        and config.get("COMPOSIO_API_KEY")
        and config.get("SNOWFLAKE_PASSWORD")
    ),
    reason="OPENAI / COMPOSIO / Snowflake not all configured",
)

# --- Planner --------------------------------------------------------------
#
# The Planner no longer has a registry route — reuse is user-driven (Phase 8),
# surfaced before the Planner runs. The Planner only decides how to build.

def test_planner_routes_to_composio():
    """A request a connected Composio toolkit covers routes to composio."""
    decision = plan("create a new issue in a GitHub repository")
    assert decision.route == "composio"


def test_planner_routes_to_build_for_pure_logic():
    """A pure-logic request routes to build, with a spec."""
    decision = plan("calculate the factorial of a given integer")
    assert decision.route == "build"
    assert decision.tool_spec


def test_planner_routes_to_needs_connection_for_unconnected_toolkit():
    """A request needing an un-connected toolkit routes to needs_connection."""
    decision = plan("send a message to a channel in Slack")
    assert decision.route == "needs_connection"
    assert decision.missing_toolkits


# --- Composio Agent -------------------------------------------------------

def test_composio_agent_builds_a_plan():
    """The Composio Agent returns a composio ToolRecord with plan steps."""
    record = build_composio_tool("create a new issue in a GitHub repository")
    assert isinstance(record, ToolRecord)
    assert record.tool_type == "composio"
    assert record.plan is not None and record.plan.steps
    assert is_valid_tool_name(record.name)
    assert any(
        "github" in step.toolkit.lower() or step.action.upper().startswith("GITHUB")
        for step in record.plan.steps
    )


def test_composio_agent_rejects_empty_request():
    """An empty request fails fast."""
    with pytest.raises(ValueError):
        build_composio_tool("")


def test_dedup_steps_collapses_repeated_paginated_actions():
    """Consecutive steps repeating one action (mis-paginated) collapse to one."""
    plan = ToolPlan(steps=[
        PlanStep(toolkit="github", action="GITHUB_LIST_REPOS", purpose="page 1"),
        PlanStep(toolkit="github", action="GITHUB_LIST_REPOS", purpose="page 2"),
        PlanStep(toolkit="github", action="GITHUB_LIST_REPOS", purpose="page 3"),
        PlanStep(
            toolkit="googledocs",
            action="GOOGLEDOCS_CREATE_DOCUMENT_MARKDOWN",
            purpose="doc",
        ),
    ])
    deduped = _dedup_steps(plan)
    assert [s.action for s in deduped.steps] == [
        "GITHUB_LIST_REPOS",
        "GOOGLEDOCS_CREATE_DOCUMENT_MARKDOWN",
    ]


# --- Code Builder ---------------------------------------------------------

def test_code_builder_returns_generalized_toolrecord():
    """The Code Builder returns a code ToolRecord with run_tool(args), a
    populated args_schema, and a generalized description."""
    record = build_code_tool("return the square of a number")
    assert isinstance(record, ToolRecord)
    assert record.tool_type == "code"
    assert "def run_tool" in record.code
    assert is_valid_tool_name(record.name)
    assert isinstance(record.args_schema, dict) and record.args_schema
    compile(record.code, "<tool>", "exec")  # raises if it does not parse


def test_code_builder_rejects_empty_spec():
    """An empty spec fails fast."""
    with pytest.raises(ValueError):
        build_code_tool("")


# --- Validator ------------------------------------------------------------

def test_validator_passes_good_code_tool():
    """A pure-logic code tool that runs cleanly passes validation."""
    tool = ToolRecord(
        name="tf_test_good",
        description="adds one",
        tool_type="code",
        code="def run_tool(user_input):\n    return user_input + 1\n",
    )
    assert validate_tool(tool).passed is True


def test_validator_fails_bad_code_tool():
    """A code tool with a syntax error fails validation."""
    tool = ToolRecord(
        name="tf_test_bad",
        description="broken",
        tool_type="code",
        code="def run_tool(user_input)\n    return user_input\n",  # missing colon
    )
    result = validate_tool(tool)
    assert result.passed is False
    assert result.error or result.stderr


def test_validator_passes_composio_tool_on_connected_toolkit():
    """A composio tool whose toolkit is connected passes validation."""
    tool = ToolRecord(
        name="tf_test_composio_ok",
        description="create a github issue",
        tool_type="composio",
        plan=ToolPlan(
            steps=[
                PlanStep(
                    toolkit="github",
                    action="GITHUB_CREATE_AN_ISSUE",
                    arg_mapping={"title": "request.title"},
                    purpose="Open an issue",
                )
            ]
        ),
    )
    assert validate_tool(tool).passed is True


def test_validator_fails_composio_tool_on_unconnected_toolkit():
    """A composio tool needing an un-connected toolkit fails validation."""
    tool = ToolRecord(
        name="tf_test_composio_unconnected",
        description="post to slack",
        tool_type="composio",
        plan=ToolPlan(
            steps=[
                PlanStep(
                    toolkit="slack",
                    action="SLACK_SEND_MESSAGE",
                    arg_mapping={"text": "request.text"},
                    purpose="Send a message",
                )
            ]
        ),
    )
    result = validate_tool(tool)
    assert result.passed is False
    assert "slack" in result.error.lower()


def test_validator_fails_composio_tool_with_no_plan():
    """A composio tool with no plan steps fails validation."""
    tool = ToolRecord(
        name="tf_test_composio_empty",
        description="empty plan",
        tool_type="composio",
        plan=None,
    )
    assert validate_tool(tool).passed is False


# --- Registry tools (CrewAI wrappers) -------------------------------------

def test_registry_tools_are_named_crewai_tools():
    """The registry wrappers are usable CrewAI tools."""
    for crew_tool in (search_registry, load_registry_tool):
        assert crew_tool.name
        assert crew_tool.description


def test_search_registry_tool_runs():
    """The search_registry tool runs and returns a JSON string."""
    output = search_registry.run(query="weather forecast")
    assert isinstance(output, str)
    assert output.startswith("[")
