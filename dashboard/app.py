import streamlit as st
import subprocess

from tools.snowflake_registry import list_tools

st.title("ToolForge Dashboard")

st.subheader("Run a Task")
user_input = st.text_input("What do you want the agent to do?")
if st.button("Run") and user_input:
    with st.spinner("Agent is working..."):
        result = subprocess.run(
            ["python", "main.py", user_input],
            capture_output=True,
            text=True,
        )
        st.code(result.stdout)

st.subheader("Tool Registry")
tools = list_tools()
if tools:
    for name, desc in tools:
        st.markdown(f"**{name}** - {desc}")
else:
    st.info("No tools built yet. Run a task first!")
