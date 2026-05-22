"""Phase 7 verification — request decomposition.

Integration tests: the decomposer uses the OpenAI LLM. Skipped when it is not
configured.

Run with:  pytest -v tests/test_decomposer.py
"""

import pytest

from toolforge import config
from toolforge.agents import decompose_request
from toolforge.state import RequestPlan

pytestmark = pytest.mark.skipif(
    not config.get("OPENAI_API_KEY"),
    reason="OPENAI_API_KEY not set — decomposer tests skipped",
)


def test_single_step_request_decomposes_to_one_subtask():
    """A single-tool request returns a one-item plan — no behavior change."""
    plan = decompose_request("calculate the factorial of 6")
    assert isinstance(plan, RequestPlan)
    assert len(plan.subtasks) == 1
    assert plan.subtasks[0].index == 0
    assert plan.subtasks[0].depends_on == []


def test_multi_step_request_decomposes_into_ordered_subtasks():
    """A compound request splits into two or more ordered sub-tasks."""
    plan = decompose_request(
        "get my GitHub repositories and put them into a Google Doc"
    )
    assert len(plan.subtasks) >= 2
    # Indices are 0..n-1, in execution order.
    assert [st.index for st in plan.subtasks] == list(range(len(plan.subtasks)))
    # A sub-task may only depend on earlier ones.
    for st in plan.subtasks:
        assert all(dep < st.index for dep in st.depends_on)


def test_decompose_rejects_empty_request():
    """An empty request fails fast."""
    with pytest.raises(ValueError):
        decompose_request("")
