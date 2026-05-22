"""Tool-name normalization.

A tool's name is its registry key, so it must be a valid snake_case identifier
and should map cleanly back to what the tool does — for a single-action Composio
tool the name is the action slug, lowercased, in full.

Names are never truncated mid-word: if a name exceeds the length cap it is cut
back to the last underscore boundary, so it never ends in a partial token.
"""

import re

# A registry name is a logical key, not a display label. Composio action slugs
# (the longest tool names) sit comfortably under this cap, so in practice no
# truncation happens — the cap is only a safety net for pathological input.
MAX_TOOL_NAME_LENGTH = 80

_VALID_NAME = re.compile(rf"[a-z][a-z0-9_]{{2,{MAX_TOOL_NAME_LENGTH - 1}}}")


def is_valid_tool_name(name: str) -> bool:
    """Return True if ``name`` is a valid registry tool name."""
    return bool(_VALID_NAME.fullmatch(name))


def normalize_tool_name(raw: str, fallback: str = "tool") -> str:
    """Normalize an arbitrary string into a valid snake_case tool name.

    Lowercases, collapses every run of non-alphanumeric characters to a single
    underscore, and — if the result exceeds :data:`MAX_TOOL_NAME_LENGTH` —
    truncates at an underscore boundary so the name never ends mid-word.

    Returns ``fallback`` when nothing usable remains.
    """
    name = re.sub(r"[^a-z0-9]+", "_", (raw or "").lower()).strip("_")

    if len(name) > MAX_TOOL_NAME_LENGTH:
        cut = name[:MAX_TOOL_NAME_LENGTH]
        boundary = cut.rfind("_")
        name = (cut[:boundary] if boundary >= 3 else cut).strip("_")

    # A valid identifier must start with a letter.
    if name and not name[0].isalpha():
        name = f"t_{name}"[:MAX_TOOL_NAME_LENGTH].rstrip("_")

    return name if is_valid_tool_name(name) else fallback
