"""ToolForge agents — Decomposer, Planner, Composio Agent, Code Builder, Validator.

* decompose_request(request)   -> RequestPlan     : split into atomic sub-tasks
* plan(request)                -> RoutingDecision : route a (sub-)request
* build_composio_tool(request) -> ToolRecord      : build a Composio plan
* build_code_tool(spec)        -> ToolRecord      : build a pure-logic code tool
* validate_tool(record)        -> ValidationResult: confirm a built tool is sound
"""

from toolforge.agents.code_builder import build_code_tool
from toolforge.agents.composio_agent import build_composio_tool
from toolforge.agents.decomposer import decompose_request
from toolforge.agents.planner import plan
from toolforge.agents.validator import validate_tool

__all__ = [
    "decompose_request",
    "plan",
    "build_composio_tool",
    "build_code_tool",
    "validate_tool",
]
