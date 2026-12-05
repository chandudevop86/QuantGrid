"""Internal one-shot monitor; never emit raw data or credentials."""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from watchdog_ai import market_expected
from rag.market_monitor import option_performance
from rag.market_history import read_history


def main():
    alerts = []
    holidays = set(os.getenv("QUANTGRID_NSE_HOLIDAYS", "").split(","))
    if market_expected(datetime.now(timezone.utc), holidays):
        try:
            import psycopg
            with psycopg.connect(os.environ["QUANTGRID_AI_READ_DATABASE_URL"], connect_timeout=4, autocommit=True) as db:
                if not read_history(db)["levels"]["recent"]:
                    alerts.append("candle_history_not_recent")
        except Exception:
            alerts.append("market_history_unavailable")
    try:
        result = option_performance(os.environ["QUANTGRID_OPTION_PAPER_LEDGER"])
        if result["missing_net_pnl"]:
            alerts.append("option_cost_history_incomplete")
    except Exception:
        alerts.append("option_ledger_unavailable")
    print(json.dumps({"healthy": not alerts, "alerts": alerts}))


if __name__ == "__main__":
    main()
