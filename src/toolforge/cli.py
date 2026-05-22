"""Command-line entry point for ToolForge.

A thin dev runner: take a request, run the Flow, print the decomposition plan
and the result.

    python -m toolforge "<your request>"
"""

import sys

from toolforge.config import ConfigError
from toolforge.flow import run_toolforge
from toolforge.interaction import ConsoleInteraction
from toolforge.state import ToolForgeState


def _format_plan(state: ToolForgeState) -> str:
    """Render the decomposed sub-tasks and the route each one took."""
    plan = state.plan
    if plan is None or not plan.subtasks:
        return "Plan: (decomposition did not complete)"

    count = len(plan.subtasks)
    noun = "sub-task" if count == 1 else "sub-tasks"
    lines = [f"Plan: {count} {noun}"]
    for subtask in plan.subtasks:
        if subtask.from_cache:
            route = "reused"
        elif subtask.routing is not None:
            route = subtask.routing.route
        else:
            route = "?"
        depends = (
            f" (after step {', '.join(str(d + 1) for d in subtask.depends_on)})"
            if subtask.depends_on
            else ""
        )
        lines.append(f"  {subtask.index + 1}. [{route}] {subtask.description}{depends}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Run one request through ToolForge. Returns a process exit code."""
    argv = sys.argv[1:] if argv is None else argv
    request = " ".join(argv).strip()
    if not request:
        print('Usage: python -m toolforge "<your request>"', file=sys.stderr)
        return 1

    print(f'ToolForge — request: "{request}"\n')
    try:
        state = run_toolforge(request, interaction=ConsoleInteraction())
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # surface a readable message, not a traceback
        print(f"ToolForge failed: {exc}", file=sys.stderr)
        return 1

    print(_format_plan(state))
    print(f"\nResult:\n{state.result or '(no result)'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
