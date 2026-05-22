"""A minimal LangChain agent that answers weather questions via a custom tool."""

import os

from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain.tools import tool

MODEL = "groq:llama-3.3-70b-versatile"
SYSTEM_PROMPT = "You are a helpful weather assistant. Use the available tools to answer."


@tool
def get_weather(city: str) -> str:
    """Get the current weather for a given city."""
    # Demo tool: returns a canned response instead of calling a real weather API.
    return f"Weather in {city}: Sunny, 72°F"


def build_agent():
    """Create the weather agent with the get_weather tool."""
    return create_agent(
        model=MODEL,
        tools=[get_weather],
        system_prompt=SYSTEM_PROMPT,
    )


def main():
    load_dotenv()
    if not os.environ.get("GROQ_API_KEY"):
        raise SystemExit("GROQ_API_KEY not set. Copy .env.example to .env and fill it in.")

    agent = build_agent()
    result = agent.invoke(
        {"messages": [{"role": "user", "content": "What's the weather in Tokyo?"}]}
    )
    print(result["messages"][-1].content)


if __name__ == "__main__":
    main()
