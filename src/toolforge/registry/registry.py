"""The tool registry — save, load, and semantically search ToolForge tools.

Backed by the Snowflake ``tools`` table. Embeddings are written inline in the
SQL text because Snowflake does not support server-side binding for VECTOR
columns; all other values use ordinary bind parameters.
"""

import json
from typing import Any

from toolforge import config
from toolforge.registry.client import cursor
from toolforge.registry.embeddings import embed_text
from toolforge.state import ToolMatch, ToolPlan, ToolRecord

# Columns of a full tool record, in ToolRecord field order.
_RECORD_COLUMNS = "name, description, tool_type, plan, code, args_schema, usage_count"


def _vector_literal(vector: list[float]) -> str:
    """Render a vector as an inline SQL literal cast to the registry VECTOR type."""
    dimension = config.OPENAI_EMBEDDING_DIMENSIONS
    if len(vector) != dimension:
        raise ValueError(
            f"_vector_literal: expected {dimension} values, got {len(vector)}"
        )
    body = ",".join(repr(float(x)) for x in vector)
    return f"[{body}]::VECTOR(FLOAT, {dimension})"


def _plan_to_json(plan: ToolPlan | None) -> str | None:
    """Serialize a tool plan for the VARIANT column, or None for a SQL NULL."""
    return plan.model_dump_json() if plan is not None else None


def _parse_variant(value: Any) -> Any:
    """Parse a VARIANT column value (Snowflake returns these as JSON strings)."""
    if value is None or isinstance(value, (dict, list)):
        return value
    return json.loads(value)


def _row_to_record(row: tuple) -> ToolRecord:
    """Build a ToolRecord from a row selected with _RECORD_COLUMNS."""
    name, description, tool_type, plan, code, args_schema, usage_count = row
    parsed_plan = _parse_variant(plan)
    return ToolRecord(
        name=name,
        description=description,
        tool_type=tool_type,
        plan=ToolPlan(**parsed_plan) if parsed_plan is not None else None,
        code=code,
        args_schema=_parse_variant(args_schema) or {},
        usage_count=int(usage_count or 0),
    )


def save_tool(tool: ToolRecord) -> None:
    """Insert a tool, or update it in place if one with that name exists.

    The embedding is computed from the tool's name and description. ``usage_count``
    is left untouched — re-saving a tool is not a reuse. It starts at 0 on insert
    and is bumped only by :func:`increment_usage` when a request is served from
    the registry cache.
    """
    embedding = embed_text(f"{tool.name}. {tool.description}")
    vector_sql = _vector_literal(embedding)
    plan_json = _plan_to_json(tool.plan)
    args_json = json.dumps(tool.args_schema or {})

    statement = f"""
        MERGE INTO tools t
        USING (SELECT %s AS name) s ON t.name = s.name
        WHEN MATCHED THEN UPDATE SET
            description = %s,
            tool_type   = %s,
            plan        = PARSE_JSON(%s),
            code        = %s,
            args_schema = PARSE_JSON(%s),
            embedding   = {vector_sql}
        WHEN NOT MATCHED THEN INSERT
            (name, description, tool_type, plan, code, args_schema, embedding, usage_count)
        VALUES
            (%s, %s, %s, PARSE_JSON(%s), %s, PARSE_JSON(%s), {vector_sql}, 0)
    """
    params = (
        tool.name,
        tool.description, tool.tool_type, plan_json, tool.code, args_json,
        tool.name, tool.description, tool.tool_type, plan_json, tool.code, args_json,
    )
    with cursor() as cur:
        cur.execute(statement, params)


def increment_usage(name: str) -> None:
    """Record one reuse of a tool — bump its ``usage_count`` by one.

    Called when a request is served from the registry cache. A no-op (no error)
    if no tool with that name exists.

    Raises:
        ValueError: if ``name`` is empty.
    """
    if not name or not name.strip():
        raise ValueError("increment_usage: name must be a non-empty string")

    statement = "UPDATE tools SET usage_count = usage_count + 1 WHERE name = %s"
    with cursor() as cur:
        cur.execute(statement, (name.strip(),))


def load_tool(name: str) -> ToolRecord | None:
    """Return the tool with the exact given name, or None if there is none."""
    if not name or not name.strip():
        raise ValueError("load_tool: name must be a non-empty string")

    statement = f"SELECT {_RECORD_COLUMNS} FROM tools WHERE name = %s"
    with cursor() as cur:
        cur.execute(statement, (name.strip(),))
        row = cur.fetchone()
    return _row_to_record(row) if row else None


def search_tool(query: str, k: int = 5) -> list[ToolMatch]:
    """Return the ``k`` tools most semantically similar to ``query``, best first.

    Similarity is cosine similarity between the query embedding and each tool's
    stored embedding, computed in Snowflake with ``VECTOR_COSINE_SIMILARITY``.
    """
    if not query or not query.strip():
        raise ValueError("search_tool: query must be a non-empty string")
    if k < 1:
        raise ValueError("search_tool: k must be at least 1")

    embedding = embed_text(query)
    vector_sql = _vector_literal(embedding)
    statement = f"""
        SELECT {_RECORD_COLUMNS},
               VECTOR_COSINE_SIMILARITY(embedding, {vector_sql}) AS score
        FROM tools
        ORDER BY score DESC
        LIMIT %s
    """
    with cursor() as cur:
        cur.execute(statement, (k,))
        rows = cur.fetchall()
    return [ToolMatch(tool=_row_to_record(row[:7]), score=float(row[7])) for row in rows]


def find_match(query: str) -> ToolMatch | None:
    """Return the best registry match for ``query`` — but only if it clears the
    similarity threshold (a genuine cache hit). Otherwise return None.

    This is how the Planner will distinguish a cache hit from a cache miss.
    """
    matches = search_tool(query, k=1)
    if matches and matches[0].score >= config.SIMILARITY_THRESHOLD:
        return matches[0]
    return None
