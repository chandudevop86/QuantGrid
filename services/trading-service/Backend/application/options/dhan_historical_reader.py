"""Diagnostic only; SDK schema and page numbering require deployment validation."""
from datetime import date, datetime, timedelta, timezone
from time import monotonic
from .dhan_account_identity import verify_dhan_account_identity
from .historical_trade_evidence import classify_historical_trades


def read_historical_trades(*, sdk_client, configured_client_id, account,
                           order_id, security_id, trading_date):
    failure = {"status": "unverified", "release_eligible": False}
    today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    if type(trading_date) is not date or not 1 <= (today - trading_date).days <= 365:
        return failure
    started = monotonic()
    pages = []
    try:
        if verify_dhan_account_identity(sdk_client=sdk_client,
                configured_client_id=configured_client_id) != account:
            return failure
        for index in range(100):
            if monotonic() - started > 15:
                return failure
            page = sdk_client.get_trade_history(trading_date.isoformat(),
                                                trading_date.isoformat(), index)
            if monotonic() - started > 15:
                return failure
            pages.append(page)
            result = classify_historical_trades(pages=pages, account=account,
                        order_id=order_id, security_id=security_id)
            if result["status"] == "unverified":
                return failure
            if not page["data"]:
                return result
    except Exception:
        return failure
    return failure
