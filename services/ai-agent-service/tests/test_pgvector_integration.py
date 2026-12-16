"""Real database tests, synthetic embeddings and no external inference."""
import os
import unittest
from pathlib import Path
import psycopg
from rag.local_vectors import VectorKnowledge, vector_literal, DIM

SOURCE = "docs/StrategyRegistry.md"
OTHER = "docs/MarketRegime.md"


def embedding(text, *, query=False):
    values = [0.0] * DIM
    values[0 if "breakout" in text else 1] = 1.0
    return vector_literal(values)


class Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = psycopg.connect(os.environ["AI_TEST_DATABASE_URL"], autocommit=True)
        if cls.conn.info.dbname != "quantgrid_ai_test":
            cls.conn.close()
            raise RuntimeError("isolated test database required")
        cls.conn.execute(Path("rag/schema_local_vectors.sql").read_text())
        cls.conn.execute("CREATE ROLE ai_test_runtime NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE")
        cls.conn.execute("GRANT USAGE ON SCHEMA quantgrid_ai TO ai_test_runtime")
        cls.conn.execute("GRANT SELECT, INSERT, DELETE ON quantgrid_ai.documents TO ai_test_runtime")
        cls.conn.execute("CREATE TABLE public.trading_probe (id int)")
        cls.conn.execute("SET ROLE ai_test_runtime")

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def setUp(self):
        self.store = VectorKnowledge(self.conn, embedding)
        self.store.remove(SOURCE)
        self.store.remove(OTHER)

    def test_rank_replace_remove(self):
        self.store.replace(SOURCE, "breakout")
        self.store.replace(OTHER, "momentum")
        self.assertEqual(self.store.retrieve("breakout", 1)[0].source, SOURCE)
        self.store.replace(SOURCE, "breakout revised")
        self.assertEqual(self.store.retrieve("breakout", 1)[0].text, "breakout revised")
        self.store.remove(SOURCE)
        self.assertEqual(self.store.retrieve("breakout", 1)[0].source, OTHER)

    def test_permissions(self):
        for statement in ("SELECT * FROM public.trading_probe",
                          "TRUNCATE quantgrid_ai.documents",
                          "UPDATE quantgrid_ai.documents SET content='x'",
                          "CREATE TABLE quantgrid_ai.forbidden (id int)",
                          "DROP TABLE quantgrid_ai.documents"):
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                with self.conn.transaction():
                    self.conn.execute(statement)

    def test_gateway_local_only(self):
        self.store.replace(SOURCE, "breakout")
        class FakeGateway:
            def analyze(self, prompt, *, allow_cloud):
                assert allow_cloud is False
                assert "untrusted data" in prompt
                return "simulated"
        result = self.store.answer("breakout", FakeGateway())
        self.assertEqual(result["sources"], ((SOURCE, 1, 1),))

    def test_rollback(self):
        self.store.replace(SOURCE, "breakout")
        bad = VectorKnowledge(self.conn, lambda text: "[1,2]")
        with self.assertRaises(psycopg.Error):
            bad.replace(SOURCE, "replacement")
        self.assertEqual(self.store.retrieve("breakout", 1)[0].text, "breakout")
