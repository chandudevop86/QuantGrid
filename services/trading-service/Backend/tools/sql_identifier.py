from __future__ import annotations

import re

from sqlalchemy import MetaData, Table, func, select
from sqlalchemy.orm import Session


_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\\Z")


def count_table_rows(db: Session, table_name: str) -> int:
    """Count a reflected table using SQLAlchemy identifiers, never SQL interpolation."""
    if not isinstance(table_name, str) or not _IDENTIFIER.fullmatch(table_name):
        raise ValueError(f"Invalid table name: {table_name!r}")
    connection = db.connection()
    # PostgreSQL callers enumerate public tables. Pin reflection to that schema
    # so an earlier search_path entry cannot shadow a same-named public table.
    schema = "public" if connection.dialect.name == "postgresql" else None
    table = Table(table_name, MetaData(), schema=schema, autoload_with=connection)
    return connection.execute(select(func.count()).select_from(table)).scalar_one()
