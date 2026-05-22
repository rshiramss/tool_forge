"""Phase 8 verification — the ToolForge Flow (interactive reuse & opt-in save).

The deterministic tests inject a stub interaction and monkeypatch the agents,
so reuse, the save prompt, sub-task wiring, and the needs_connection gate are
exercised fast and offline. The end-to-end tests run the real flow.

Registry-writing tests clean up after themselves.

Run with:  pytest -v tests/test_flow.py
"""

import pytest

import toolforge.flow as flow_module
from toolforge import config
from toolforge.flow import run_toolforge
from toolforge.registry import find_match, save_tool
from toolforge.registry.client import cursor
from toolforge.state import (
    RequestPlan,
    RoutingDecision,
    SubTask,
    ToolMatch,
    ToolRecord,
    ValidationResult,
)


def _delete(name: str) -> None:
    with cursor() as cur:
        cur.execute("DELETE FROM tools WHERE name = %s", (name,))


def _clear_registry_match(request: str) -> None:
    """Delete any registry tool that would match ``request`` — cold start."""
    while True:
        match = find_match(request)
        if match is None:
            break
        _delete(match.tool.name)


class _StubInteraction:
    """Test interaction — picks a fixed match index (or None), saves on a flag."""

    def __init__(self, pick_index: int | None = None, save: bool = False):
        self._pick_index = pick_index
        self._save = save
        self.save_calls = 0

    def pick_tool(self, query, matches):
        if self._pick_index is None or not (0 <= self._pick_index < len(matches)):
            return None
        return matches[self._pick_index].tool

    def confirm_save(self, tool, result):
        self.save_calls += 1
        return self._save


def _code_tool(name: str) -> ToolRecord:
    return ToolRecord(
        name=name,
        description="a demo tool",
        tool_type="code",
        code="def run_tool(args):\n    return args\n",
    )


# --- deterministic: reuse ------------------------------------------------

def test_reuse_pick_uses_cached_tool_and_skips_planning(monkeypatch):
    """Picking a surfaced match reuses it — the Planner never runs."""
    cached = _code_tool("cached_tool")
    monkeypatch.setattr(
        flow_module, "decompose_request",
        lambda req: RequestPlan(subtasks=[SubTask(index=0, description="do it")]),
    )
    monkeypatch.setattr(
        flow_module, "search_tool",
        lambda q, k=3: [ToolMatch(tool=cached, score=0.9)],
    )

    planned = {"called": False}

    def _no_plan(req):
        planned["called"] = True
        return RoutingDecision(route="build", tool_spec=req)

    monkeypatch.setattr(flow_module, "plan", _no_plan)
    monkeypatch.setattr(flow_module, "increment_usage", lambda name: None)
    monkeypatch.setattr(flow_module, "execute_tool", lambda t, r, context="": "ran")

    state = run_toolforge("do it", interaction=_StubInteraction(pick_index=0))
    subtask = state.plan.subtasks[0]
    assert subtask.from_cache is True
    assert subtask.tool_record.name == "cached_tool"
    assert planned["called"] is False   # reuse short-circuits the Planner


def test_skip_builds_fresh(monkeypatch):
    """Skipping the reuse prompt routes through the Planner and builds."""
    monkeypatch.setattr(
        flow_module, "decompose_request",
        lambda req: RequestPlan(subtasks=[SubTask(index=0, description="do it")]),
    )
    monkeypatch.setattr(
        flow_module, "search_tool",
        lambda q, k=3: [ToolMatch(tool=_code_tool("some_cached"), score=0.9)],
    )
    monkeypatch.setattr(
        flow_module, "plan",
        lambda req: RoutingDecision(route="build", tool_spec="do it"),
    )
    monkeypatch.setattr(
        flow_module, "build_code_tool",
        lambda spec, name=None: _code_tool("freshly_built"),
    )
    monkeypatch.setattr(
        flow_module, "validate_tool", lambda t: ValidationResult(passed=True)
    )
    monkeypatch.setattr(flow_module, "execute_tool", lambda t, r, context="": "ran")

    # NonInteractive default — never picks.
    state = run_toolforge("do it")
    subtask = state.plan.subtasks[0]
    assert subtask.from_cache is False
    assert subtask.tool_record.name == "freshly_built"


# --- deterministic: opt-in save ------------------------------------------

def _build_flow(monkeypatch, *, validation: ValidationResult, result: str):
    """Wire a single-subtask build flow with controllable validation/result."""
    monkeypatch.setattr(
        flow_module, "decompose_request",
        lambda req: RequestPlan(subtasks=[SubTask(index=0, description="do it")]),
    )
    monkeypatch.setattr(flow_module, "search_tool", lambda q, k=3: [])
    monkeypatch.setattr(
        flow_module, "plan",
        lambda req: RoutingDecision(route="build", tool_spec="do it"),
    )
    monkeypatch.setattr(
        flow_module, "build_code_tool",
        lambda spec, name=None: _code_tool("built_tool"),
    )
    monkeypatch.setattr(flow_module, "validate_tool", lambda t: validation)
    monkeypatch.setattr(flow_module, "execute_tool", lambda t, r, context="": result)
    saved = {"names": []}
    monkeypatch.setattr(flow_module, "save_tool", lambda t: saved["names"].append(t.name))
    return saved


def test_save_on_confirm(monkeypatch):
    """A freshly built tool that runs successfully is saved when confirmed."""
    saved = _build_flow(
        monkeypatch, validation=ValidationResult(passed=True), result="49"
    )
    state = run_toolforge("do it", interaction=_StubInteraction(save=True))
    assert saved["names"] == ["built_tool"]
    assert state.plan.subtasks[0].saved is True


def test_no_save_without_confirm(monkeypatch):
    """A successful build is not saved when the user declines."""
    saved = _build_flow(
        monkeypatch, validation=ValidationResult(passed=True), result="49"
    )
    state = run_toolforge("do it", interaction=_StubInteraction(save=False))
    assert saved["names"] == []
    assert state.plan.subtasks[0].saved is False


def test_no_save_offered_on_failure(monkeypatch):
    """A tool that fails validation is never offered for saving."""
    saved = _build_flow(
        monkeypatch,
        validation=ValidationResult(passed=False, error="broken"),
        result="unused",
    )
    interaction = _StubInteraction(save=True)
    run_toolforge("do it", interaction=interaction)
    assert saved["names"] == []
    assert interaction.save_calls == 0   # never even prompted


def test_no_save_offered_for_cached_tool(monkeypatch):
    """A reused (cache-picked) tool is never offered for saving."""
    monkeypatch.setattr(
        flow_module, "decompose_request",
        lambda req: RequestPlan(subtasks=[SubTask(index=0, description="do it")]),
    )
    monkeypatch.setattr(
        flow_module, "search_tool",
        lambda q, k=3: [ToolMatch(tool=_code_tool("cached"), score=0.9)],
    )
    monkeypatch.setattr(flow_module, "increment_usage", lambda name: None)
    monkeypatch.setattr(flow_module, "execute_tool", lambda t, r, context="": "49")
    saved = {"names": []}
    monkeypatch.setattr(flow_module, "save_tool", lambda t: saved["names"].append(t.name))

    interaction = _StubInteraction(pick_index=0, save=True)
    run_toolforge("do it", interaction=interaction)
    assert saved["names"] == []
    assert interaction.save_calls == 0


# --- deterministic: wiring + gate ----------------------------------------

def test_multi_step_wires_outputs(monkeypatch):
    """A later sub-task receives an earlier sub-task's output as context."""
    monkeypatch.setattr(
        flow_module, "decompose_request",
        lambda req: RequestPlan(subtasks=[
            SubTask(index=0, description="step one"),
            SubTask(index=1, description="step two", depends_on=[0]),
        ]),
    )
    monkeypatch.setattr(flow_module, "search_tool", lambda q, k=3: [])
    monkeypatch.setattr(
        flow_module, "plan",
        lambda req: RoutingDecision(route="build", tool_spec=req),
    )
    monkeypatch.setattr(
        flow_module, "build_code_tool",
        lambda spec, name=None: _code_tool("t"),
    )
    monkeypatch.setattr(flow_module, "validate_tool", lambda t: ValidationResult(passed=True))
    monkeypatch.setattr(flow_module, "save_tool", lambda t: None)

    seen: dict[str, str] = {}

    def fake_execute(tool, request, context=""):
        seen[request] = context
        return f"output of {request}"

    monkeypatch.setattr(flow_module, "execute_tool", fake_execute)

    state = run_toolforge("a compound request")
    assert len(state.plan.subtasks) == 2
    assert "output of step one" in seen["step two"]
    assert "Step 1" in state.result and "Step 2" in state.result


def test_structured_outputs_forwarded_to_next_subtask(monkeypatch):
    """An earlier sub-task's structured outputs (e.g. fetched message IDs) must
    be in the downstream sub-task's context — fix for the Gmail → Docs bug
    where step 2 re-queried with an empty result instead of using step 1's data.
    """
    monkeypatch.setattr(
        flow_module, "decompose_request",
        lambda req: RequestPlan(subtasks=[
            SubTask(index=0, description="fetch emails"),
            SubTask(index=1, description="make doc", depends_on=[0]),
        ]),
    )
    monkeypatch.setattr(flow_module, "search_tool", lambda q, k=3: [])
    monkeypatch.setattr(
        flow_module, "plan",
        lambda req: RoutingDecision(route="build", tool_spec=req),
    )
    monkeypatch.setattr(
        flow_module, "build_code_tool",
        lambda spec, name=None: _code_tool("t"),
    )
    monkeypatch.setattr(flow_module, "validate_tool", lambda t: ValidationResult(passed=True))
    monkeypatch.setattr(flow_module, "save_tool", lambda t: None)

    seen_context: dict[str, str] = {}

    structured_payload = (
        '[{"step": "GMAIL_FETCH_EMAILS", "arguments": {}, '
        '"response": {"messages": [{"messageId": "abc123"}]}}]'
    )

    def fake_execute(tool, request, context=""):
        seen_context[request] = context
        if request == "fetch emails":
            return f"summary of fetch\n\nSTRUCTURED_OUTPUTS:\n{structured_payload}"
        return "doc created"

    monkeypatch.setattr(flow_module, "execute_tool", fake_execute)

    state = run_toolforge("emails then a doc")
    # Step 1's summary is stripped of the marker before being stored.
    assert "STRUCTURED_OUTPUTS:" not in state.plan.subtasks[0].result
    assert state.plan.subtasks[0].structured_result == [
        {
            "step": "GMAIL_FETCH_EMAILS",
            "arguments": {},
            "response": {"messages": [{"messageId": "abc123"}]},
        }
    ]
    # Step 2's context contains the JSON so its arg extractor can pull messageId.
    downstream = seen_context["make doc"]
    assert "Structured data from step 1" in downstream
    assert "abc123" in downstream


def test_needs_connection_blocks_whole_run(monkeypatch):
    """A needs_connection sub-task aborts the run before anything executes."""
    monkeypatch.setattr(
        flow_module, "decompose_request",
        lambda req: RequestPlan(subtasks=[
            SubTask(index=0, description="a buildable step"),
            SubTask(index=1, description="post it to Slack"),
        ]),
    )
    monkeypatch.setattr(flow_module, "search_tool", lambda q, k=3: [])

    def fake_plan(req):
        if "slack" in req.lower():
            return RoutingDecision(route="needs_connection", missing_toolkits=["slack"])
        return RoutingDecision(route="build", tool_spec=req)

    monkeypatch.setattr(flow_module, "plan", fake_plan)

    fired = {"n": 0}

    def fake_execute(tool, request, context=""):
        fired["n"] += 1
        return "ran"

    monkeypatch.setattr(flow_module, "execute_tool", fake_execute)

    state = run_toolforge("build a step and post it to Slack")
    assert "slack" in state.result.lower()
    assert "not connected" in state.result.lower()
    assert fired["n"] == 0   # nothing executed — no half-execution


# --- deterministic: repair loop + retry cap ------------------------------

def test_repair_loop(monkeypatch):
    """Validation fails once; the error reaches the builder; the rebuild passes."""
    monkeypatch.setattr(
        flow_module, "decompose_request",
        lambda req: RequestPlan(subtasks=[SubTask(index=0, description="a demo tool")]),
    )
    monkeypatch.setattr(flow_module, "search_tool", lambda q, k=3: [])
    monkeypatch.setattr(
        flow_module, "plan",
        lambda req: RoutingDecision(route="build", tool_spec="a demo tool"),
    )
    monkeypatch.setattr(
        flow_module, "build_code_tool", lambda spec, name=None: _code_tool("repaired")
    )
    monkeypatch.setattr(flow_module, "save_tool", lambda t: None)
    monkeypatch.setattr(flow_module, "execute_tool", lambda t, r, context="": "ok")

    calls = {"n": 0}

    def fake_validate(tool):
        calls["n"] += 1
        if calls["n"] == 1:
            return ValidationResult(passed=False, error="forced first failure")
        return ValidationResult(passed=True, stdout="ok")

    monkeypatch.setattr(flow_module, "validate_tool", fake_validate)

    state = run_toolforge("anything")
    assert state.plan.subtasks[0].validation.passed is True
    assert calls["n"] == 2
    assert state.result == "ok"


def test_retry_cap_stops_cleanly(monkeypatch):
    """An un-buildable sub-task stops after the cap — clean failure, no loop."""
    monkeypatch.setattr(
        flow_module, "decompose_request",
        lambda req: RequestPlan(subtasks=[SubTask(index=0, description="impossible")]),
    )
    monkeypatch.setattr(flow_module, "search_tool", lambda q, k=3: [])
    monkeypatch.setattr(
        flow_module, "plan",
        lambda req: RoutingDecision(route="build", tool_spec="impossible"),
    )
    monkeypatch.setattr(
        flow_module, "build_code_tool", lambda spec, name=None: _code_tool("cap")
    )
    monkeypatch.setattr(flow_module, "save_tool", lambda t: None)
    monkeypatch.setattr(
        flow_module, "validate_tool",
        lambda t: ValidationResult(passed=False, error="always fails"),
    )

    state = run_toolforge("anything")
    assert "could not be built" in state.result


# --- end-to-end ----------------------------------------------------------

_E2E = pytest.mark.skipif(
    not (
        config.get("OPENAI_API_KEY")
        and config.get("COMPOSIO_API_KEY")
        and config.get("SNOWFLAKE_PASSWORD")
    ),
    reason="OPENAI / COMPOSIO / Snowflake not all configured",
)


@_E2E
def test_build_path_end_to_end():
    """A pure-logic request builds and runs end to end (NonInteractive: no save)."""
    request = "calculate the factorial of a given integer"
    _clear_registry_match(request)
    state = run_toolforge(request)
    assert state.plan.subtasks[0].routing.route == "build"
    assert state.plan.subtasks[0].validation.passed
    assert state.plan.subtasks[0].saved is False   # NonInteractive never saves
    assert state.result


@_E2E
def test_multi_step_pure_logic_end_to_end():
    """A compound pure-logic request decomposes and runs every sub-task."""
    state = run_toolforge(
        "reverse the string 'hello', then count the characters in the result"
    )
    assert len(state.plan.subtasks) >= 2
    assert state.result
    assert "Step 1" in state.result and "Step 2" in state.result
