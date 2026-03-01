from crewai import Agent


def make_builder(llm=None):
    return Agent(
        role="Tool Builder",
        goal="Write clean Python code for a tool that completes the given task.",
        backstory="You are an expert Python developer. You write simple, working tool functions.",
        verbose=True,
        llm=llm,
    )
