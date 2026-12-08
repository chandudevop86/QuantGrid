from decimal import Decimal
from uuid import uuid4
import pytest
from Backend.application.options.live_verified_recovery import match_order, Rejected


def test_simulated_timeout_recovery_identity():
    correlation = uuid4().hex[:30]
    row = dict(dhanClientId="test-account",correlationId=correlation,securityId="123",quantity=65,
               price=50,transactionType="BUY",exchangeSegment="NSE_FNO",productType="INTRADAY",
               orderType="LIMIT",orderId="simulated-order",orderStatus="PENDING")
    args = dict(account="test-account",correlation=correlation,security="123",quantity=65,price=Decimal("50"))
    # Broker accepted before the transport failed; recovery reads the order list.
    assert match_order({"status":"success","data":[row]},**args)=="simulated-order"
    for rows in ([],[row,row],[dict(row,quantity=130)],[dict(row,dhanClientId="other")],
                 [dict(row,price=51)],[dict(row,transactionType="SELL")]):
        with pytest.raises(Rejected):
            match_order({"status":"success","data":rows},**args)
    with pytest.raises(Rejected):
        match_order({"status":"failure"},**args)


@pytest.mark.parametrize("changes", [
    {"quantity": True},
    {"quantity": "65"},
    {"securityId": "124"},
    {"exchangeSegment": "NSE_EQ"},
    {"productType": "CNC"},
    {"orderType": "MARKET"},
    {"orderStatus": "UNKNOWN"},
    {"orderId": ""},
    {"orderId": " "},
    {"orderId": 123},
    {"orderId": "x" * 129},
    {"correlationId": "unrelated"},
])
def test_recovery_rejects_invalid_broker_identity(changes):
    correlation = uuid4().hex[:30]
    row = dict(dhanClientId="test-account", correlationId=correlation,
               securityId="123", quantity=65, price=50, transactionType="BUY",
               exchangeSegment="NSE_FNO", productType="INTRADAY",
               orderType="LIMIT", orderId="simulated-order", orderStatus="PENDING")
    row.update(changes)
    with pytest.raises(Rejected):
        match_order({"status": "success", "data": [row]},
                    account="test-account", correlation=correlation,
                    security="123", quantity=65, price=Decimal("50"))


def test_recovery_rejects_duplicate_order_id_across_correlations():
    correlation = uuid4().hex[:30]
    row = dict(dhanClientId="test-account", correlationId=correlation,
               securityId="123", quantity=65, price=50, transactionType="BUY",
               exchangeSegment="NSE_FNO", productType="INTRADAY",
               orderType="LIMIT", orderId="simulated-order", orderStatus="PENDING")
    duplicate = dict(row, correlationId=uuid4().hex[:30])
    with pytest.raises(Rejected):
        match_order({"status": "success", "data": [row, duplicate]},
                    account="test-account", correlation=correlation,
                    security="123", quantity=65, price=Decimal("50"))


@pytest.mark.parametrize("response", [
    {"status": "failure"},
    {"status": "success", "data": []},
    {"status": "success", "data": {}},
    {"status": "success", "data": {"createTime": "2026-12-08 10:00:00"}},
    {"status": "success", "data": {"createTime": "invalid"}},
])
def test_cross_day_lookup_rejects_unverified_evidence(response):
    from datetime import date
    from Backend.application.options.live_verified_recovery import historical_correlation_response
    with pytest.raises(Rejected):
        historical_correlation_response(response, date(2026, 12, 7))


def test_cross_day_lookup_preserves_positive_order_evidence():
    from datetime import date
    from Backend.application.options.live_verified_recovery import historical_correlation_response
    row = {"createTime": "2026-12-07 10:00:00", "orderId": "original"}
    assert historical_correlation_response(
        {"status": "success", "data": row}, date(2026, 12, 7)
    ) == {"status": "success", "data": [row]}
