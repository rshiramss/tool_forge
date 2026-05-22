"""Composio integration layer.

Phase 2 of the build: create a Composio session, detect which integrations the
user has connected, and expose the Composio meta tools to agents.

ToolForge uses Composio **sessions + meta tools** throughout — never the
low-level ``composio.tools.get()`` / ``composio.tools.execute()`` interface
(see ``docs/build.md`` Section 3). Tool discovery and execution happen when an
agent calls the meta tools from ``session_tools()`` at runtime.
"""

from toolforge.composio_layer.client import (
    get_composio,
    get_session,
    session_tools,
)
from toolforge.composio_layer.connected import ConnectedToolkit, connected_toolkits
from toolforge.composio_layer.schemas import action_params

__all__ = [
    "get_composio",
    "get_session",
    "session_tools",
    "connected_toolkits",
    "ConnectedToolkit",
    "action_params",
]
