"""Tool execution — run a built or reused tool against the user's request.

The Executor: (1) extracts the arguments the tool needs from the request,
(2) invokes the tool, (3) returns the real output.

* code tool     — runs in the Phase 3 sandbox: an appended exercise calls
                  ``run_tool(args)`` with the extracted arguments and prints the
                  return value.
* composio tool — replays the ``ToolPlan`` through ``COMPOSIO_MULTI_EXECUTE_TOOL``.
                  A real Composio action has real side effects, so execution is
                  gated behind ``config.ALLOW_COMPOSIO_EXECUTION`` (default off).
                  With the flag off, the Executor returns the *prepared* plan
                  (slugs + resolved arguments) and fires nothing.

Argument extraction is **schema-driven for both tool types** — a code tool's
``args_schema`` or a Composio action's input schema grounds an LLM step that
resolves runtime values from the request and any upstream context. No tool type
hardcodes prompt-specific values.
"""

import json
from functools import lru_cache
from typing import Any

from crewai import Agent, Crew, Task
from pydantic import BaseModel, Field

from toolforge import config
from toolforge.agents.llm import build_llm
from toolforge.composio_layer import action_params, session_tools
from toolforge.sandbox import validate_code
from toolforge.state import ToolRecord

_MULTI_EXECUTE = "COMPOSIO_MULTI_EXECUTE_TOOL"


# --- typed structured output for argument extraction ----------------------

class _CodeArgs(BaseModel):
    """Resolved arguments for a code tool's ``run_tool(args)`` call."""

    arguments: dict = Field(
        default_factory=dict,
        description="A JSON object of the tool's parameters, keyed by the exact "
        "names from its args_schema, with values from the request or context.",
    )


class _ComposioArgs(BaseModel):
    """Resolved arguments for a composio plan — one dict per plan step, in order."""

    step_arguments: list[dict] = Field(
        default_factory=list,
        description="One arguments object per plan step, in plan order. An empty "
        "object for a step that needs no arguments.",
    )


def _attr(obj: Any, *names: str, default: Any = None) -> Any:
    """Read a field from a dict or an object, trying each name in order."""
    for name in names:
        if isinstance(obj, dict):
            if name in obj:
                return obj[name]
        elif hasattr(obj, name):
            return getattr(obj, name)
    return default


def _context_block(context: str) -> str:
    """Render upstream sub-task outputs as a prompt block, or empty if none."""
    context = (context or "").strip()
    if not context:
        return ""
    return f"\nOutput of earlier steps you may draw on:\n{context}\n"


def _extract(prompt: str, output_model: type[BaseModel]) -> BaseModel | None:
    """Run a one-shot LLM extraction task, returning its typed output."""
    agent = Agent(
        role="Argument Extractor",
        goal="Resolve a tool's input arguments from a user request.",
        backstory=(
            "You read a request and a tool's specification and produce exact, "
            "correctly typed arguments — never guessing values that are absent."
        ),
        llm=build_llm(),
        verbose=False,
    )
    task = Task(
        description=prompt,
        expected_output="The resolved arguments as structured data.",
        agent=agent,
        output_pydantic=output_model,
    )
    return Crew(agents=[agent], tasks=[task], verbose=False).kickoff().pydantic


# --- code-tool execution --------------------------------------------------

def _extract_code_args(tool: ToolRecord, request: str, context: str = "") -> dict:
    """Resolve a code tool's ``run_tool(args)`` arguments from its args_schema."""
    schema = tool.args_schema or {}
    if not schema:
        return {}  # no declared parameters — call run_tool with an empty dict

    schema_lines = "\n".join(
        f"  - {name}: {spec.get('type', '')} — {spec.get('description', '')}"
        for name, spec in schema.items()
        if isinstance(spec, dict)
    )
    prompt = (
        f'User request: "{request}"\n\n'
        f"Tool: {tool.description}\n"
        f"Parameters:\n{schema_lines}\n"
        f"{_context_block(context)}\n"
        "Resolve the arguments to call this tool with. Return 'arguments' as a "
        "JSON object using these EXACT parameter names, with values taken from "
        "the request or an earlier step's output. Omit a parameter only when no "
        "value is available. Never invent values."
    )
    result = _extract(prompt, _CodeArgs)
    if isinstance(result, _CodeArgs) and isinstance(result.arguments, dict):
        return result.arguments
    return {}


def _execute_code(tool: ToolRecord, request: str, context: str = "") -> str:
    """Run a code tool against the request and return its real output."""
    args = _extract_code_args(tool, request, context)
    args_json = json.dumps(args)

    # The exercise binds the resolved arguments and prints run_tool's return value.
    exercise = (
        "import json\n"
        f"print(run_tool(json.loads({args_json!r})))"
    )
    result = validate_code(tool.code or "", exercise=exercise)
    if result.passed:
        return result.stdout.strip() or "(tool ran, no output)"
    return f"Tool '{tool.name}' failed at runtime: {result.error or result.stderr}"


# --- composio-tool execution ----------------------------------------------

# Marker appended to the human-readable result string so flow.py can recover the
# structured per-step outputs for downstream sub-tasks. Kept as a stable token
# rather than a side-channel return to avoid changing execute_tool's signature.
STRUCTURED_OUTPUTS_MARKER = "STRUCTURED_OUTPUTS:"
_MAX_PRIOR_OUTPUTS_CHARS = 6000


def _resolve_one_step(
    step: Any,
    persisted: dict,
    request: str,
    upstream: str,
    prior_outputs: list[dict],
) -> dict:
    """Resolve a single step's arguments using request, upstream context, and the
    outputs of earlier steps in this same plan.

    The LLM sees only one step at a time — so when step N needs an ID produced
    by step N-1, that ID is already in ``prior_outputs`` and can be filled into
    the EXACT parameter name listed in the action's schema.
    """
    params = persisted.get(step.action) or action_params(step.action)
    prior_block = ""
    if prior_outputs:
        payload = json.dumps(prior_outputs, default=str)
        if len(payload) > _MAX_PRIOR_OUTPUTS_CHARS:
            payload = payload[:_MAX_PRIOR_OUTPUTS_CHARS] + " …(truncated)"
        prior_block = (
            "\nPrior steps in this plan already executed. Their structured "
            "outputs (pull required IDs and values from this — never invent):\n"
            f"{payload}\n"
        )
    prompt = (
        f'User request: "{request}"\n\n'
        f"Step: {step.action} (toolkit {step.toolkit}) — {step.purpose}\n"
        f"arg_mapping hint: {step.arg_mapping}\n"
        f"Parameters (use these EXACT names):\n{params}\n"
        f"{_context_block(upstream)}"
        f"{prior_block}\n"
        "Resolve the arguments for THIS step only. Return step_arguments as a "
        "one-element list whose only entry is the arguments object. Fill every "
        "parameter for which the request, the upstream context, or a prior "
        "step's output provides a value — content/body/markdown fields in "
        "particular MUST be populated from that data, never left empty. Never "
        "invent values that are absent."
    )
    result = _extract(prompt, _ComposioArgs)
    if isinstance(result, _ComposioArgs) and result.step_arguments:
        first = result.step_arguments[0]
        return first if isinstance(first, dict) else {}
    return {}


@lru_cache(maxsize=1)
def _multi_execute_tool() -> Any:
    """Return the COMPOSIO_MULTI_EXECUTE_TOOL meta tool from the session."""
    return session_tools(only=(_MULTI_EXECUTE,))[0]


def _fire_one(slug: str, args: dict, tool_name: str) -> tuple[dict, str | None]:
    """Execute a single Composio step.

    Returns ``(structured_response, error_or_None)``. The structured response is
    the action's raw ``response`` dict — fed forward to later steps via
    ``prior_outputs`` so chained calls can pick out IDs and other real values.
    """
    try:
        response = _multi_execute_tool().run(
            tools=[{"tool_slug": slug, "arguments": args}],
            sync_response_to_workbench=False,
            thought=f"Execute step of '{tool_name}'.",
            current_step="EXECUTING_TOOL",
        )
    except Exception as exc:  # noqa: BLE001 - a Composio failure is a failed step
        return {}, f"{exc}"

    data = _attr(response, "data", default={}) or {}
    results = _attr(data, "results", default=[]) or []
    if not results:
        return {}, "no result"
    raw = results[0]
    err = _attr(raw, "error", default=None)
    resp = _attr(raw, "response", default=None)
    if isinstance(resp, dict):
        return resp, (err if err else None)
    return ({"raw": resp} if resp is not None else {}), (err if err else None)


def _format_result(
    tool_name: str,
    summary_lines: list[str],
    errors: int,
    prior_outputs: list[dict],
) -> str:
    """Build the human-readable result, with the structured outputs appended as
    a JSON block under :data:`STRUCTURED_OUTPUTS_MARKER` for the flow to parse.
    """
    header = f"Composio tool '{tool_name}' executed ({errors} error(s)):"
    body = "\n".join(summary_lines) if summary_lines else "  (no results)"
    payload = json.dumps(prior_outputs, default=str)
    return f"{header}\n{body}\n\n{STRUCTURED_OUTPUTS_MARKER}\n{payload}"


def _execute_composio(tool: ToolRecord, request: str, context: str = "") -> str:
    """Run — or, when execution is gated off, prepare — a composio tool.

    Steps are executed one at a time. Each step's structured response is fed
    into the next step's argument resolver, so chained actions (e.g. fetch IDs,
    then read details by ID) carry their real values forward without relying
    on the LLM to remember anything across steps.
    """
    plan = tool.plan
    if plan is None or not plan.steps:
        return f"Composio tool '{tool.name}' has no plan steps to run."

    persisted = tool.args_schema if isinstance(tool.args_schema, dict) else {}

    if not config.ALLOW_COMPOSIO_EXECUTION:
        # Prepare-mode: resolve from request + upstream context only (no live
        # step outputs are available because nothing actually runs).
        prepared_lines: list[str] = []
        empty_prior: list[dict] = []
        for step in plan.steps:
            args = _resolve_one_step(step, persisted, request, context, empty_prior)
            prepared_lines.append(f"  {step.action}  arguments={args}")
        return (
            f"Composio tool '{tool.name}' prepared (NOT executed — "
            f"ALLOW_COMPOSIO_EXECUTION is off):\n" + "\n".join(prepared_lines)
        )

    prior_outputs: list[dict] = []
    summary_lines: list[str] = []
    errors = 0
    for step in plan.steps:
        args = _resolve_one_step(step, persisted, request, context, prior_outputs)
        resp, err = _fire_one(step.action, args, tool.name)
        if err:
            errors += 1
            summary_lines.append(f"  {step.action}: {err}")
            # Stop the chain — later steps almost certainly depend on this one.
            break
        prior_outputs.append(
            {"step": step.action, "arguments": args, "response": resp}
        )
        summary_lines.append(f"  {step.action}: ok")

    return _format_result(tool.name, summary_lines, errors, prior_outputs)


# --- public entry point ---------------------------------------------------

def execute_tool(tool: ToolRecord, request: str, context: str = "") -> str:
    """Run a tool against the user's request and return a human-readable result.

    Args:
        tool: The tool to run.
        request: The (sub-)request the tool should satisfy.
        context: Optional outputs of earlier sub-tasks, available to argument
            extraction so a downstream tool can use upstream results.

    Raises:
        ValueError: if ``request`` is empty.
    """
    if not request or not request.strip():
        raise ValueError("execute_tool: request must be a non-empty string")
    request = request.strip()

    if tool.tool_type == "composio":
        return _execute_composio(tool, request, context)

    if not tool.code or not tool.code.strip():
        return f"Tool '{tool.name}' has no code to execute."
    return _execute_code(tool, request, context)
