"""CrewAI tool wrappers around ToolForge's registry.

These let an agent call ToolForge's own registry. Composio is reached through
the session meta tools, not through wrappers here.
"""

from toolforge.tools.registry_tools import load_registry_tool, search_registry

__all__ = ["search_registry", "load_registry_tool"]
