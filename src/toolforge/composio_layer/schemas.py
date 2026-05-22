"""Composio action input schemas — fetch a tool's input parameters.

Shared by the executor (to ground argument extraction) and the Composio Agent
(to persist a composio tool's ``args_schema`` at build time). Reads via the
read-only ``COMPOSIO_GET_TOOL_SCHEMAS`` meta tool — the session path, not the
discouraged low-level interface.
"""

from functools import lru_cache
from typing import Any

from toolforge.composio_layer.client import session_tools

_GET_SCHEMAS = "COMPOSIO_GET_TOOL_SCHEMAS"


def _attr(obj: Any, *names: str, default: Any = None) -> Any:
    """Read a field from a dict or an object, trying each name in order."""
    for name in names:
        if isinstance(obj, dict):
            if name in obj:
                return obj[name]
        elif hasattr(obj, name):
            return getattr(obj, name)
    return default


@lru_cache(maxsize=1)
def _get_schemas_tool() -> Any:
    """Return the COMPOSIO_GET_TOOL_SCHEMAS meta tool from the session."""
    return session_tools(only=(_GET_SCHEMAS,))[0]


@lru_cache(maxsize=128)
def action_params(slug: str) -> str:
    """Return a readable list of a Composio action's input parameters.

    Each line is ``name (type, required|optional): description``. Returns an
    empty string if the schema cannot be retrieved. Cached per slug.
    """
    if not slug or not slug.strip():
        return ""
    slug = slug.strip().upper()
    try:
        response = _get_schemas_tool().run(
            tool_slugs=[slug], include=["input_schema"]
        )
    except Exception:  # noqa: BLE001 - schema lookup is best-effort
        return ""

    data = _attr(response, "data", default={}) or {}
    schemas = _attr(data, "tool_schemas", default={}) or {}
    schema = schemas.get(slug) if isinstance(schemas, dict) else None
    if schema is None:
        return ""

    raw = _attr(schema, "input_parameters", "input_schema", "parameters", default={})
    raw = raw if isinstance(raw, dict) else {}
    properties = raw.get("properties", {}) or {}
    required = set(raw.get("required", []) or [])

    lines: list[str] = []
    for name, spec in properties.items():
        spec = spec if isinstance(spec, dict) else {}
        flag = "required" if name in required else "optional"
        desc = " ".join(str(spec.get("description", "")).split())[:200]
        lines.append(f"     - {name} ({spec.get('type', '')}, {flag}): {desc}")
    return "\n".join(lines)
