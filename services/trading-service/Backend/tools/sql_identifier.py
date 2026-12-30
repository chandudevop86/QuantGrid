from __future__ import annotations

import re

from sqlalchemy import MetaData, Table, func, select
from sqlalchemy.orm import Session


_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def count_table_rows(db: Session, table_name: str, schema: str | None = None) -> int:
    """Count a reflected table using explicit, validated SQLAlchemy identifiers."""
    if not isinstance(table_name, str) or not _IDENTIFIER.fullmatch(table_name):
        raise ValueError(f"Invalid table name: {table_name!r}")
    if schema is not None and (
        not isinstance(schema, str) or not _IDENTIFIER.fullmatch(schema)
    ):
        raise ValueError(f"Invalid schema name: {schema!r}")
    connection = db.connection()
    table = Table(
        table_name,
        MetaData(),
        schema=schema,
        autoload_with=connection,
    )
    return connection.execute(select(func.count()).select_from(table)).scalar_one()
