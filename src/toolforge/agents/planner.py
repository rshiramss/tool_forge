"""Planner agent — routes a request to composio / build / needs_connection.

The Planner runs only when the user did **not** pick a cached tool for reuse
(reuse is user-driven, surfaced before the Planner — see the interaction layer).
So the Planner never decides to reuse the registry; it only decides how to build.

The route is decided in two stages, deliberately:

* The **LLM agent** (armed with the read-only ``COMPOSIO_SEARCH_TOOLS`` meta
  tool) does only what an LLM is good at — judge whether the request is pure
  logic, and if not, name the Composio toolkit slugs it needs.
* The **route itself is computed in code** from that judgment and the verified
  list of connected toolkits. The LLM never decides "connected vs not": the
  Composio meta tools report connection status unreliably, and a small model
  trusts that bad signal over any instruction. Keeping the arithmetic in code
  makes routing deterministic.
"""

from crewai import Agent, Crew, Task
from pydantic import BaseModel, Field

from toolforge.agents.llm import build_llm
from toolforge.composio_layer import connected_toolkits, session_tools
from toolforge.state import RoutingDecision

# The Planner only needs to discover — never to execute. Hand it the read-only
# search meta tool, nothing that can fire a real action.
_PLANNER_META_TOOLS = ("COMPOSIO_SEARCH_TOOLS",)


class _PlannerJudgment(BaseModel):
    """What the Planner LLM is asked to decide — no route, no connection call."""

    needs_external_service: bool = Field(
        description="True if the request touches an outside service (email, "
        "GitHub, calendars, etc.); False if it is pure logic (maths, parsing, "
        "text/format transforms) needing nothing external."
    )
    toolkits: list[str] = Field(
        default_factory=list,
        description="Lowercase Composio toolkit slugs the request needs, e.g. "
        "['github'] or ['gmail', 'googledocs']. Empty for a pure-logic request.",
    )
    tool_spec: str = Field(
        default="",
        description="A clear one-paragraph description of the tool to build.",
    )


def _planner_agent() -> Agent:
    return Agent(
        role="Routing Planner",
        goal="Judge what a user request needs to be satisfied.",
        backstory=(
            "You analyse requests for a self-extending agent system. You reach "
            "external services only through Composio, and you never hand-build "
            "what a Composio integration already does."
        ),
        tools=session_tools(only=_PLANNER_META_TOOLS),
        llm=build_llm(),
        verbose=False,
    )


def _judge(request: str, connected_line: str) -> _PlannerJudgment | None:
    """Run the LLM agent to judge a request. Returns None if it produced nothing."""
    agent = _planner_agent()
    task = Task(
        description=(
            f'User request: "{request}"\n\n'
            f"Toolkits the user has connected: {connected_line}\n\n"
            "Use COMPOSIO_SEARCH_TOOLS to discover whether Composio tools can "
            "perform this request. Do not execute anything — only search.\n\n"
            "Then report a judgment:\n"
            "- needs_external_service: true if the request touches an outside "
            "service (email, GitHub, calendars, docs, messaging, etc.); false "
            "if it is pure logic (maths, parsing, formatting, text transforms) "
            "needing nothing external.\n"
            "- toolkits: if it needs external services, the lowercase Composio "
            "toolkit slugs it needs (e.g. ['github']). Empty for pure logic.\n"
            "- tool_spec: a clear one-paragraph description of the tool to build.\n"
            "Do NOT decide whether toolkits are connected — only name them."
        ),
        expected_output="A judgment as structured data.",
        agent=agent,
        output_pydantic=_PlannerJudgment,
    )
    result = Crew(agents=[agent], tasks=[task], verbose=False).kickoff()
    return result.pydantic


def plan(request: str) -> RoutingDecision:
    """Decide how to build for a request: a Composio plan, code, or connect.

    Raises:
        ValueError: if ``request`` is empty.
    """
    if not request or not request.strip():
        raise ValueError("plan: request must be a non-empty string")
    request = request.strip()

    # 1. Which integrations has the user actually connected? (Verified source.)
    connected = {t.slug for t in connected_toolkits() if t.is_connected}
    connected_line = ", ".join(sorted(connected)) if connected else "(none)"

    # 2. LLM judges what the request needs — but not the route.
    judgment = _judge(request, connected_line)
    if judgment is None:
        # The LLM produced nothing usable — safest fallback is build.
        return RoutingDecision(route="build", tool_spec=request, confidence=0.0)

    spec = judgment.tool_spec.strip() or request

    # 3. The route is computed here, deterministically.
    if not judgment.needs_external_service:
        return RoutingDecision(route="build", tool_spec=spec)

    needed = {t.strip().lower() for t in judgment.toolkits if t and t.strip()}
    missing = sorted(t for t in needed if t not in connected)
    if missing:
        return RoutingDecision(
            route="needs_connection", missing_toolkits=missing, tool_spec=spec
        )
    # External services, and every toolkit it needs is connected (or the LLM
    # named none — the Composio Agent will discover the exact tools itself).
    return RoutingDecision(route="composio", tool_spec=spec)
