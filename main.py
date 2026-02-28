import sys

from crewai import Crew, Task
from dotenv import load_dotenv

from agents.builder import make_builder
from agents.planner import make_planner
from agents.verifier import make_verifier
from tools.snowflake_registry import list_tools, load_tool, save_tool

load_dotenv()


def run(user_request: str):
    # Show existing tools to the planner
    existing_tools = list_tools()
    tools_summary = "\n".join([f"- {name}: {desc}" for name, desc in existing_tools]) or "None"

    planner = make_planner()
    builder = make_builder()
    verifier = make_verifier()

    plan_task = Task(
        description=f"""
        The user wants: "{user_request}"
        Existing tools:
        {tools_summary}

        Decide: can an existing tool handle this, or do we need to build a new one?
        If existing, return the tool name. If new, describe exactly what the tool should do.
        """,
        agent=planner,
        expected_output="Either a tool name to reuse, or a description of a new tool to build.",
    )

    build_task = Task(
        description=f"""
        Build a Python function called `run_tool(input)` that handles: "{user_request}"
        Return ONLY the raw Python code, no explanation.
        """,
        agent=builder,
        expected_output="A complete Python function called run_tool(input).",
    )

    verify_task = Task(
        description=f"""
        Take the tool code from the previous step.
        Run it mentally or via exec() to verify it works for: "{user_request}"
        If it works, confirm and return the result.
        If it fails, describe the error.
        Also save the tool to Snowflake with a short name and description.
        """,
        agent=verifier,
        expected_output="The result of running the tool, and confirmation it was saved.",
    )

    crew = Crew(
        agents=[planner, builder, verifier],
        tasks=[plan_task, build_task, verify_task],
        verbose=True,
    )

    result = crew.kickoff()
    print("\nFinal Result:\n", result)
    return result


if __name__ == "__main__":
    user_request = sys.argv[1] if len(sys.argv) > 1 else "What's the weather in Menlo Park?"
    run(user_request)
