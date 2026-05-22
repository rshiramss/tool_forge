"""Detect which Composio integrations the configured user has connected.

This answers "which integrations have I connected?" — ToolForge's Planner uses
it to route a request, and the frontend uses it to show connection status.

Implementation note. The Composio docs suggest ``session.toolkits()`` for this.
In practice, on the current SDK, ``session.toolkits()`` does **not** reflect a
user's stored connections — it reported an ACTIVE Gmail account as not
connected. The reliable source is the user's connected-accounts list, filtered
by user id and ACTIVE status, so that is what this module uses. (This is the
``connected_accounts`` namespace — auth/connection state — not the discouraged
low-level ``composio.tools`` execution interface.)
"""

from typing import Any

from pydantic import BaseModel

from toolforge import config
from toolforge.composio_layer.client import get_composio

# Composio marks a usable connection ACTIVE; others (EXPIRED, etc.) are not.
_ACTIVE_STATUS = "ACTIVE"


class ConnectedToolkit(BaseModel):
    """One Composio toolkit the configured user has an account for."""

    name: str
    slug: str
    is_connected: bool
    account_id: str | None = None


def _attr(obj: Any, *names: str, default: Any = None) -> Any:
    """Read a field from a dict or an object, trying each name in order.

    Composio SDK return types vary between dicts and objects; this tolerates both.
    """
    for name in names:
        if isinstance(obj, dict):
            if name in obj:
                return obj[name]
        elif hasattr(obj, name):
            return getattr(obj, name)
    return default


def connected_toolkits() -> list[ConnectedToolkit]:
    """List the Composio toolkits the configured user has connected.

    One entry per toolkit the user holds an account for. ``is_connected`` is True
    only when that account is ACTIVE; an expired-only connection reports False.
    When a toolkit has both an active and a stale account, the active one wins.

    Raises:
        RuntimeError: if the connected-accounts list cannot be retrieved.
    """
    user_id = config.composio_user_id()
    try:
        response = get_composio().connected_accounts.list()
    except Exception as exc:  # noqa: BLE001 - surface any SDK/network failure clearly
        raise RuntimeError(
            f"connected_toolkits: could not list Composio connected accounts ({exc})"
        ) from exc

    items = _attr(response, "items", default=None) or []

    by_slug: dict[str, ConnectedToolkit] = {}
    for item in items:
        if str(_attr(item, "user_id", default="") or "") != user_id:
            continue

        slug = str(_attr(_attr(item, "toolkit"), "slug", "name", default="") or "").lower()
        if not slug:
            continue

        is_connected = str(_attr(item, "status", default="") or "").upper() == _ACTIVE_STATUS
        account_id = str(_attr(item, "id", default="") or "") or None

        existing = by_slug.get(slug)
        if existing is not None and existing.is_connected and not is_connected:
            continue  # keep the active account over a stale one

        by_slug[slug] = ConnectedToolkit(
            name=slug,
            slug=slug,
            is_connected=is_connected,
            account_id=account_id if is_connected else None,
        )

    return sorted(by_slug.values(), key=lambda t: t.slug)
