import os
import unittest
from datetime import datetime, timezone, timedelta
import psycopg
from rag.market_history import read_history


class DatabaseTests(unittest.TestCase):
    def test_real_reader(self):
        with psycopg.connect(os.environ["AI_TEST_DATABASE_URL"], autocommit=True) as db:
            if db.info.dbname != "quantgrid_ai_test":
                raise RuntimeError("isolated database required")
            db.execute("CREATE TABLE public.market_candles(symbol text, interval text, timestamp timestamptz, open float8, high float8, low float8, close float8)")
            db.execute("CREATE TABLE public.signal_evaluation_events(id int, symbol text, strategy text, side text, status text, evaluated_at timestamptz)")
            db.execute("CREATE TABLE public.paper_trades(id int, symbol text, status text, pnl float8, created_at timestamptz)")
            now = datetime.now(timezone.utc).replace(second=0,microsecond=0)
            for i in range(20):
                db.execute("INSERT INTO public.market_candles VALUES('NIFTY','1m',%s,100,105,95,101)", (now-timedelta(minutes=20-i),))
            db.execute("INSERT INTO public.signal_evaluation_events VALUES(1,'NIFTY','breakout','BUY','ACTIVE',%s)", (now,))
            db.execute("INSERT INTO public.paper_trades VALUES(1,'NIFTY','closed',50,%s)", (now,))
            db.execute("CREATE ROLE ai_history_reader NOLOGIN")
            db.execute("GRANT SELECT ON public.market_candles,public.signal_evaluation_events,public.paper_trades TO ai_history_reader")
            db.execute("SET ROLE ai_history_reader")
            result = read_history(db)
            self.assertEqual(result["levels"]["bars"],20)
            self.assertEqual(result["paper_sample"]["recorded_pnl"],"50.0")
            self.assertEqual(result["signal_evaluation_counts"][0]["count"],1)
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                db.execute("DELETE FROM public.paper_trades")
