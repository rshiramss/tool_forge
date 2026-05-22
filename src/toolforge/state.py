"""Shared typed data contracts passed between ToolForge components.

Later phases add more models here (routing decisions, validation results, the
flow state). Phase 1 needs only the two registry models.
"""

from typing import Literal

from pydantic import BaseModel, Field


class PlanStep(BaseModel):
    """One Composio action in a tool's execution plan."""

    toolkit: str                                      # e.g. "gmail"
    action: str                                       # action slug, e.g. "GMAIL_FETCH_EMAILS"
    arg_mapping: dict = Field(default_factory=dict)    # how request data fills the action's args
    purpose: str = ""                                 # why this step exists, in plain English


class ToolPlan(BaseModel):
    """An ordered sequence of Composio actions that together satisfy a request."""

    steps: list[PlanStep] = Field(default_factory=list)


class ToolRecord(BaseModel):
    """A tool stored in (or destined for) the registry.

    A tool is one of two kinds:
      * ``composio`` — an ordered plan of Composio actions; ``plan`` holds the steps.
      * ``code``     — pure-logic Python; ``code`` holds the source.
    """

    name: str
    description: str
    tool_type: Literal["composio", "code"]
    plan: ToolPlan | None = None      # composio tools: the ordered Composio action steps
    code: str | None = None           # code tools: the Python source
    args_schema: dict = Field(default_factory=dict)
    usage_count: int = 0


class ToolMatch(BaseModel):
    """A registry tool returned by semantic search, with its similarity score."""

    tool: ToolRecord
    score: float


class ValidationResult(BaseModel):
    """The outcome of running a piece of tool code in the validation sandbox."""

    passed: bool
    stdout: str = ""
    stderr: str = ""
    error: str = ""


class RoutingDecision(BaseModel):
    """The Planner's decision on how to handle a (sub-)request.

    * ``composio``         — connected Composio tools cover it; build a plan.
    * ``build``            — pure logic, no external service; build a code tool.
    * ``needs_connection`` — a Composio tool covers it, but the toolkit it needs
                             is not connected; the user must connect it first.

    Registry reuse is no longer a route — it is user-driven (see ``SubTask`` and
    the interaction layer), so the Planner never decides to reuse a cached tool.
    """

    route: Literal["composio", "build", "needs_connection"]
    tool_spec: str | None = None        # composio / build route: what to build
    missing_toolkits: list[str] = Field(default_factory=list)  # needs_connection route
    confidence: float = 0.0


class SubTask(BaseModel):
    """One atomic step of a decomposed request — resolvable by a single tool.

    ``description`` is a standalone request; ``depends_on`` lists the indices of
    earlier sub-tasks whose output this one needs. The remaining fields are
    filled in as the sub-task runs.
    """

    index: int
    description: str
    depends_on: list[int] = Field(default_factory=list)
    matches: list[ToolMatch] = Field(default_factory=list)  # registry top-3 surfaced
    from_cache: bool = False            # True if a surfaced tool was picked for reuse
    routing: RoutingDecision | None = None
    tool_record: ToolRecord | None = None
    validation: ValidationResult | None = None
    result: str = ""
    # Structured outputs of each composio plan step (one dict per step, in order),
    # parsed from the executor's STRUCTURED_OUTPUTS payload. Empty for code tools
    # or for runs that produced no structured data. Downstream sub-tasks read this
    # so they can pull real IDs/values instead of re-fetching or guessing.
    structured_result: list[dict] = Field(default_factory=list)
    saved: bool = False                 # True if the built tool was saved on confirm


class RequestPlan(BaseModel):
    """A request decomposed into ordered atomic sub-tasks.

    A single-tool request is a one-item plan. Sub-tasks are in execution order;
    a sub-task may only depend on earlier ones.
    """

    subtasks: list[SubTask] = Field(default_factory=list)


class ToolForgeState(BaseModel):
    """The shared state carried through the ToolForge Flow.

    Each Flow step reads and writes fields here; nothing is passed positionally
    between steps. Per-sub-task working data (routing, tool, validation, result)
    lives on each :class:`SubTask` in ``plan``.
    """

    user_request: str = ""
    plan: RequestPlan | None = None     # the decomposed sub-tasks
    current_index: int = 0              # which sub-task is running
    result: str = ""                   # the final, joined result
