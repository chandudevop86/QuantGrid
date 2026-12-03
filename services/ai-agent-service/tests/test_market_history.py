import unittest
from datetime import datetime, timezone, timedelta
from contextlib import nullcontext
from unittest.mock import Mock
from rag.market_history import summarize, explain_history


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        self.candles = [(self.now - timedelta(minutes=20-i), 100., 105., 95., 101.)
                        for i in range(20)]

    def test_metrics(self):
        result = summarize(self.candles, [("breakout", "BUY", "ACTIVE")],
                           [(100.,), (-50.,), (0.,)], now=self.now)
        self.assertEqual(result["levels"]["support_candidate"], 95)
        self.assertEqual(result["levels"]["resistance_candidate"], 105)
        self.assertEqual(result["paper_sample"]["recorded_pnl"], "50.0")
        self.assertEqual(result["paper_sample"]["win_rate_pct"], 33.33)
        self.assertFalse(result["order_authorized"])

    def test_invalid(self):
        with self.assertRaises(ValueError):
            summarize(self.candles[:-1], [], [], now=self.now)
        with self.assertRaises(ValueError):
            summarize(self.candles, [], [(float("nan"),)], now=self.now)
        with self.assertRaises(ValueError):
            summarize(self.candles[::-1], [], [], now=self.now)

    def test_reader_and_local_gateway(self):
        conn = Mock()
        conn.transaction.return_value = nullcontext()
        conn.execute.side_effect = [None, None, Mock(fetchall=lambda: self.candles[::-1]),
                                    Mock(fetchall=lambda: []), Mock(fetchall=lambda: [])]
        gateway = Mock()
        result = explain_history(conn, gateway)
        self.assertFalse(result["order_authorized"])
        self.assertFalse(gateway.analyze.call_args.kwargs["allow_cloud"])
        self.assertEqual(conn.execute.call_args_list[0].args[0], "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
