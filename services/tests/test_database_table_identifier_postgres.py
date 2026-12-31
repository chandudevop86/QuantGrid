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


def test_explicit_public_schema_avoids_search_path_shadowing():
    engine = create_engine(POSTGRES_URL)
    schema = "qg_shadow_" + uuid.uuid4().hex[:12]
    table_name = "orders_" + uuid.uuid4().hex[:12]
    try:
        with engine.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(text(
                f'CREATE TABLE public."{table_name}" (id BIGINT PRIMARY KEY)'
            ))
            connection.execute(text(
                f'INSERT INTO public."{table_name}" (id) VALUES (1), (2), (3)'
            ))
            connection.execute(text(
                f'CREATE TABLE "{schema}"."{table_name}" (id BIGINT PRIMARY KEY)'
            ))
            connection.execute(text(
                f'INSERT INTO "{schema}"."{table_name}" (id) VALUES (1)'
            ))
            connection.execute(text(f'SET LOCAL search_path TO "{schema}", public'))
            with Session(bind=connection) as db:
                assert count_table_rows(db, table_name) == 1
                assert count_table_rows(db, table_name, schema="public") == 3
            connection.execute(text(f'DROP TABLE public."{table_name}"'))
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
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
