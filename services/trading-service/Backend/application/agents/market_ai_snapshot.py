"""Read-only adapter for already observed NIFTY market data and strategy governance."""
from .market_analyst_v2 import analyze_derivatives

STRATEGIES = frozenset(("amd", "breakout", "btst", "cbt", "crt_tbs",
                        "mean_reversion", "mtf", "mtfa", "supply_demand"))


def build_snapshot(quote, strategy_rows, *, now=None):
    if not isinstance(quote, dict) or quote.get("symbol") != "NIFTY":
        return {"valid": False, "reason": "NIFTY observations required"}
    fields = ("spot", "future", "call_oi", "put_oi", "call_iv", "put_iv")
    if any(type(quote.get(k)) not in (int, float)
           or not 0 <= quote[k] <= 1e12 for k in fields):
        return {"valid": False, "reason": "invalid observations"}
    if quote["future"] <= 0 or quote["call_oi"] < 1 or quote["spot"] < 1:
        return {"valid": False, "reason": "missing market observations"}
    metrics = analyze_derivatives(symbol="NIFTY", **{k: quote[k] for k in fields},
                                  quote_timestamp=quote.get("quote_timestamp"), now=now)
    if not metrics["valid"]:
        return metrics
    if not isinstance(strategy_rows, list) or len(strategy_rows) > 100:
        return {"valid": False, "reason": "invalid strategy metadata"}
    strategies = {}
    for row in strategy_rows:
        if not isinstance(row, dict) or not isinstance(row.get("name"), str):
            return {"valid": False, "reason": "invalid strategy metadata"}
        name = row["name"]
        if name not in STRATEGIES:
            continue
        enabled, rollout = row.get("enabled"), row.get("rollout_pct")
        if name in strategies or type(enabled) is not bool or type(rollout) is not int or not 0 <= rollout <= 100:
            return {"valid": False, "reason": "invalid strategy metadata"}
        strategies[name] = {"name": name, "enabled": enabled, "rollout_pct": rollout}
    return {"valid": True, "mode": "research_only", "symbol": "NIFTY",
            "quote_timestamp": quote["quote_timestamp"], "observations": {k: quote[k] for k in fields},
            "metrics": metrics, "strategies": list(strategies.values()),
            "order_authorized": False}
