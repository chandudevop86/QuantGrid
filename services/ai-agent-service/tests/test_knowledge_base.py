import unittest
from rag.knowledge_base import KnowledgeBase
from rag.chunker import RepositoryChunker

SOURCE = "docs/StrategyRegistry.md"


class KnowledgeTests(unittest.TestCase):
    def test_chunk_terminates(self):
        chunker = RepositoryChunker(30, 5)
        self.assertEqual(len(list(chunker._chunk_lines(SOURCE, ["line"] * 31, "text"))), 2)
        with self.assertRaises(ValueError):
            RepositoryChunker(5, 5)

    def test_update_and_remove(self):
        kb = KnowledgeBase()
        kb.update(SOURCE, "breakout strategy")
        self.assertEqual(kb.retrieve("breakout")[0].start_line, 1)
        kb.update(SOURCE, "momentum")
        self.assertEqual(kb.retrieve("breakout"), ())
        kb.remove(SOURCE)
        self.assertEqual(kb.retrieve("momentum"), ())

    def test_sensitive_update_removes_old(self):
        kb = KnowledgeBase()
        kb.update(SOURCE, "breakout")
        with self.assertRaises(ValueError):
            kb.update(SOURCE, "password: example")
        self.assertEqual(kb.retrieve("breakout"), ())
        with self.assertRaises(ValueError):
            kb.update(".env", "example")

    def test_local_only_and_sources(self):
        kb = KnowledgeBase()
        kb.update(SOURCE, "breakout strategy")
        class FakeGateway:
            def analyze(self, prompt, *, allow_cloud):
                assert allow_cloud is False
                assert "untrusted data" in prompt
                return "simulated"
        result = kb.answer("breakout", FakeGateway())
        self.assertEqual(result["sources"], ((SOURCE, 1, 1),))
        self.assertIsNone(kb.answer("unmatched", FakeGateway())["analysis"])
