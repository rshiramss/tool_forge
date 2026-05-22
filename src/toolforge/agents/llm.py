"""Shared LLM construction for ToolForge agents.

All agents run on the same OpenAI chat model, configured in .env. Composio's
meta tools are designed and tested against OpenAI tool calling — strict
tool-call validation on other providers rejects their meta-tool schemas.
"""

from crewai import LLM

from toolforge import config


def build_llm() -> LLM:
    """Return the CrewAI LLM that powers ToolForge's agents.

    Importing ``config`` has already loaded ``OPENAI_API_KEY`` into the
    environment, which LiteLLM (used by CrewAI) reads automatically.
    """
    config.openai_api_key()  # fail fast with a clear error if the key is missing
    return LLM(model=f"openai/{config.OPENAI_MODEL}", temperature=0.2)
