"""Phase 1 verification — Snowflake tool registry.

Integration tests: they hit the real Snowflake registry and the OpenAI
embedding API. Skipped automatically when those are not configured.

Each test seeds its own rows and deletes them afterward, so the live registry
is left exactly as found.

Run with:  pytest -v tests/test_registry.py
"""

import pytest

from toolforge import config
from toolforge.registry import (
    find_match,
    increment_usage,
    load_tool,
    save_tool,
    search_tool,
)
from toolforge.registry.client import cursor
from toolforge.state import PlanStep, ToolPlan, ToolRecord

pytestmark = pytest.mark.skipif(
    not (config.get("OPENAI_API_KEY") and config.get("SNOWFLAKE_PASSWORD")),
    reason="OPENAI_API_KEY / Snowflake credentials not set — registry tests skipped",
)

# Distinctive names so cleanup never touches a real tool.
WEATHER = "tf_test_weather_lookup"
GITHUB = "tf_test_github_issue"
STOCK = "tf_test_stock_price"
ALL_TEST_NAMES = [WEATHER, GITHUB, STOCK]

# A composio tool exercises the VARIANT `plan` column and `args_schema`.
GITHUB_PLAN = ToolPlan(
    steps=[
        PlanStep(
            toolkit="github",
            action="GITHUB_CREATE_AN_ISSUE",
            arg_mapping={"owner": "request.owner", "repo": "request.repo", "title": "request.title"},
            purpose="Open a new issue in the target repository",
        )
    ]
)
GITHUB_ARGS_SCHEMA = {
    "type": "object",
    "properties": {
        "owner": {"type": "string"},
        "repo": {"type": "string"},
        "title": {"type": "string"},
    },
    "required": ["owner", "repo", "title"],
}


def _code_tool(name: str, description: str) -> ToolRecord:
    return ToolRecord(
        name=name,
        description=description,
        tool_type="code",
        code="def run_tool(user_input):\n    return {}\n",
        args_schema={},
    )


def _composio_tool(name: str, description: str) -> ToolRecord:
    return ToolRecord(
        name=name,
        description=description,
        tool_type="composio",
        plan=GITHUB_PLAN,
        args_schema=GITHUB_ARGS_SCHEMA,
    )


@pytest.fixture
def seeded_registry():
    """Save three distinct tools — two code, one composio — then delete them."""
    save_tool(_code_tool(WEATHER, "Get the current weather and temperature forecast for a city"))
    save_tool(_composio_tool(GITHUB, "Create a new issue in a GitHub repository"))
    save_tool(_code_tool(STOCK, "Look up the current stock market price of a ticker symbol"))
    yield
    with cursor() as cur:
        for name in ALL_TEST_NAMES:
            cur.execute("DELETE FROM tools WHERE name = %s", (name,))


def test_save_and_load_roundtrip(seeded_registry):
    """A saved code tool loads back with its fields intact."""
    loaded = load_tool(WEATHER)
    assert loaded is not None
    assert loaded.name == WEATHER
    assert "weather" in loaded.description.lower()
    assert loaded.tool_type == "code"
    assert loaded.code is not None
    assert loaded.plan is None


def test_composio_tool_plan_roundtrips(seeded_registry):
    """A composio tool's `plan` and `args_schema` VARIANT columns round-trip."""
    loaded = load_tool(GITHUB)
    assert loaded is not None
    assert loaded.tool_type == "composio"

    assert loaded.plan is not None
    assert len(loaded.plan.steps) == 1
    step = loaded.plan.steps[0]
    assert step.toolkit == "github"
    assert step.action == "GITHUB_CREATE_AN_ISSUE"
    assert step.arg_mapping == GITHUB_PLAN.steps[0].arg_mapping
    assert step.purpose == "Open a new issue in the target repository"

    assert loaded.args_schema == GITHUB_ARGS_SCHEMA


def test_load_missing_returns_none(seeded_registry):
    """Loading an unknown name returns None, not an error."""
    assert load_tool("tf_test_does_not_exist") is None


def test_search_ranks_relevant_tool_first(seeded_registry):
    """A weather query ranks the weather tool above the others."""
    results = search_tool("what is the weather forecast for tomorrow", k=3)
    assert results
    assert results[0].tool.name == WEATHER
    scores = [m.score for m in results]
    assert scores == sorted(scores, reverse=True)


def test_find_match_returns_cache_hit_for_relevant_query(seeded_registry):
    """A clearly matching query clears the similarity threshold."""
    match = find_match("get the weather forecast for a city")
    assert match is not None
    assert match.tool.name == WEATHER
    assert match.score >= config.SIMILARITY_THRESHOLD


def test_unrelated_query_is_not_a_cache_hit(seeded_registry):
    """An unrelated query stays below the threshold — correctly 'no match'."""
    match = find_match("translate a poem into French and set it to music")
    assert match is None


def test_resaving_a_tool_does_not_inflate_usage_count(seeded_registry):
    """Re-saving an existing tool is not a reuse — usage_count stays put."""
    assert load_tool(WEATHER).usage_count == 0
    save_tool(_code_tool(WEATHER, "Get the current weather and temperature forecast for a city"))
    assert load_tool(WEATHER).usage_count == 0


def test_increment_usage_records_a_reuse(seeded_registry):
    """increment_usage bumps usage_count by exactly one per call."""
    assert load_tool(STOCK).usage_count == 0
    increment_usage(STOCK)
    increment_usage(STOCK)
    assert load_tool(STOCK).usage_count == 2


def test_increment_usage_on_missing_tool_is_a_no_op(seeded_registry):
    """Recording a reuse for an unknown tool raises nothing."""
    increment_usage("tf_test_does_not_exist")


def test_search_rejects_empty_query():
    """An empty query fails fast without calling the API."""
    with pytest.raises(ValueError):
        search_tool("")


def test_increment_usage_rejects_empty_name():
    """An empty name fails fast."""
    with pytest.raises(ValueError):
        increment_usage("")
