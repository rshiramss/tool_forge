"""Decomposer — splits a request into ordered atomic sub-tasks.

A compound request ("get my GitHub repos and put them in a document") needs more
than one tool. Run once, before any routing, the decomposer produces a typed
``RequestPlan``: an ordered list of atomic sub-tasks, each resolvable by a single
tool, with declared dependencies between them.

A single-tool request decomposes to a one-item plan — no behavior change. The
LLM sees only a slim output shape (description + dependencies); the runtime
fields of ``SubTask`` are filled in later by the Flow.
"""

import re

from crewai import Agent, Crew, Task
from pydantic import BaseModel, Field

from toolforge.agents.llm import build_llm
from toolforge.state import RequestPlan, SubTask

# Phrases in a sub-task description that imply it consumes an earlier result.
# When one of these appears and the LLM declared no dependency, the sub-task is
# inferred to depend on the immediately-preceding one.
_BACKREF = re.compile(
    r"\b(each one|each of (?:them|these|those)|them|those|these|the result|"
    r"the results|the output|the previous|the above|the list|the data|it)\b",
    re.IGNORECASE,
)


class _SubTaskSpec(BaseModel):
    """The slice of a sub-task the decomposer LLM produces."""

    description: str = Field(
        description="The sub-task as a standalone, self-contained request."
    )
    depends_on: list[int] = Field(
        default_factory=list,
        description="Indices of earlier sub-tasks whose output this one needs.",
    )


class _Decomposition(BaseModel):
    """The decomposer LLM's structured output."""

    subtasks: list[_SubTaskSpec] = Field(default_factory=list)


def _decomposer_agent() -> Agent:
    return Agent(
        role="Request Decomposer",
        goal="Split a user request into the smallest ordered list of atomic sub-tasks.",
        backstory=(
            "You break a request into the smallest steps that each map to a "
            "single tool or integration action. You keep a simple request as one "
            "step, and split only when it genuinely needs more than one tool."
        ),
        llm=build_llm(),
        verbose=False,
    )


def decompose_request(request: str) -> RequestPlan:
    """Decompose a request into an ordered ``RequestPlan`` of atomic sub-tasks.

    A single-tool request returns a one-item plan. Sub-tasks come back in
    execution order; ``depends_on`` lists the indices of earlier sub-tasks whose
    output a sub-task needs.

    Raises:
        ValueError: if ``request`` is empty.
    """
    if not request or not request.strip():
        raise ValueError("decompose_request: request must be a non-empty string")
    request = request.strip()

    agent = _decomposer_agent()
    task = Task(
        description=(
            f'User request: "{request}"\n\n'
            "Split this into the smallest ordered list of atomic sub-tasks, where "
            "each sub-task can be satisfied by exactly one tool or integration "
            "action. If the request already needs only one tool, return a single "
            "sub-task.\n\n"
            "For each sub-task provide:\n"
            "- description: the sub-task as a standalone, self-contained request.\n"
            "- depends_on: the 0-based indices of earlier sub-tasks whose output "
            "this one needs (empty if none).\n\n"
            "If a sub-task refers to an earlier sub-task's output — words like "
            "'each one', 'them', 'the result' — you MUST list that earlier "
            "sub-task's index in depends_on.\n"
            "List the sub-tasks in execution order — a sub-task may only depend on "
            "sub-tasks before it."
        ),
        expected_output="An ordered list of atomic sub-tasks as structured data.",
        agent=agent,
        output_pydantic=_Decomposition,
    )
    result = Crew(agents=[agent], tasks=[task], verbose=False).kickoff()

    decomposition = result.pydantic
    if not isinstance(decomposition, _Decomposition) or not decomposition.subtasks:
        # Decomposition failed — treat the whole request as a single sub-task.
        return RequestPlan(subtasks=[SubTask(index=0, description=request)])

    subtasks: list[SubTask] = []
    for index, spec in enumerate(decomposition.subtasks):
        # Keep only dependencies on earlier sub-tasks — guard against a bad index.
        depends_on = sorted({d for d in spec.depends_on if 0 <= d < index})
        description = spec.description.strip() or request

        # Infer a missing dependency: a back-reference ("each one", "the result")
        # with no declared dependency almost always means this sub-task consumes
        # the immediately-preceding one's output.
        if index > 0 and not depends_on and _BACKREF.search(description):
            depends_on = [index - 1]

        subtasks.append(
            SubTask(index=index, description=description, depends_on=depends_on)
        )
    return RequestPlan(subtasks=subtasks)
