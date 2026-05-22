"""Code Builder agent — generates a generalized pure-logic code tool.

Used only for the ``build`` route: pure logic (maths, parsing, formatting, text
transforms) touching no external service.

The tool is built **generalized** — its variable parts (counts, names, filters)
are exposed as named parameters in an ``args_schema``, never hardcoded from the
request. The entry point is ``run_tool(args)`` where ``args`` is a dict. The
``description`` is capability-level, not the original prompt — so the saved tool
(and its embedding) is reusable for any future request.

Correctness — compiles, defines ``run_tool``, imports nothing forbidden — is
enforced downstream by the Validator (Phase 3 sandbox + AST check) and the
Flow's build/validate retry loop, so this module just produces the candidate.
"""

from crewai import Agent, Crew, Task
from pydantic import BaseModel, Field

from toolforge.agents.llm import build_llm
from toolforge.naming import normalize_tool_name
from toolforge.state import ToolRecord


class _GeneratedTool(BaseModel):
    """The Code Builder's structured output."""

    name: str = Field(description="A short snake_case name for what the tool does.")
    description: str = Field(
        description="A generalized, capability-level description — what the tool "
        "does for ANY inputs, with no values from the original request."
    )
    code: str = Field(
        description="Python defining run_tool(args), where args is a dict of the "
        "tool's parameters. Standard library only."
    )
    args_schema: dict = Field(
        default_factory=dict,
        description="The tool's parameters: {name: {type, description}}.",
    )


def _builder_agent() -> Agent:
    return Agent(
        role="Code Tool Builder",
        goal="Write a small, correct, GENERALIZED pure-logic Python tool.",
        backstory=(
            "You are an expert Python developer. You write simple, self-contained "
            "tool functions using only the standard library — never network "
            "calls, external APIs, or credentials. You always generalize: the "
            "variable parts of a request become parameters, never hardcoded."
        ),
        llm=build_llm(),
        verbose=False,
    )


def build_code_tool(spec: str, name: str | None = None) -> ToolRecord:
    """Build a generalized pure-logic code tool from a specification.

    Returns a ``code`` ToolRecord whose entry point is ``run_tool(args)`` and
    whose ``args_schema`` / ``description`` are generalized for reuse.

    Raises:
        ValueError: if ``spec`` is empty, or the agent produced no usable tool.
    """
    if not spec or not spec.strip():
        raise ValueError("build_code_tool: spec must be a non-empty string")
    spec = spec.strip()

    agent = _builder_agent()
    task = Task(
        description=(
            f"Build a pure-logic Python tool for this specification:\n{spec}\n\n"
            "GENERALIZE it — the saved tool must work for any future request, "
            "not just this one:\n"
            "1. Identify the variable parts (counts, names, filters, text). "
            "Expose each as a parameter; NEVER hardcode the specification's "
            "specific values into the code.\n"
            "2. Define exactly one function: run_tool(args), where args is a "
            "dict. Read each parameter with args.get('<name>'); tolerate a "
            "missing key with a sensible default.\n"
            "3. PURE LOGIC ONLY — Python standard library, no network, no APIs, "
            "no credentials, no `requests`/`urllib`/`imaplib`/`socket`.\n"
            "4. Do not call run_tool at the top level.\n\n"
            "Return: name (snake_case); description (a GENERALIZED capability "
            "description — what it does for any inputs, with NO values from this "
            "specification); code; and args_schema as {param: {type, description}}."
        ),
        expected_output="A generalized code tool as structured data.",
        agent=agent,
        output_pydantic=_GeneratedTool,
    )
    result = Crew(agents=[agent], tasks=[task], verbose=False).kickoff()

    generated = result.pydantic
    if not isinstance(generated, _GeneratedTool) or not generated.code.strip():
        raise ValueError("build_code_tool: the agent produced no usable tool")

    tool_name = name or normalize_tool_name(generated.name, fallback="")
    if not tool_name:
        tool_name = normalize_tool_name(spec, fallback="generated_tool")

    return ToolRecord(
        name=tool_name,
        description=generated.description.strip() or spec,
        tool_type="code",
        code=generated.code,
        args_schema=generated.args_schema if isinstance(generated.args_schema, dict) else {},
    )
