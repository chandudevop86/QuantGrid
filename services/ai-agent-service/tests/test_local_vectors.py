import unittest
from contextlib import nullcontext
from unittest.mock import Mock
from rag.local_vectors import VectorKnowledge, vector_literal, DIM, embed

SOURCE = "docs/StrategyRegistry.md"


class VectorTests(unittest.TestCase):
    def test_validation(self):
        self.assertTrue(vector_literal([0.5] * DIM))
        for value in ([0] * DIM, [float("nan")] * DIM, [True] * DIM, [1]):
            with self.assertRaises(ValueError):
                vector_literal(value)

    def test_reject_sensitive_before_network(self):
        with self.assertRaises(ValueError):
            embed("password: example")

    def test_atomic_replace(self):
        conn = Mock()
        conn.transaction.return_value = nullcontext()
        embedding = Mock(return_value=vector_literal([0.5] * DIM))
        store = VectorKnowledge(conn, embedding)
        store.replace(SOURCE, "breakout strategy")
        self.assertEqual(conn.execute.call_count, 3)
        self.assertEqual(conn.execute.call_args.args[1][0], SOURCE)

    def test_reject_unapproved(self):
        conn = Mock()
        with self.assertRaises(ValueError):
            VectorKnowledge(conn).replace(".env", "example")
        conn.execute.assert_not_called()

    def test_query_parameters_and_sources(self):
        conn = Mock()
        conn.transaction.return_value = nullcontext()
        conn.execute.return_value.fetchall.return_value = [
            (SOURCE, 1, 2, "breakout"), (".env", 1, 1, "private")]
        store = VectorKnowledge(conn, Mock(return_value=vector_literal([0.5] * DIM)))
        self.assertEqual(len(store.retrieve("breakout")), 1)
        self.assertIn("CAST(%s AS vector)", conn.execute.call_args.args[0])
        with self.assertRaises(ValueError):
            store.retrieve("breakout", 100)
