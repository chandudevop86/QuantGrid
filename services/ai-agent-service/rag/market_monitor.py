"""One-shot deterministic monitoring; scheduling is external and opt-in."""
from contextlib import closing
from pathlib import Path
from decimal import Decimal
import math
import sqlite3
from rag.market_history import read_history


def option_performance(path):
    # Never invoke ledger initialization or create a missing database.
    uri = Path(path).resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
        db.execute("PRAGMA query_only=ON")
        rows = db.execute(
            "SELECT e.net_pnl FROM option_paper_exits e "
            "JOIN option_paper_positions p ON p.order_id=e.order_id "
            "WHERE p.execution_mode='paper' ORDER BY e.closed_at DESC,e.order_id DESC LIMIT 500"
        ).fetchall()
    values = []
    missing = 0
    for value, in rows:
        if value is None:
            missing += 1
        elif type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError("invalid option pnl")
        else:
            values.append(Decimal(str(value)))
    return {"closed_sample": len(rows), "missing_net_pnl": missing,
            "known_net_pnl": str(sum(values, Decimal(0))),
            "wins": sum(v > 0 for v in values), "losses": sum(v < 0 for v in values),
            "scope": "latest 500 closed paper options; estimated costs"}


def monitor_once(connection, ledger_path):
    alerts = []
    snapshot = None
    options = None
    try:
        snapshot = read_history(connection)
        if not snapshot["levels"]["recent"]:
            alerts.append("candle_history_not_recent")
    except Exception:
        alerts.append("market_history_unavailable")
    try:
        options = option_performance(ledger_path)
        if options["missing_net_pnl"]:
            alerts.append("option_cost_history_incomplete")
    except Exception:
        alerts.append("option_ledger_unavailable")
    return {"healthy": not alerts, "alerts": alerts, "snapshot": snapshot,
            "option_performance": options, "order_authorized": False}
