"""Phase 2 verification — Composio integration layer.

Integration tests: they hit the real Composio API. Skipped automatically when
``COMPOSIO_API_KEY`` / ``COMPOSIO_USER_ID`` are not set, so the suite stays
green without secrets.

Run with:  pytest -v tests/test_composio_layer.py
"""

import pytest

from toolforge import config
from toolforge.composio_layer import (
    ConnectedToolkit,
    connected_toolkits,
    get_session,
    session_tools,
)

pytestmark = pytest.mark.skipif(
    not (config.get("COMPOSIO_API_KEY") and config.get("COMPOSIO_USER_ID")),
    reason="COMPOSIO_API_KEY / COMPOSIO_USER_ID not set — Composio tests skipped",
)

# The meta tools a default session must expose for the agents (Phase 4).
META_TOOLS = {
    "COMPOSIO_SEARCH_TOOLS",
    "COMPOSIO_GET_TOOL_SCHEMAS",
    "COMPOSIO_MULTI_EXECUTE_TOOL",
    "COMPOSIO_REMOTE_WORKBENCH",
}


# --- Step 1: client + session --------------------------------------------

def test_session_is_created():
    """A Composio session is created for the configured user."""
    assert get_session() is not None


# --- Step 3: meta tools for agents ---------------------------------------

def test_session_tools_expose_the_meta_tools():
    """session_tools() returns the Composio meta tools as CrewAI tools."""
    tools = session_tools()
    assert tools, "expected at least one tool"

    names = {str(getattr(t, "name", "")).upper() for t in tools}
    missing = META_TOOLS - names
    assert not missing, f"missing meta tools: {missing}"


# --- Step 2: connected-integration detection -----------------------------

def test_connected_toolkits_reports_connection_status():
    """connected_toolkits() lists toolkits, each flagged connected or not."""
    toolkits = connected_toolkits()
    assert isinstance(toolkits, list)
    assert toolkits, "expected at least one toolkit"
    assert all(isinstance(t, ConnectedToolkit) for t in toolkits)
    assert all(isinstance(t.is_connected, bool) for t in toolkits)
    assert all(t.slug for t in toolkits)


def test_at_least_one_integration_is_connected():
    """The configured user has connected at least one integration.

    This is a stated prerequisite (build.md Section 2). A connected toolkit
    carries its connected account id.
    """
    connected = [t for t in connected_toolkits() if t.is_connected]
    assert connected, (
        "no connected Composio account found — connect one in the dashboard"
    )
    assert all(t.account_id for t in connected)
