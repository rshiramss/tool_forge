import os

import snowflake.connector


def get_conn():
    return snowflake.connector.connect(
        user=os.getenv("SNOWFLAKE_USER"),
        password=os.getenv("SNOWFLAKE_PASSWORD"),
        account=os.getenv("SNOWFLAKE_ACCOUNT"),
        database=os.getenv("SNOWFLAKE_DATABASE"),
        schema=os.getenv("SNOWFLAKE_SCHEMA"),
        warehouse=os.getenv("SNOWFLAKE_WAREHOUSE"),
    )


def save_tool(name: str, description: str, code: str):
    conn = get_conn()
    cs = conn.cursor()
    try:
        cs.execute(
            """
            MERGE INTO tools t USING (SELECT %s AS name) s
            ON t.name = s.name
            WHEN MATCHED THEN UPDATE SET code = %s, description = %s, usage_count = usage_count + 1
            WHEN NOT MATCHED THEN INSERT (name, description, code, usage_count)
            VALUES (%s, %s, %s, 0)
            """,
            (name, code, description, name, description, code),
        )
        conn.commit()
    finally:
        cs.close()
        conn.close()


def load_tool(name: str):
    conn = get_conn()
    cs = conn.cursor()
    try:
        cs.execute("SELECT code FROM tools WHERE name = %s", (name,))
        row = cs.fetchone()
        return row[0] if row else None
    finally:
        cs.close()
        conn.close()


def list_tools():
    conn = get_conn()
    cs = conn.cursor()
    try:
        cs.execute("SELECT name, description FROM tools")
        return cs.fetchall()
    finally:
        cs.close()
        conn.close()
