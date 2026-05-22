"""CrewAI tools wrapping the Phase 1 registry.

Each is a CrewAI tool an agent can call to reach the ToolForge registry. Tools
must return strings, so results are serialized to JSON.

Composio discovery is *not* wrapped here — agents reach Composio through the
session meta tools (``COMPOSIO_SEARCH_TOOLS`` and friends) directly, never
through a ToolForge wrapper. See ``composio_layer`` / Section 3 of build.md.
"""

import json

from crewai.tools import tool

from toolforge.registry import load_tool, search_tool


@tool("search_registry")
def search_registry(query: str) -> str:
    """Search the ToolForge tool registry for tools similar to the query.
    Returns a JSON list of {name, description, score}, best match first."""
    matches = search_tool(query)
    return json.dumps(
        [
            {"name": m.tool.name, "description": m.tool.description, "score": m.score}
            for m in matches
        ]
    )


@tool("load_registry_tool")
def load_registry_tool(name: str) -> str:
    """Load a stored tool from the registry by its exact name.
    Returns the tool as JSON, or an empty object if there is no such tool."""
    record = load_tool(name)
    return record.model_dump_json() if record else "{}"
