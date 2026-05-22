"""Read-only inspection of the ToolForge Snowflake registry.

Connects with the credentials in .env and reports:
  * whether the `tools` table exists
  * each column and its type
  * the embedding column's VECTOR dimension
  * that VECTOR_COSINE_SIMILARITY works

Makes no changes. Run:  python scripts/check_snowflake.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import snowflake.connector

from toolforge import config

config.validate("snowflake")

conn = snowflake.connector.connect(
    user=config.require("SNOWFLAKE_USER"),
    password=config.require("SNOWFLAKE_PASSWORD"),
    account=config.require("SNOWFLAKE_ACCOUNT"),
    warehouse=config.require("SNOWFLAKE_WAREHOUSE"),
    database=config.require("SNOWFLAKE_DATABASE"),
    schema=config.require("SNOWFLAKE_SCHEMA"),
)

try:
    cur = conn.cursor()

    print(f"Connected: {config.require('SNOWFLAKE_DATABASE')}."
          f"{config.require('SNOWFLAKE_SCHEMA')}\n")

    print("-- tables in schema --")
    cur.execute("SHOW TABLES")
    tables = [row[1] for row in cur.fetchall()]
    print(tables or "(none)")
    print()

    if "TOOLS" not in [t.upper() for t in tables]:
        print("RESULT: no `tools` table in this database/schema.")
        sys.exit(0)

    print("-- columns of `tools` --")
    cur.execute("DESCRIBE TABLE tools")
    embedding_type = None
    for row in cur.fetchall():
        name, col_type = row[0], row[1]
        print(f"  {name:14} {col_type}")
        if name.upper() == "EMBEDDING":
            embedding_type = col_type
    print()

    if embedding_type:
        print(f"RESULT: embedding column type = {embedding_type}")
    else:
        print("RESULT: no `embedding` column found.")

    print()
    cur.execute(
        "SELECT VECTOR_COSINE_SIMILARITY("
        "[1,2,3]::VECTOR(FLOAT,3), [1,2,3]::VECTOR(FLOAT,3))"
    )
    print(f"VECTOR_COSINE_SIMILARITY self-check = {cur.fetchone()[0]} (expect 1)")

    cur.execute("SELECT COUNT(*) FROM tools")
    print(f"rows currently in `tools` = {cur.fetchone()[0]}")
finally:
    conn.close()
