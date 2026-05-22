"""Snowflake connection handling for the tool registry."""

from contextlib import contextmanager
from typing import Iterator

import snowflake.connector

from toolforge import config


def get_connection() -> "snowflake.connector.SnowflakeConnection":
    """Open a new Snowflake connection from the configured credentials."""
    return snowflake.connector.connect(**config.snowflake_params())


@contextmanager
def cursor() -> Iterator["snowflake.connector.cursor.SnowflakeCursor"]:
    """Yield a cursor, commit on success, and always close the connection.

    One connection per call — simple and correct for the registry's modest
    query volume. Connection pooling can be added later if it matters.
    """
    conn = get_connection()
    cur = conn.cursor()
    try:
        yield cur
        conn.commit()
    finally:
        cur.close()
        conn.close()
