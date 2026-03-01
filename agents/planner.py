from crewai import Agent


def make_planner(llm=None):
    return Agent(
        role="Planner",
        goal="Decide if an existing tool can handle the task, or if a new one needs to be built.",
        backstory="You are a smart router. You check the tool registry first before building anything new.",
        verbose=True,
        allow_delegation=True,
        llm=llm,
    )
