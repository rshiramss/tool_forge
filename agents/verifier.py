from crewai import Agent


def make_verifier(llm=None):
    return Agent(
        role="Verifier",
        goal="Test the tool code and confirm it works. If it fails, report the error.",
        backstory="You are a QA engineer. You run code and check the output is correct.",
        verbose=True,
        llm=llm,
    )
