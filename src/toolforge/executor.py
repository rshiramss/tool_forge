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

def _resolve_composio_args(
    tool: ToolRecord, request: str, context: str = ""
) -> list[tuple[str, dict]]:
    """Resolve each plan step into an ``(action_slug, arguments)`` pair.

    The slug always comes from the saved plan — never the LLM. The LLM fills the
    per-step argument values from the request, the upstream context, and each
    action's input schema (the tool's persisted ``args_schema``, with a live
    lookup as fallback).
    """
    plan = tool.plan
    if plan is None or not plan.steps:
        return []

    persisted = tool.args_schema if isinstance(tool.args_schema, dict) else {}

    step_blocks: list[str] = []
    for index, step in enumerate(plan.steps):
        block = (
            f"{index + 1}. {step.action} (toolkit {step.toolkit}) — {step.purpose}\n"
            f"   arg_mapping hint: {step.arg_mapping}"
        )
        params = persisted.get(step.action) or action_params(step.action)
        if params:
            block += f"\n   Parameters (use these EXACT names):\n{params}"
        step_blocks.append(block)
    steps_desc = "\n".join(step_blocks)

    prompt = (
        f'User request: "{request}"\n\n'
        f"Composio plan steps:\n{steps_desc}\n"
        f"{_context_block(context)}\n"
        "For each step, resolve the concrete arguments to pass to the action. "
        "Use the EXACT parameter names listed for that step. Fill every "
        "parameter for which the request or an earlier step's output provides a "
        "value — content, body, and markdown fields in particular MUST be "
        "populated from that data, never left empty. Return step_arguments: one "
        "JSON object per step, in order. Never invent values that are absent."
    )
    result = _extract(prompt, _ComposioArgs)
    extracted = result.step_arguments if isinstance(result, _ComposioArgs) else []

    pairs: list[tuple[str, dict]] = []
    for index, step in enumerate(plan.steps):
        args = extracted[index] if index < len(extracted) else {}
        pairs.append((step.action, args if isinstance(args, dict) else {}))
    return pairs


@lru_cache(maxsize=1)
def _multi_execute_tool() -> Any:
    """Return the COMPOSIO_MULTI_EXECUTE_TOOL meta tool from the session."""
    return session_tools(only=(_MULTI_EXECUTE,))[0]


def _fire_composio(tool: ToolRecord, steps: list[tuple[str, dict]]) -> str:
    """Execute a composio plan for real through COMPOSIO_MULTI_EXECUTE_TOOL.

    Composio injects authentication — ToolForge passes only resolved arguments,
    never a credential.
    """
    try:
        response = _multi_execute_tool().run(
            tools=[{"tool_slug": slug, "arguments": args} for slug, args in steps],
            sync_response_to_workbench=False,
            thought=f"Execute the saved ToolForge plan '{tool.name}'.",
            current_step="EXECUTING_TOOL",
        )
    except Exception as exc:  # noqa: BLE001 - a Composio failure is a failed run
        return f"Composio tool '{tool.name}' failed to execute: {exc}"

    data = _attr(response, "data", default={}) or {}
    results = _attr(data, "results", default=[]) or []
    errors = _attr(data, "error_count", default=0)
    lines = [
        f"  {_attr(r, 'tool_slug', default='?')}: "
        f"{_attr(r, 'error', default=None) or _attr(r, 'response', default='ok')}"
        for r in results
    ]
    header = f"Composio tool '{tool.name}' executed ({errors} error(s)):"
    return header + "\n" + "\n".join(lines) if lines else header + " (no results)"


def _execute_composio(tool: ToolRecord, request: str, context: str = "") -> str:
    """Run — or, when execution is gated off, prepare — a composio tool."""
    steps = _resolve_composio_args(tool, request, context)
    if not steps:
        return f"Composio tool '{tool.name}' has no plan steps to run."

    if not config.ALLOW_COMPOSIO_EXECUTION:
        prepared = "\n".join(
            f"  {slug}  arguments={args}" for slug, args in steps
        )
        return (
            f"Composio tool '{tool.name}' prepared (NOT executed — "
            f"ALLOW_COMPOSIO_EXECUTION is off):\n{prepared}"
        )

    return _fire_composio(tool, steps)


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
