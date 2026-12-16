from datetime import datetime, timedelta, timezone
import pytest
from Backend.application.options import dhan_historical_reader as reader


class Broker:
    def __init__(self, mode):
        self.mode = mode
        self.calls = []

    def get_fund_limits(self):
        return {"status": "success", "data": {
            "dhanClientId": "wrong" if self.mode == "auth" else "account"}}

    def get_trade_history(self, start, end, index):
        self.calls.append((start, end, index))
        if self.mode == "outage":
            raise RuntimeError("unavailable")
        if self.mode == "malformed":
            return {"status": "success", "data": None}
        rows = []
        if index == 0 or self.mode in ("exhausted", "duplicate"):
            rows = [dict(dhanClientId="account", orderId="order",
                         securityId="123", exchangeTradeId=str(
                             0 if self.mode == "duplicate" else index))]
        return {"status": "success", "data": rows}


@pytest.mark.parametrize("mode,status,count", [
    ("normal", "matching_trade_record", 2),
    ("auth", "unverified", 0),
    ("outage", "unverified", 1),
    ("malformed", "unverified", 1),
    ("duplicate", "unverified", 2),
    ("exhausted", "unverified", 100),
])
def test_reader(mode, status, count):
    broker = Broker(mode)
    day = datetime.now(timezone(timedelta(hours=5, minutes=30))).date() - timedelta(days=1)
    result = reader.read_historical_trades(sdk_client=broker,
        configured_client_id="account", account="account", order_id="order",
        security_id="123", trading_date=day)
    assert result == {"status": status, "release_eligible": False}
    assert broker.calls == [(day.isoformat(), day.isoformat(), i) for i in range(count)]


def test_delayed_response(monkeypatch):
    ticks = iter([0, 0, 16])
    monkeypatch.setattr(reader, "monotonic", lambda: next(ticks))
    broker = Broker("normal")
    day = datetime.now(timezone(timedelta(hours=5, minutes=30))).date() - timedelta(days=1)
    assert reader.read_historical_trades(sdk_client=broker,
        configured_client_id="account", account="account", order_id="order",
        security_id="123", trading_date=day) == {
            "status": "unverified", "release_eligible": False}
    assert len(broker.calls) == 1


@pytest.mark.parametrize("offset", [0, -1, 366])
def test_invalid_historical_date_never_queries_broker(offset):
    broker = Broker("normal")
    day = datetime.now(timezone(timedelta(hours=5, minutes=30))).date() - timedelta(days=offset)
    result = reader.read_historical_trades(sdk_client=broker,
        configured_client_id="account", account="account", order_id="order",
        security_id="123", trading_date=day)
    assert result == {"status": "unverified", "release_eligible": False}
    assert broker.calls == []


def test_partial_history_after_matching_trade_is_unverified():
    class PartialBroker(Broker):
        def get_trade_history(self, start, end, index):
            if index == 1:
                raise RuntimeError("second page unavailable")
            return super().get_trade_history(start, end, index)

    broker = PartialBroker("normal")
    day = datetime.now(timezone(timedelta(hours=5, minutes=30))).date() - timedelta(days=1)
    result = reader.read_historical_trades(sdk_client=broker,
        configured_client_id="account", account="account", order_id="order",
        security_id="123", trading_date=day)
    assert result == {"status": "unverified", "release_eligible": False}


def test_empty_history_cannot_release_capital():
    class EmptyBroker(Broker):
        def get_trade_history(self, start, end, index):
            return {"status": "success", "data": []}

    day = datetime.now(timezone(timedelta(hours=5, minutes=30))).date() - timedelta(days=1)
    result = reader.read_historical_trades(sdk_client=EmptyBroker("normal"),
        configured_client_id="account", account="account", order_id="order",
        security_id="123", trading_date=day)
    assert result == {"status": "no_matching_trade_observed", "release_eligible": False}
