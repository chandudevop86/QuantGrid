"""Offline gateway regression tests."""
import json
import unittest
from unittest.mock import patch
from models.gateway import Gateway, GatewayUnavailable


def valid(model, prompt):
    return json.dumps({"answer": "analysis", "limitations": ["simulated"]})


def fail(model, prompt):
    raise TimeoutError("private provider detail")


class GatewayTests(unittest.TestCase):
    def test_local_default(self):
        with patch.dict("os.environ", {}, clear=True):
            result = Gateway(local=valid, cloud=fail).analyze("question")
            self.assertEqual(result.provider, "ollama")

    def test_cloud_requires_both_permissions(self):
        for env, consent in [({}, True), ({"QUANTGRID_LLM_ALLOW_CLOUD": "true"}, False)]:
            with patch.dict("os.environ", env, clear=True):
                with self.assertRaises(GatewayUnavailable):
                    Gateway(local=fail, cloud=valid).analyze("question", allow_cloud=consent)

    def test_explicit_fallback(self):
        env = {"QUANTGRID_LLM_ALLOW_CLOUD": "true", "QUANTGRID_OPENAI_MODEL": "mock-model"}
        with patch.dict("os.environ", env, clear=True):
            result = Gateway(local=fail, cloud=valid).analyze("question", allow_cloud=True)
            self.assertEqual(result.provider, "openai")

    def test_reject_invalid_schema(self):
        with self.assertRaises(GatewayUnavailable):
            Gateway(local=lambda *_: '{"answer":"x","execute":true}').analyze("question")

    def test_sanitized_error(self):
        with self.assertRaisesRegex(GatewayUnavailable, "^no valid analysis available$"):
            Gateway(local=fail).analyze("question")

    def test_input_bound(self):
        with self.assertRaises(ValueError):
            Gateway(local=valid).analyze("x" * 24001)

    def test_legacy_never_cloud(self):
        with patch.dict("os.environ", {"QUANTGRID_LLM_ALLOW_CLOUD": "true",
                                       "QUANTGRID_OPENAI_MODEL": "mock-model"}, clear=True):
            with self.assertRaises(GatewayUnavailable):
                Gateway(local=fail, cloud=valid).generate("repository source")


if __name__ == "__main__":
    unittest.main()
