"""Composio Agent — builds a Composio execution plan for a request.

Given a request the Planner routed to ``composio``, this agent uses the
Composio discovery meta tools (``COMPOSIO_SEARCH_TOOLS`` and
``COMPOSIO_GET_TOOL_SCHEMAS``) to converge on the exact Composio tool(s) that
satisfy it, and returns a typed :class:`ToolPlan` — the ordered steps.

Discovery is **read-only**: the agent is given only the search and schema meta
tools, never an execution tool, so building a plan never fires a real action.
The plan is executed later (Phase 6), gated behind ``ALLOW_COMPOSIO_EXECUTION``.
"""

from crewai import Agent, Crew, Task
from pydantic import BaseModel, Field

from toolforge.agents.llm import build_llm
from toolforge.composio_layer import action_params, session_tools
from toolforge.naming import normalize_tool_name
from toolforge.state import PlanStep, ToolPlan, ToolRecord

# Read-only discovery tools — no execution tool is handed to this agent.
_COMPOSIO_META_TOOLS = ("COMPOSIO_SEARCH_TOOLS", "COMPOSIO_GET_TOOL_SCHEMAS")


class _ComposioBuild(BaseModel):
    """The Composio Agent's structured output — the plan plus a reusable description."""

    plan: ToolPlan = Field(description="The ordered Composio action steps.")
    description: str = Field(
        default="",
        description="A generalized, capability-level description of the tool — "
        "what it does for ANY inputs, with no values from the original request.",
    )


def _plan_name(plan: ToolPlan) -> str:
    """Derive a registry name from a plan.

    A single-step plan is named after its action slug, in full — an exact,
    unambiguous handle on the underlying Composio action. A multi-step plan is
    named after the toolkits it spans (the actions themselves live in the
    saved ``plan``). The name is never truncated mid-word.
    """
    steps = plan.steps
    if len(steps) == 1:
        return normalize_tool_name(steps[0].action, fallback="composio_tool")

    toolkits: list[str] = []
    for step in steps:
        slug = step.toolkit.lower()
        if slug and slug not in toolkits:
            toolkits.append(slug)
    return normalize_tool_name("_".join(toolkits) + "_workflow", fallback="composio_tool")


def _dedup_steps(plan: ToolPlan) -> ToolPlan:
    """Collapse consecutive steps that repeat the same toolkit + action.

    The agent sometimes paginates one action into several identical steps; a
    single call with a paging argument is correct, so the duplicates are
    dropped. (Catches "list ran 4 times" — pages past the end return nothing.)
    """
    deduped: list[PlanStep] = []
    for step in plan.steps:
        if deduped:
            last = deduped[-1]
            if (last.toolkit.lower(), last.action.upper()) == (
                step.toolkit.lower(),
                step.action.upper(),
            ):
                continue
        deduped.append(step)
    return ToolPlan(steps=deduped)


def _composio_agent() -> Agent:
    return Agent(
        role="Composio Tool Builder",
        goal="Assemble a correct Composio execution plan for a request.",
        backstory=(
            "You build tools by composing Composio actions. You never write raw "
            "API or network code and never handle credentials — Composio does "
            "that. You discover the right actions and describe how to run them."
        ),
        tools=session_tools(only=_COMPOSIO_META_TOOLS),
        llm=build_llm(),
        verbose=False,
    )


def build_composio_tool(request: str, name: str | None = None) -> ToolRecord:
    """Build a ``composio``-type ToolRecord — an ordered Composio plan — for a request.

    Args:
        request: What the user wants done, in plain English.
        name: Optional explicit tool name; derived from the plan if omitted.

    Returns:
        A ToolRecord of ``tool_type="composio"`` whose ``plan`` holds the steps,
        ``args_schema`` holds each action's input parameters, and ``description``
        is generalized for reuse.

    Raises:
        ValueError: if ``request`` is empty, or the agent produced no usable plan.
    """
    if not request or not request.strip():
        raise ValueError("build_composio_tool: request must be a non-empty string")
    request = request.strip()

    agent = _composio_agent()
    task = Task(
        description=(
            f'Build a Composio execution plan for this request:\n"{request}"\n\n'
            "Use COMPOSIO_SEARCH_TOOLS to find the Composio tool(s) that perform "
            "this, and COMPOSIO_GET_TOOL_SCHEMAS to read each tool's exact input "
            "parameters. Do NOT execute any tool — only search and inspect.\n\n"
            "Return an ordered plan. Each step has:\n"
            "  toolkit     — the toolkit slug, e.g. 'gmail'\n"
            "  action      — the Composio tool slug, e.g. 'GMAIL_FETCH_EMAILS'\n"
            "  arg_mapping — for each input parameter the action needs, a short "
            "note on where its value comes from (the user request, or an earlier "
            "step's output)\n"
            "  purpose     — one line on what the step accomplishes\n\n"
            "Split genuinely independent actions into separate steps, in "
            "execution order. NEVER split one action into multiple paginated "
            "calls — use the action's own paging or limit parameter (e.g. "
            "per_page, max_results) in a SINGLE step.\n\n"
            "Also return a generalized description: what this tool does for ANY "
            "inputs (e.g. 'List a GitHub user's repositories'), with NO specific "
            "values from this request."
        ),
        expected_output="A Composio execution plan and a generalized description.",
        agent=agent,
        output_pydantic=_ComposioBuild,
    )
    result = Crew(agents=[agent], tasks=[task], verbose=False).kickoff()

    built = result.pydantic
    if not isinstance(built, _ComposioBuild) or not built.plan.steps:
        raise ValueError(
            "build_composio_tool: the agent produced no usable Composio plan"
        )
    plan = _dedup_steps(built.plan)

    # Persist each action's input schema, so the executor resolves arguments
    # from the real parameter names rather than re-fetching every run.
    args_schema = {
        step.action: action_params(step.action) for step in plan.steps
    }

    return ToolRecord(
        name=name or _plan_name(plan),
        description=built.description.strip() or request,
        tool_type="composio",
        plan=plan,
        args_schema=args_schema,
    )
