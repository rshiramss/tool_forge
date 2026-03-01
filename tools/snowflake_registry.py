import os
import warnings

warnings.filterwarnings("ignore", message=r".*doesn't match a supported version!.*")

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
    conn = None
    cs = None
    try:
        conn = get_conn()
        cs = conn.cursor()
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
        return True
    except Exception as exc:
        print(f"[snowflake_registry] save_tool failed: {exc}")
        return False
    finally:
        if cs is not None:
            cs.close()
        if conn is not None:
            conn.close()


def load_tool(name: str):
    conn = None
    cs = None
    try:
        conn = get_conn()
        cs = conn.cursor()
        cs.execute("SELECT code FROM tools WHERE name = %s", (name,))
        row = cs.fetchone()
        return row[0] if row else None
    except Exception as exc:
        print(f"[snowflake_registry] load_tool failed: {exc}")
        return None
    finally:
        if cs is not None:
            cs.close()
        if conn is not None:
            conn.close()


def list_tools():
    conn = None
    cs = None
    try:
        conn = get_conn()
        cs = conn.cursor()
        cs.execute("SELECT name, description FROM tools")
        return cs.fetchall()
    except Exception as exc:
        print(f"[snowflake_registry] list_tools failed: {exc}")
        return []
    finally:
        if cs is not None:
            cs.close()
        if conn is not None:
            conn.close()
