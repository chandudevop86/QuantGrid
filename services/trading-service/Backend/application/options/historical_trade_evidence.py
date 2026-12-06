"""Read-only historical trade evidence classification. Never authorizes release."""

def classify_historical_trades(*, pages, account, order_id, security_id):
    """Classify supplied SDK pages conservatively; no completeness claim."""
    result = {"status": "unverified", "release_eligible": False}
    if not all(isinstance(v, str) and v.strip() for v in (account, order_id, security_id)):
        return result
    if not isinstance(pages, list) or not 1 <= len(pages) <= 100:
        return result
    seen = set()
    matched = False
    for page in pages:
        if not isinstance(page, dict) or page.get("status") not in ("success", "successful"):
            return result
        rows = page.get("data")
        if not isinstance(rows, list) or len(rows) > 10000:
            return result
        for row in rows:
            if not isinstance(row, dict) or row.get("dhanClientId") != account:
                return result
            trade_id = row.get("exchangeTradeId")
            if not isinstance(trade_id, str) or not trade_id.strip() or trade_id in seen:
                return result
            seen.add(trade_id)
            if row.get("orderId") == order_id:
                if row.get("securityId") != security_id:
                    return result
                matched = True
    return {"status": "matching_trade_record" if matched else "no_matching_trade_observed",
            "release_eligible": False}
