import sys
import os
import ast
import re
from pathlib import Path

from crewai import Crew, LLM, Task
from dotenv import load_dotenv

from agents.builder import make_builder
from agents.planner import make_planner
from agents.verifier import make_verifier
from tools.composio_keys import list_composio_connected_accounts
from tools.snowflake_registry import list_tools, save_tool

load_dotenv(dotenv_path=Path(__file__).with_name(".env"), override=True)


def build_llm() -> LLM:
    provider = os.getenv("LLM_PROVIDER", "openai").strip().lower()

    if provider == "openai":
        key = os.getenv("OPENAI_API_KEY", "").strip()
        if not key or "your-api-key" in key.lower():
            raise SystemExit(
                "LLM_PROVIDER=openai requires a valid OPENAI_API_KEY in .env."
            )
        model = os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip()
        return LLM(model=f"openai/{model}", api_key=key)

    if provider == "snowflake_cortex":
        model = os.getenv("SNOWFLAKE_CORTEX_MODEL", "llama3.1-70b").strip()

        # LiteLLM's Snowflake provider expects account locator style account id.
        if not os.getenv("SNOWFLAKE_ACCOUNT_ID"):
            account = os.getenv("SNOWFLAKE_ACCOUNT", "").strip()
            if account:
                os.environ["SNOWFLAKE_ACCOUNT_ID"] = account.split(".")[0]

        if not os.getenv("SNOWFLAKE_JWT"):
            raise SystemExit(
                "LLM_PROVIDER=snowflake_cortex requires SNOWFLAKE_JWT "
                "(and SNOWFLAKE_ACCOUNT_ID) for CrewAI/LiteLLM. "
                "If you only have username/password, use Snowflake for registry "
                "and set LLM_PROVIDER=openai for agents."
            )

        return LLM(model=f"snowflake/{model}")

    raise SystemExit(
        "Unsupported LLM_PROVIDER. Use one of: openai, snowflake_cortex."
    )


def _extract_python_code(text: str) -> str:
    """Extract Python code from markdown. Prefer a block that contains def run_tool."""
    blocks = re.findall(r"```python\s*(.*?)```", text, flags=re.DOTALL | re.IGNORECASE)
    if not blocks:
        return text.strip()
    # Prefer block that defines run_tool (avoids picking a demo snippet)
    for block in blocks:
        s = block.strip()
        if "def run_tool" in s:
            return s
    return blocks[0].strip()


def _derive_tool_name(user_request: str) -> str:
    name = re.sub(r"[^a-zA-Z0-9]+", "_", user_request).strip("_").lower()
    return f"tool_{name[:40]}" if name else "tool_generated"


def _validate_generated_tool(code: str) -> tuple[bool, str]:
    placeholders = ("your_api_key", "your-api-key", "sk-...")
    lowered = code.lower()
    if any(p in lowered for p in placeholders):
        return False, "Rejected: code contains placeholder credential text."

    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return False, f"Rejected: invalid Python syntax ({exc})."

    run_tool_node = None
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "run_tool":
            run_tool_node = node
            break
    if run_tool_node is None:
        return False, "Rejected: missing function `run_tool(input)`."
    if len(run_tool_node.args.args) != 1:
        return False, "Rejected: `run_tool` must accept exactly one argument."

    # Ensure parsed location is actually used in the function body.
    location_occurrences = 0
    for node in ast.walk(run_tool_node):
        if isinstance(node, ast.Name) and node.id == "location":
            location_occurrences += 1
    if location_occurrences < 2:
        return False, "Rejected: `location` must be parsed from input and used in the API request."

    skyfire_calls = []
    resolve_calls = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"call_paid_api", "call_paid_get_api"}:
            skyfire_calls.append(node)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "resolve_api_key":
            resolve_calls.append(node)
    if not skyfire_calls:
        return False, "Rejected: tool must include a Skyfire call (`call_paid_api` or `call_paid_get_api`)."
    if resolve_calls and any(len(call.args) < 1 for call in resolve_calls):
        return False, "Rejected: `resolve_api_key` must include a service argument."

    # Ensure Skyfire call signatures are plausible and use actual URL-like args.
    assigned_str: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                assigned_str[node.targets[0].id] = node.value.value

    def _arg_str(call: ast.Call, idx: int) -> str | None:
        if len(call.args) <= idx:
            return None
        arg = call.args[idx]
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            return arg.value
        if isinstance(arg, ast.Name):
            return assigned_str.get(arg.id)
        return None

    for call in skyfire_calls:
        if len(call.args) < 2:
            return False, "Rejected: Skyfire calls must provide `service_url` and `endpoint`."
        service_url = _arg_str(call, 0)
        endpoint = _arg_str(call, 1)
        if service_url is not None and not service_url.startswith("http"):
            return False, "Rejected: Skyfire `service_url` must be a real URL (starting with http/https)."
        if endpoint is not None and not endpoint.startswith("http"):
            return False, "Rejected: Skyfire `endpoint` must be a real URL (starting with http/https)."

    # Reject if code still runs run_tool at top level (sanitizer should strip this)
    for node in tree.body:
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            if isinstance(node.value.func, ast.Name) and node.value.func.id == "run_tool":
                return False, "Rejected: generated code must not execute run_tool() at top level (only define the function)."
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            if isinstance(node.value.func, ast.Name) and node.value.func.id == "run_tool":
                return False, "Rejected: generated code must not execute run_tool() at top level (only define the function)."

    return True, "ok"


def _sanitize_generated_tool(code: str) -> str:
    """
    Keep imports + run_tool function, drop top-level execution/demo lines.
    """
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return code

    kept_nodes: list[ast.stmt] = []
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            kept_nodes.append(node)
        elif isinstance(node, ast.FunctionDef) and node.name == "run_tool":
            kept_nodes.append(node)
        else:
            # Drop all other top-level statements (example invocations, prints, prose).
            continue

    if not kept_nodes:
        return code

    sanitized = ast.unparse(ast.Module(body=kept_nodes, type_ignores=[]))
    return sanitized.strip() + "\n"


def run(user_request: str):
    llm = build_llm()

    # Show existing tools to the planner
    existing_tools = list_tools()
    tools_summary = "\n".join([f"- {name}: {desc}" for name, desc in existing_tools]) or "None"
    connected_accounts = list_composio_connected_accounts()
    skyfire_available = bool(os.getenv("SKYFIRE_API_KEY", "").strip())
    composio_summary = (
        "\n".join(
            [
                f"- {item.get('toolkit_slug')} (id={item.get('id')}, status={item.get('status')})"
                for item in connected_accounts
            ]
        )
        or "None"
    )

    planner = make_planner(llm=llm)
    builder = make_builder(llm=llm)
    verifier = make_verifier(llm=llm)

    runtime_api_contract = """
        Runtime API contract (do not invent APIs):
        1) from tools.skyfire_pay import call_paid_api, call_paid_get_api
           - call_paid_api(service_url: str, endpoint: str, payload: dict) -> dict
           - call_paid_get_api(service_url: str, endpoint: str, params: dict | None = None) -> dict
        2) from tools.composio_keys import resolve_api_key
           - resolve_api_key(service: str, explicit_env_var: str | None = None) -> str | None
        3) `service_url` and `endpoint` must be actual URLs, not tool names.
        4) Parse `location` from natural language input and pass it into request params/payload.
        5) Concrete weather example (preferred):
           - service_url = "https://api.openweathermap.org"
           - endpoint = "https://api.openweathermap.org/data/2.5/weather"
           - Skyfire path (no per-service key):
             call_paid_get_api(service_url, endpoint, {"q": location, "units": "imperial"})
           - Fallback path (direct key):
             key = resolve_api_key("openweather", "OPENWEATHER_API_KEY")
             requests.get(endpoint, params={"q": location, "appid": key, "units": "imperial"})
    """

    plan_task = Task(
        description=f"""
        The user wants: "{user_request}"
        Existing tools:
        {tools_summary}
        Composio connected accounts:
        {composio_summary}
        Skyfire available:
        {"Yes" if skyfire_available else "No"}
        {runtime_api_contract}

        Decide: can an existing tool handle this, or do we need to build a new one?
        If existing, return the tool name. If new, describe exactly what the tool should do.
        Prefer designs that can route paid API calls through Skyfire when available.
        """,
        agent=planner,
        expected_output="Either a tool name to reuse, or a description of a new tool to build.",
    )

    build_task = Task(
        description=f"""
        Build a Python function called `run_tool(input)` that handles: "{user_request}"
        {runtime_api_contract}
        Requirements:
        1) Never hardcode API keys and never use placeholders like 'your_api_key'.
        2) Use `from tools.skyfire_pay import call_paid_api, call_paid_get_api` and route requests via Skyfire first.
        3) If Skyfire call fails or SKYFIRE_API_KEY is unavailable, fallback to `from tools.composio_keys import resolve_api_key`.
        4) For weather APIs use `resolve_api_key("openweather", "OPENWEATHER_API_KEY")` only in fallback path.
        5) If both Skyfire and fallback credentials are unavailable, return a clear error dict with remediation steps.
        6) Parse location from natural-language input like "What's the weather in Menlo Park?".
        7) Return only function code; do not execute run_tool at top level.
        8) For weather, use this exact endpoint pair unless user asks otherwise:
           service_url="https://api.openweathermap.org"
           endpoint="https://api.openweathermap.org/data/2.5/weather"
        Return ONLY the raw Python code, no explanation.
        """,
        agent=builder,
        expected_output="A complete Python function called run_tool(input).",
    )

    verify_task = Task(
        description=f"""
        Take the tool code from the previous step.
        {runtime_api_contract}
        Run it mentally or via exec() to verify it works for: "{user_request}"
        If it works, confirm and return the result.
        If it fails, describe the error.
        Also save the tool to Snowflake with a short name and description.
        Reject the code if it hardcodes credentials or contains placeholder values.
        Reject the code if it does not include a Skyfire execution path.
        In your final answer, return ONLY the tool source code (imports + def run_tool). Do not add any
        lines that call run_tool(...) or print(...) at the top level.
        """,
        agent=verifier,
        expected_output="The result of running the tool, and confirmation it was saved.",
    )

    crew = Crew(
        agents=[planner, builder, verifier],
        tasks=[plan_task, build_task, verify_task],
        verbose=True,
    )

    result = crew.kickoff()
    raw_output = str(result)
    code = _extract_python_code(raw_output)

    code = _sanitize_generated_tool(code)
    is_valid, validation_msg = _validate_generated_tool(code)
    if not is_valid:
        final = {
            "status": "rejected",
            "reason": validation_msg,
            "raw_output": raw_output,
        }
        print("\nFinal Result:\n", final)
        return final

    name = _derive_tool_name(user_request)
    description = f"Auto-generated tool for: {user_request}"
    saved = save_tool(name=name, description=description, code=code)

    final = {
        "status": "accepted",
        "tool_name": name,
        "saved_to_snowflake": bool(saved),
        "code": code,
    }
    print("\nFinal Result:\n", final)
    return final


if __name__ == "__main__":
    user_request = sys.argv[1] if len(sys.argv) > 1 else "What's the weather in Menlo Park?"
    run(user_request)
