import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

load_dotenv()

# Keep Composio cache inside workspace to avoid permission issues on ~/.composio.
os.environ.setdefault(
    "COMPOSIO_CACHE_DIR",
    str(Path(__file__).resolve().parents[1] / ".composio_cache"),
)


def _normalize_service_name(service: str) -> str:
    return service.strip().lower().replace("-", "_").replace(" ", "_")


def _candidate_env_vars(service: str) -> list[str]:
    normalized = _normalize_service_name(service)
    base = normalized.upper()
    return [
        f"{base}_API_KEY",
        f"{base}_TOKEN",
        f"{base}_ACCESS_TOKEN",
    ]


def resolve_api_key(service: str, explicit_env_var: str | None = None) -> str | None:
    """
    Resolve an API key by checking explicit env var first, then common service env patterns.
    """
    if explicit_env_var:
        value = os.getenv(explicit_env_var, "").strip()
        if value:
            return value

    for env_var in _candidate_env_vars(service):
        value = os.getenv(env_var, "").strip()
        if value:
            return value
    return None


def list_composio_connected_accounts() -> list[dict[str, Any]]:
    """
    Return active connected accounts from Composio.
    This does not expose provider secrets; it gives account/toolkit metadata only.
    """
    api_key = os.getenv("COMPOSIO_API_KEY", "").strip()
    if not api_key:
        return []

    try:
        from composio import Composio
    except Exception:
        return []

    try:
        client = Composio(api_key=api_key)
        response = client.connected_accounts.list()
        items = getattr(response, "items", None) or []
        results: list[dict[str, Any]] = []
        for item in items:
            status = getattr(item, "status", None)
            if status and str(status).upper() != "ACTIVE":
                continue
            results.append(
                {
                    "id": getattr(item, "id", None) or getattr(item, "nanoid", None),
                    "toolkit_slug": getattr(item, "toolkit_slug", None),
                    "status": str(status) if status else None,
                }
            )
        return results
    except Exception:
        return []
