"""User-facing prompts for tool reuse and saving (Phase 8).

ToolForge surfaces two decisions to the user — reuse a cached tool, and save a
freshly built one — through a small interaction layer, dependency-injected into
the Flow so the engine itself stays headless.

* ``NonInteractive`` — the engine default: never reuse, never save. Headless
  runs and tests never block and never touch cached tools.
* ``ConsoleInteraction`` — the CLI: blocking stdin prompts.

The Phase 11 frontend adds an async implementation over CrewAI's
``HumanFeedbackProvider`` / ``HumanFeedbackPending`` / ``Flow.from_pending`` /
``resume`` pause-and-resume machinery.
"""

from typing import Protocol, runtime_checkable

from toolforge.state import ToolMatch, ToolRecord


@runtime_checkable
class ToolForgeInteraction(Protocol):
    """How the engine asks the user to pick a cached tool / confirm a save."""

    def pick_tool(self, query: str, matches: list[ToolMatch]) -> ToolRecord | None:
        """Return the tool the user picked to reuse, or None to build fresh."""
        ...

    def confirm_save(self, tool: ToolRecord, result: str) -> bool:
        """Return True if the user wants the freshly built tool saved."""
        ...


class NonInteractive:
    """Default interaction — never reuse a cached tool, never save.

    Keeps headless runs and tests deterministic: every run builds fresh and
    saves nothing.
    """

    def pick_tool(self, query: str, matches: list[ToolMatch]) -> ToolRecord | None:
        return None

    def confirm_save(self, tool: ToolRecord, result: str) -> bool:
        return False


class ConsoleInteraction:
    """CLI interaction — blocking stdin prompts."""

    def pick_tool(self, query: str, matches: list[ToolMatch]) -> ToolRecord | None:
        if not matches:
            return None
        print(f'\nRegistry matches for: "{query}"')
        for position, match in enumerate(matches, start=1):
            print(f"  [{position}] {match.tool.name}  (similarity {match.score:.2f})")
            print(f"      {match.tool.description}")
        choice = input(
            "Reuse one? Enter its number, or press Enter to build fresh: "
        ).strip()
        if choice.isdigit():
            index = int(choice)
            if 1 <= index <= len(matches):
                return matches[index - 1].tool
        return None

    def confirm_save(self, tool: ToolRecord, result: str) -> bool:
        print(f"\nTool '{tool.name}' ran successfully.")
        answer = input(
            "Save it to the registry for future reuse? [y/N]: "
        ).strip().lower()
        return answer in ("y", "yes")
