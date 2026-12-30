from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
import pytest

from Backend.tools.sql_identifier import count_table_rows


def test_reflected_table_count_uses_safe_identifier_and_returns_count():
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE orders (id INTEGER PRIMARY KEY)"))
        connection.execute(text("INSERT INTO orders (id) VALUES (1), (2), (3)"))

    with Session(engine) as db:
        assert count_table_rows(db, "orders") == 3


@pytest.mark.parametrize(
    "table_name",
    ["", "orders; DROP TABLE orders", 'orders" OR 1=1 --', "1orders", "orders.name"],
)
def test_reflected_table_count_rejects_non_identifier_input(table_name):
    engine = create_engine("sqlite:///:memory:")
    with Session(engine) as db:
        with pytest.raises(ValueError):
            count_table_rows(db, table_name)
