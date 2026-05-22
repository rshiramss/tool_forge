"""Composio client and session setup.

Builds one Composio client (wired with the CrewAI provider) and one session
scoped to the configured user, both cached for the life of the process.
"""

from functools import lru_cache
from typing import Any

from composio import Composio
from composio_crewai import CrewAIProvider

from toolforge import config


@lru_cache(maxsize=1)
def get_composio() -> Composio:
    """Return the shared Composio client.

    The CrewAI provider makes ``session.tools()`` return tools already in
    CrewAI's ``BaseTool`` format, ready to hand to agents.
    """
    return Composio(provider=CrewAIProvider(), api_key=config.composio_api_key())


def _active_connection_map() -> dict[str, str]:
    """Map each toolkit the user has an ACTIVE connection for to its account id.

    A bare ``composio.create(user_id=...)`` does **not** auto-attach a user's
    existing connected accounts: ``session.toolkits()`` and the meta tools then
    report every toolkit as not connected (verified on ``composio`` 1.0.0-rc2).
    A connection is surfaced — and executed against — only when it is pinned at
    create() time via ``connected_accounts``. This builds that pin map.

    Raises:
        RuntimeError: if the connected-accounts list cannot be retrieved.
    """
    user_id = config.composio_user_id()
    try:
        response = get_composio().connected_accounts.list()
    except Exception as exc:  # noqa: BLE001 - surface any SDK/network failure clearly
        raise RuntimeError(
            f"get_session: could not list Composio connected accounts ({exc})"
        ) from exc

    items = getattr(response, "items", None) or []
    mapping: dict[str, str] = {}
    for item in items:
        if str(getattr(item, "user_id", "") or "") != user_id:
            continue
        if str(getattr(item, "status", "") or "").upper() != "ACTIVE":
            continue
        toolkit = getattr(item, "toolkit", None)
        slug = str(
            getattr(toolkit, "slug", "") or getattr(toolkit, "name", "") or ""
        ).lower()
        account_id = str(getattr(item, "id", "") or "")
        if slug and account_id and slug not in mapping:
            mapping[slug] = account_id
    return mapping


@lru_cache(maxsize=1)
def get_session() -> Any:
    """Return a Composio session scoped to ``COMPOSIO_USER_ID``.

    The session is the runtime context: whose connected accounts are in scope,
    which toolkits are available, and where execution state persists. Cached for
    the life of the process and reused across calls.

    The user's ACTIVE connected accounts are **pinned** into the session via
    ``connected_accounts`` — without this a bare session does not surface them,
    so ``session.toolkits()`` and the meta tools report nothing as connected and
    tool execution cannot resolve the right account.

    Raises:
        RuntimeError: if the session cannot be created — a bad API key, a bad
            user id, or Composio being unreachable.
    """
    try:
        connected = _active_connection_map()
        kwargs: dict[str, Any] = {"user_id": config.composio_user_id()}
        if connected:
            kwargs["connected_accounts"] = {
                slug: [account_id] for slug, account_id in connected.items()
            }
        return get_composio().create(**kwargs)
    except RuntimeError:
        raise  # already a clear, named error
    except Exception as exc:  # noqa: BLE001 - surface any SDK/network failure clearly
        raise RuntimeError(
            "get_session: could not create a Composio session — check "
            f"COMPOSIO_API_KEY and COMPOSIO_USER_ID ({exc})"
        ) from exc


def session_tools(only: tuple[str, ...] | None = None) -> list[Any]:
    """Return the session's CrewAI-formatted Composio meta tools.

    The full set includes ``COMPOSIO_SEARCH_TOOLS``, ``COMPOSIO_GET_TOOL_SCHEMAS``,
    ``COMPOSIO_MULTI_EXECUTE_TOOL`` and ``COMPOSIO_REMOTE_WORKBENCH``. Agents are
    handed these (Phase 4) so they discover and execute Composio tools at
    runtime — ToolForge never uses the low-level ``composio.tools`` interface.

    Args:
        only: If given, return just the meta tools with these names. Use it to
            hand an agent a narrow, read-only subset (e.g. only the search tool).

    Raises:
        RuntimeError: if the session or its tools cannot be retrieved, or if a
            name in ``only`` is not among the session's tools.
    """
    try:
        tools = list(get_session().tools())
    except RuntimeError:
        raise  # already a clear get_session error
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            f"session_tools: could not load Composio tools ({exc})"
        ) from exc

    if only is None:
        return tools

    wanted = {name.upper() for name in only}
    selected = [t for t in tools if str(getattr(t, "name", "")).upper() in wanted]
    found = {str(getattr(t, "name", "")).upper() for t in selected}
    missing = wanted - found
    if missing:
        raise RuntimeError(
            f"session_tools: meta tools not found in the session: {sorted(missing)}"
        )
    return selected
