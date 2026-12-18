import copy
import unittest

from scripts.independent_review_contract import GATES, validate_review


class ReviewContractTests(unittest.TestCase):
    def setUp(self):
        self.head, self.base = "a" * 40, "b" * 40
        self.run = dict(head=self.head, base=self.base, pr=244, run_id="review-1",
                        independent=True, read_only=True)
        self.review = dict(self.run, verdict="PASS", findings=[], scope="full patch",
                           test_evidence="four cases", residual_risks="none identified")
        self.gates = {name: dict(head=self.head, conclusion="success") for name in GATES}

    def valid(self):
        return validate_review(self.review, head=self.head, base=self.base, pr=244,
                               trusted_run=self.run, gates=self.gates)

    def test_valid(self):
        self.assertTrue(self.valid())

    def test_review_mismatch(self):
        for key, value in (("head", "c"*40), ("base", "c"*40), ("pr", 243),
                           ("run_id", "other"), ("verdict", "HOLD"),
                           ("findings", ["unresolved"]), ("scope", "")):
            with self.subTest(key=key):
                original = copy.deepcopy(self.review)
                self.review[key] = value
                self.assertFalse(self.valid())
                self.review = original

    def test_provenance(self):
        for key in ("independent", "read_only"):
            self.run[key] = False
            self.assertFalse(self.valid())
            self.run[key] = True

    def test_gate_missing_or_stale(self):
        for name in GATES:
            old = self.gates.pop(name)
            self.assertFalse(self.valid())
            self.gates[name] = dict(old, head="c"*40)
            self.assertFalse(self.valid())
            self.gates[name] = old

    def test_dedicated_contract_gate_explicitly_required(self):
        self.gates.pop("Independent review contract tests", None)
        self.assertFalse(self.valid())
