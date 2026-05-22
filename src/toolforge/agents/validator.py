"""Validator — confirms a freshly built tool is sound before it is saved.

Validation differs by tool type and never fires a real action:

* ``code``     — run the code through the Phase 3 sandbox (which also rejects
  network/auth imports).
* ``composio`` — check the plan structurally: every step is well-formed and
  every toolkit it uses is connected. The deep schema / required-argument check
  is the Composio Agent's job at build time, when it reads the action schemas.
"""

from toolforge.composio_layer import connected_toolkits
from toolforge.sandbox import validate_code
from toolforge.state import ToolRecord, ValidationResult


def _validate_composio(tool: ToolRecord) -> ValidationResult:
    """Check a composio tool's plan is sound — without firing any action."""
    plan = tool.plan
    if plan is None or not plan.steps:
        return ValidationResult(
            passed=False, error="composio tool has no plan steps to validate"
        )

    connected = {t.slug for t in connected_toolkits() if t.is_connected}

    problems: list[str] = []
    for index, step in enumerate(plan.steps, start=1):
        if not step.toolkit or not step.action:
            problems.append(f"step {index}: missing a toolkit or action slug")
            continue
        if step.toolkit.lower() not in connected:
            problems.append(
                f"step {index}: toolkit '{step.toolkit}' is not connected"
            )

    if problems:
        return ValidationResult(passed=False, error="; ".join(problems))

    summary = " -> ".join(step.action for step in plan.steps)
    return ValidationResult(
        passed=True, stdout=f"composio plan validated: {summary}"
    )


def validate_tool(tool: ToolRecord) -> ValidationResult:
    """Validate a built tool and report pass/fail.

    A ``code`` tool is run in the sandbox; a ``composio`` tool's plan is checked
    structurally. Neither path executes a real Composio action.
    """
    if tool.tool_type == "composio":
        return _validate_composio(tool)

    if not tool.code or not tool.code.strip():
        return ValidationResult(
            passed=False, error="code-type tool has no code to validate"
        )
    return validate_code(tool.code)
