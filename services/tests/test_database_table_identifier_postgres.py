"""PostgreSQL-only regressions for the reflected SQL table-count helper."""
from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from Backend.tools.sql_identifier import count_table_rows

POSTGRES_URL = os.environ.get("QUANTGRID_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not POSTGRES_URL, reason="isolated PostgreSQL URL required")


def test_reflected_table_count_resolves_current_postgres_search_path():
    engine = create_engine(POSTGRES_URL)
    schema = "qg_identifier_" + uuid.uuid4().hex[:12]
    try:
        with engine.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(text(f'SET LOCAL search_path TO "{schema}", public'))
            connection.execute(text(
                "CREATE TABLE orders (id BIGINT PRIMARY KEY, note TEXT NOT NULL)"
            ))
            connection.execute(text(
                "INSERT INTO orders (id, note) VALUES (1, 'a'), (2, 'b'), (3, 'c')"
            ))
            with Session(bind=connection) as db:
                assert count_table_rows(db, "orders") == 3
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    finally:
        engine.dispose()


def test_explicit_schema_disambiguates_same_table_name_across_schemas():
    engine = create_engine(POSTGRES_URL)
    suffix = uuid.uuid4().hex[:12]
    shadow_schema = "qg_shadow_" + suffix
    target_schema = "qg_target_" + suffix
    table_name = "qg_orders_" + suffix
    try:
        with engine.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{shadow_schema}"'))
            connection.execute(text(f'CREATE SCHEMA "{target_schema}"'))
            connection.execute(text(
                f'CREATE TABLE "{shadow_schema}"."{table_name}" (id BIGINT PRIMARY KEY)'
            ))
            connection.execute(text(
                f'CREATE TABLE "{target_schema}"."{table_name}" (id BIGINT PRIMARY KEY)'
            ))
            connection.execute(text(
                f'INSERT INTO "{shadow_schema}"."{table_name}" VALUES (1), (2), (3), (4), (5)'
            ))
            connection.execute(text(
                f'INSERT INTO "{target_schema}"."{table_name}" VALUES (1), (2)'
            ))
            connection.execute(text(
                f'SET LOCAL search_path TO "{shadow_schema}", "{target_schema}", public'
            ))
            with Session(bind=connection) as db:
                assert count_table_rows(db, table_name, schema=target_schema) == 2
                assert count_table_rows(db, table_name, schema=shadow_schema) == 5
            connection.execute(text(f'DROP SCHEMA "{shadow_schema}" CASCADE'))
            connection.execute(text(f'DROP SCHEMA "{target_schema}" CASCADE'))
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "table_name",
    ["", "orders; DROP TABLE orders", 'orders" OR 1=1 --', "1orders", "orders.name"],
)
def test_postgres_table_count_rejects_untrusted_identifiers(table_name):
    engine = create_engine(POSTGRES_URL)
    try:
        with engine.connect() as connection:
            with Session(bind=connection) as db:
                with pytest.raises(ValueError):
                    count_table_rows(db, table_name)
    finally:
        engine.dispose()


@pytest.mark.parametrize("schema", ["", "public; DROP SCHEMA public", "bad.schema"])
def test_postgres_table_count_rejects_untrusted_schema_names(schema):
    engine = create_engine(POSTGRES_URL)
    try:
        with engine.connect() as connection:
            with Session(bind=connection) as db:
                with pytest.raises(ValueError):
                    count_table_rows(db, "orders", schema=schema)
    finally:
        engine.dispose()
