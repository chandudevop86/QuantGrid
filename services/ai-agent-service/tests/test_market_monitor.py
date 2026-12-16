import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from datetime import datetime, timezone, timedelta
from rag.market_monitor import option_performance, monitor_once
from rag.market_history import summarize


class MonitorTests(unittest.TestCase):
    def test_ledger(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ledger.db"
            with sqlite3.connect(path) as db:
                db.executescript("""
                    CREATE TABLE option_paper_positions(order_id INTEGER PRIMARY KEY, execution_mode TEXT);
                    CREATE TABLE option_paper_exits(order_id INTEGER PRIMARY KEY, net_pnl REAL, closed_at TEXT);
                    INSERT INTO option_paper_positions VALUES(1,'paper'),(2,'paper'),(3,'live');
                    INSERT INTO option_paper_exits VALUES(1,25,'2026-01-01'),(2,NULL,'2026-01-01'),(3,100,'2026-01-01');
                """)
            before = path.read_bytes()
            result = option_performance(path)
            self.assertEqual(result["known_net_pnl"], "25.0")
            self.assertEqual(result["missing_net_pnl"], 1)
            self.assertEqual(path.read_bytes(), before)

    def test_missing_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing.db"
            conn = Mock()
            conn.transaction.side_effect = RuntimeError()
            result = monitor_once(conn, path)
            self.assertFalse(result["healthy"])
            self.assertFalse(result["order_authorized"])
            self.assertFalse(path.exists())

    def test_pivots_and_gap(self):
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        bars = [(now-timedelta(minutes=20-i),100.,110. if i==8 else 105.,
                 90. if i==10 else 95.,100.) for i in range(20)]
        levels = summarize(bars, [], [], now=now)["levels"]
        self.assertEqual(levels["pivot_support"],90)
        self.assertEqual(levels["pivot_resistance"],110)
        with self.assertRaises(ValueError):
            summarize(bars[:10]+bars[11:], [], [], now=now)
