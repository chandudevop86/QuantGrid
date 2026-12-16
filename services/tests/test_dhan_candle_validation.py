"""Isolate the market-data provider from broker credentials and app imports."""
import ast
from pathlib import Path

import pandas as pd
import pytest


@pytest.fixture
def clean():
    path = Path(__file__).resolve().parents[1] / "market-data-service/app/providers/dhan_provider.py"
    tree = ast.parse(path.read_text())
    provider = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "DhanProvider")
    method = next(n for n in provider.body if isinstance(n, ast.FunctionDef) and n.name == "_clean_dataframe")
    namespace = {"pd": pd}
    exec(compile(ast.Module(body=[method], type_ignores=[]), str(path), "exec"), namespace)
    return lambda data: namespace["_clean_dataframe"](None, {"data": data})


@pytest.mark.parametrize("field,value", [
    ("open", float("inf")), ("close", 0), ("low", -1),
    ("high", 9), ("low", 12), ("volume", -1), ("volume", float("inf")),
])
def test_invalid_candle_rejected(clean, field, value):
    timestamp = int(pd.Timestamp("2026-12-10 10:00", tz="Asia/Kolkata").timestamp())
    data = dict(timestamp=[timestamp], open=[10], high=[12], low=[9], close=[11], volume=[1])
    data[field] = [value]
    assert clean(data).empty


def test_valid_duplicate_survives_invalid_first_row(clean):
    timestamp = int(pd.Timestamp("2026-12-10 10:00", tz="Asia/Kolkata").timestamp())
    data = dict(timestamp=[timestamp, timestamp], open=[None, 10],
                high=[12, 12], low=[9, 9], close=[11, 11], volume=[1, 1])
    result = clean(data)
    assert len(result) == 1
    assert result.iloc[0]["open"] == 10


@pytest.mark.parametrize("bad_timestamp", ["invalid", None, float("inf"), 10**20])
def test_malformed_timestamp_preserves_valid_row(clean, bad_timestamp):
    timestamp = int(pd.Timestamp("2026-12-10 10:00", tz="Asia/Kolkata").timestamp())
    data = dict(timestamp=[bad_timestamp, timestamp], open=[10, 10],
                high=[12, 12], low=[9, 9], close=[11, 11])
    assert len(clean(data)) == 1


def test_missing_ohlc_column_fails_explicitly(clean):
    timestamp = int(pd.Timestamp("2026-12-10 10:00", tz="Asia/Kolkata").timestamp())
    with pytest.raises(ValueError, match="Incomplete Dhan candle response"):
        clean(dict(timestamp=[timestamp], open=[10], high=[12], low=[9]))
