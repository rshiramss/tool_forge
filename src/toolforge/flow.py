"""ToolForge orchestration — the CrewAI Flow (Phase 8).

Wires the engine together as one ``Flow[ToolForgeState]``:

    request -> decompose into ordered sub-tasks
            -> per sub-task: surface registry matches; the user picks one to
               reuse, or skips and the Planner routes a fresh build
            -> if any planned sub-task needs an un-connected toolkit: report,
               run nothing
            -> execute pass: each sub-task in order, wiring outputs forward;
               after a freshly built tool runs successfully, the user is asked
               whether to save it
            -> join every sub-task's result

Reuse and saving are **opt-in** — driven by an injected interaction layer. The
default ``NonInteractive`` never reuses and never saves, so headless runs and
tests build fresh and deterministically.

Sub-task iteration is the one CrewAI loop — a self-loop on the ``"run"`` label.
The build/validate/retry cycle inside a sub-task is a plain inner loop.
"""

import json

from crewai.flow.flow import Flow, listen, router, start

from toolforge import config
from toolforge.agents import (
    build_code_tool,
    build_composio_tool,
    decompose_request,
    plan,
    validate_tool,
)
from toolforge.executor import STRUCTURED_OUTPUTS_MARKER, execute_tool
from toolforge.interaction import NonInteractive
from toolforge.registry import increment_usage, save_tool, search_tool
from toolforge.state import (
    RequestPlan,
    RoutingDecision,
    SubTask,
    ToolForgeState,
    ToolRecord,
    ValidationResult,
)

# How many registry matches to surface for the reuse prompt.
_REUSE_MATCHES = 3


def _resolve_tool(
    routing: RoutingDecision, description: str
) -> tuple[ToolRecord | None, ValidationResult]:
    """Build and validate a tool for a routed sub-task (composio or build).

    Retries up to ``config.MAX_BUILD_RETRIES`` with the prior error fed back.
    Does **not** save — saving is the user's opt-in choice after a successful run.
    """
    spec = routing.tool_spec or description
    tool: ToolRecord | None = None
    validation = ValidationResult(passed=False, error="not built")
    for attempt in range(config.MAX_BUILD_RETRIES + 1):
        build_spec = spec
        if attempt > 0:
            build_spec = (
                f"{spec}\n\nThe previous attempt failed validation with this "
                f"error — fix it:\n{validation.error}"
            )
        tool = (
            build_composio_tool(build_spec)
            if routing.route == "composio"
            else build_code_tool(build_spec)
        )
        validation = validate_tool(tool)
        if validation.passed:
            break
    return tool, validation


# Cap on JSON dumped into a downstream sub-task's context — prevents one huge
# upstream response from blowing the LLM's input budget.
_MAX_STRUCTURED_CHARS = 6000


def _split_structured_outputs(result: str) -> tuple[str, list[dict]]:
    """Pull the executor's ``STRUCTURED_OUTPUTS:`` JSON block off the result.

    Returns ``(human_readable_summary, structured_outputs)``. Code tools (and
    legacy composio results without the marker) return the original string and
    an empty list — nothing to forward.
    """
    if not result or STRUCTURED_OUTPUTS_MARKER not in result:
        return result, []
    summary, _, payload = result.partition(STRUCTURED_OUTPUTS_MARKER)
    try:
        parsed = json.loads(payload.strip())
    except (ValueError, TypeError):
        return summary.rstrip(), []
    if isinstance(parsed, list):
        # Keep only dict entries; defensive against unexpected shapes.
        return summary.rstrip(), [item for item in parsed if isinstance(item, dict)]
    return summary.rstrip(), []


def _dependency_context(plan_: RequestPlan, subtask: SubTask) -> str:
    """Gather the results of a sub-task's dependencies into one context string.

    Each dependency contributes both its human-readable summary and, when
    available, the structured per-step outputs as JSON. Downstream argument
    extraction can then pull real IDs/values instead of guessing from prose.
    """
    blocks: list[str] = []
    for dep_index in subtask.depends_on:
        if 0 <= dep_index < len(plan_.subtasks):
            dep = plan_.subtasks[dep_index]
            block = f"Step {dep.index + 1} ({dep.description}):\n{dep.result}"
            if dep.structured_result:
                payload = json.dumps(dep.structured_result, default=str)
                if len(payload) > _MAX_STRUCTURED_CHARS:
                    payload = payload[:_MAX_STRUCTURED_CHARS] + " …(truncated)"
                block += (
                    f"\n\nStructured data from step {dep.index + 1} "
                    f"(use these exact values — do not invent or re-query):\n"
                    f"{payload}"
                )
            blocks.append(block)
    return "\n\n".join(blocks)


def _executed_ok(result: str) -> bool:
    """True if the executor's result is a genuine, successful run.

    Gates the save prompt — a failed, un-executed, or prepared-but-not-fired
    result must never be offered for saving.
    """
    if not result:
        return False
    lowered = result.lower()
    markers = ("fail", "not executed", "could not be built", "no code to execute")
    return not any(marker in lowered for marker in markers)


class ToolForgeFlow(Flow[ToolForgeState]):
    """Decomposes a request, reuses or builds each sub-task, wires outputs forward."""

    def _interaction_or_default(self):
        """The injected interaction, or the headless-safe default."""
        return getattr(self, "_interaction", None) or NonInteractive()

    # --- decomposition + reuse/plan --------------------------------------

    @start()
    def decompose(self):
        """Split the request into an ordered RequestPlan of sub-tasks."""
        self.state.plan = decompose_request(self.state.user_request)

    @listen(decompose)
    def reuse_or_plan(self):
        """Per sub-task: surface registry matches to reuse, else plan a build."""
        interaction = self._interaction_or_default()
        for subtask in self.state.plan.subtasks:
            subtask.matches = search_tool(subtask.description, k=_REUSE_MATCHES)
            picked = interaction.pick_tool(subtask.description, subtask.matches)
            if picked is not None:
                subtask.tool_record = picked
                subtask.from_cache = True
            else:
                subtask.routing = plan(subtask.description)

    @router(reuse_or_plan)
    def gate(self):
        """Block the whole run if any planned sub-task needs an un-connected toolkit."""
        for subtask in self.state.plan.subtasks:
            routing = subtask.routing
            if routing is not None and routing.route == "needs_connection":
                return "blocked"
        return "run"

    @listen("blocked")
    def report_blocked(self):
        missing: set[str] = set()
        for subtask in self.state.plan.subtasks:
            routing = subtask.routing
            if routing is not None and routing.route == "needs_connection":
                missing.update(routing.missing_toolkits)
        toolkits = ", ".join(sorted(missing)) or "(unknown)"
        self.state.result = (
            "This request needs Composio integrations that are not connected: "
            f"{toolkits}. Connect them in the Composio dashboard, then retry. "
            "Nothing was executed."
        )
        return self.state.result

    # --- per-sub-task execution loop -------------------------------------

    @listen("run")
    def run_subtask(self):
        """Resolve, run, and (on opt-in) save the current sub-task."""
        subtask = self.state.plan.subtasks[self.state.current_index]
        context = _dependency_context(self.state.plan, subtask)

        if subtask.from_cache:
            increment_usage(subtask.tool_record.name)
            subtask.validation = ValidationResult(
                passed=True, stdout="reused from registry"
            )
        else:
            subtask.tool_record, subtask.validation = _resolve_tool(
                subtask.routing, subtask.description
            )

        tool = subtask.tool_record
        if tool is None or not subtask.validation.passed:
            error = subtask.validation.error if subtask.validation else "unknown error"
            subtask.result = (
                f"[sub-task {subtask.index + 1} could not be built: {error}]"
            )
            return

        raw_result = execute_tool(tool, subtask.description, context=context)
        summary, structured = _split_structured_outputs(raw_result)
        subtask.result = summary
        subtask.structured_result = structured

        # Opt-in save: only a freshly built tool that ran successfully.
        if not subtask.from_cache and _executed_ok(subtask.result):
            if self._interaction_or_default().confirm_save(tool, subtask.result):
                save_tool(tool)
                subtask.saved = True

    @router(run_subtask)
    def advance(self):
        if self.state.current_index + 1 < len(self.state.plan.subtasks):
            self.state.current_index += 1
            return "run"  # loop back into run_subtask for the next sub-task
        return "done"

    @listen("done")
    def finish(self):
        """Join every sub-task's result into the final result."""
        subtasks = self.state.plan.subtasks
        if len(subtasks) == 1:
            self.state.result = subtasks[0].result
        else:
            self.state.result = "\n\n".join(
                f"Step {st.index + 1} — {st.description}\n{st.result}"
                for st in subtasks
            )
        return self.state.result


def run_toolforge(user_request: str, interaction=None) -> ToolForgeState:
    """Run the full ToolForge flow for a request and return the final state.

    Args:
        user_request: The request to satisfy.
        interaction: How to prompt the user for tool reuse and saving. Defaults
            to ``NonInteractive`` — never reuse, never save (headless-safe).

    Raises:
        ValueError: if ``user_request`` is empty.
    """
    if not user_request or not user_request.strip():
        raise ValueError("run_toolforge: user_request must be a non-empty string")
    flow = ToolForgeFlow()
    flow._interaction = interaction if interaction is not None else NonInteractive()
    flow.kickoff(inputs={"user_request": user_request.strip()})
    return flow.state
