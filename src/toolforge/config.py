"""Environment configuration for ToolForge.

Loads the project ``.env`` once on import and exposes typed accessors. Required
values are fetched through :func:`require`, which fails loudly with the name of
any missing variable. Use :func:`validate` at startup to check a whole section
at once.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_ENV_PATH = _PROJECT_ROOT / ".env"

# override=True: the project .env is the single source of truth for ToolForge,
# so it wins over any stale variable left in the shell environment.
load_dotenv(dotenv_path=_ENV_PATH, override=True)


class ConfigError(RuntimeError):
    """Raised when required configuration is missing or invalid."""


def get(name: str, default: str | None = None) -> str | None:
    """Return an environment variable, stripped, or ``default`` if unset/empty."""
    value = os.getenv(name)
    if value is None:
        return default
    value = value.strip()
    return value if value else default


def require(name: str) -> str:
    """Return a required environment variable, or raise :class:`ConfigError`."""
    value = get(name)
    if not value:
        raise ConfigError(
            f"Missing required environment variable '{name}'. "
            f"Add it to {_ENV_PATH}."
        )
    return value


# Variables each subsystem needs. Used by validate() to fail fast at startup.
REQUIRED_BY_SECTION: dict[str, list[str]] = {
    "composio": ["COMPOSIO_API_KEY", "COMPOSIO_USER_ID"],
    "openai": ["OPENAI_API_KEY"],
    "snowflake": [
        "SNOWFLAKE_USER",
        "SNOWFLAKE_PASSWORD",
        "SNOWFLAKE_ACCOUNT",
        "SNOWFLAKE_WAREHOUSE",
        "SNOWFLAKE_DATABASE",
        "SNOWFLAKE_SCHEMA",
    ],
}


def validate(*sections: str) -> None:
    """Raise :class:`ConfigError` listing every missing variable in ``sections``.

    Example: ``config.validate("composio")`` before using the Composio layer.
    """
    missing: list[str] = []
    for section in sections:
        for name in REQUIRED_BY_SECTION.get(section, []):
            if not get(name):
                missing.append(name)
    if missing:
        raise ConfigError(
            "Missing required environment variables: " + ", ".join(missing)
        )


# --- Composio --------------------------------------------------------------

def composio_api_key() -> str:
    return require("COMPOSIO_API_KEY")


def composio_user_id() -> str:
    return require("COMPOSIO_USER_ID")


# --- OpenAI / embeddings ---------------------------------------------------

def openai_api_key() -> str:
    return require("OPENAI_API_KEY")


OPENAI_EMBEDDING_MODEL = get("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")

# Must match the registry's VECTOR column. 1536 = text-embedding-3-small default.
OPENAI_EMBEDDING_DIMENSIONS = int(get("OPENAI_EMBEDDING_DIMENSIONS", "1536"))

# Chat model powering the agents. CrewAI/LiteLLM model id is "openai/<model>".
# gpt-5.4-mini: recent, cost-effective ($0.75/$4.50 per 1M tokens), and reliable
# at the tool calling the Composio meta tools require. Composio's meta tools are
# designed and tested against OpenAI tool calling.
OPENAI_MODEL = get("OPENAI_MODEL", "gpt-5.4-mini")


# --- Snowflake -------------------------------------------------------------

def snowflake_params() -> dict[str, str]:
    """Connection keyword arguments for snowflake.connector.connect()."""
    return {
        "user": require("SNOWFLAKE_USER"),
        "password": require("SNOWFLAKE_PASSWORD"),
        "account": require("SNOWFLAKE_ACCOUNT"),
        "warehouse": require("SNOWFLAKE_WAREHOUSE"),
        "database": require("SNOWFLAKE_DATABASE"),
        "schema": require("SNOWFLAKE_SCHEMA"),
    }


# --- App settings ----------------------------------------------------------

# A search result counts as a cache hit only at or above this cosine score.
# Tuned from observed text-embedding-3-small scores: genuine same-intent
# queries land ~0.45-0.75, unrelated queries ~0.05-0.15. 0.35 separates them
# with margin. Revisit as the registry grows.
SIMILARITY_THRESHOLD = float(get("SIMILARITY_THRESHOLD", "0.35"))

# Maximum Builder rebuild attempts before giving up.
MAX_BUILD_RETRIES = int(get("MAX_BUILD_RETRIES", "3"))

# Composio tools execute REAL actions (a real email read, a real issue created)
# — so execution is opt-in. Off by default: the Executor returns the prepared
# plan (action slugs + resolved arguments) instead of firing anything.
ALLOW_COMPOSIO_EXECUTION = (
    (get("ALLOW_COMPOSIO_EXECUTION", "false") or "false").lower()
    in ("1", "true", "yes", "on")
)
