import pytest
from Backend.application.options.historical_trade_evidence import classify_historical_trades


def trade(**changes):
    return dict({"dhanClientId": "account", "orderId": "order",
                 "securityId": "123", "exchangeTradeId": "trade"}, **changes)


def page(*rows):
    return {"status": "success", "data": list(rows)}


@pytest.mark.parametrize("pages,expected", [
    ([page(trade())], "matching_trade_record"),
    ([page()], "no_matching_trade_observed"),
    ([page(trade(orderId="other"))], "no_matching_trade_observed"),
    ([page(trade()), page(trade(exchangeTradeId="second"))], "matching_trade_record"),
    ([page(trade()), page(trade())], "unverified"),
    ([page(trade(dhanClientId="wrong"))], "unverified"),
    ([page(trade(securityId="456"))], "unverified"),
    ([page(trade(exchangeTradeId=""))], "unverified"),
    ([page(None)], "unverified"),
    ([page(trade(exchangeTradeId=None))], "unverified"),
    ([page(trade(exchangeTradeId=123))], "unverified"),
    ([page(trade(exchangeTradeId="   "))], "unverified"),
    ([page(trade()), page(trade(dhanClientId="wrong", exchangeTradeId="second"))], "unverified"),
    ([{"status": "success", "data": None}], "unverified"),
    ([{"status": "successful", "data": [trade()]}], "matching_trade_record"),
    ([page(trade()), {"status": "failure"}], "unverified"),
    ([{"status": "success", "data": {}}], "unverified"),
    ([], "unverified"),
    (None, "unverified"),
    ([page()] * 101, "unverified"),
    ([page(*([None] * 10001))], "unverified"),
])
def test_historical_evidence_never_authorizes_release(pages, expected):
    result = classify_historical_trades(pages=pages, account="account",
                                        order_id="order", security_id="123")
    assert result == {"status": expected, "release_eligible": False}


@pytest.mark.parametrize("field", ["account", "order_id", "security_id"])
def test_missing_identity_fails_closed(field):
    args = dict(pages=[page(trade())], account="account",
                order_id="order", security_id="123")
    args[field] = ""
    assert classify_historical_trades(**args) == {
        "status": "unverified", "release_eligible": False}
