"""Tests for the local, non-executing QuantGrid agent task ledger."""
import tempfile
import unittest
from pathlib import Path

from agent_ledger import AgentLedger


class AgentLedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.ledger = AgentLedger(Path(self.temp_dir.name) / "ledger.sqlite3")

    def create(self):
        return self.ledger.create_task(
            task_id="QG-101", project="quantgrid",
            title="Implement agent task ledger", owner="project-owner",
        )

    def test_create_task_and_initial_event(self):
        task = self.create()
        self.assertEqual(task["status"], "planned")
        events = self.ledger.list_events("QG-101")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event_type"], "task_created")

    def test_create_is_idempotent_for_identical_request(self):
        first = self.create()
        second = self.create()
        self.assertEqual(first["task_id"], second["task_id"])
        self.assertEqual(len(self.ledger.list_events("QG-101")), 1)

    def test_duplicate_id_with_different_details_is_rejected(self):
        self.create()
        with self.assertRaises(ValueError):
            self.ledger.create_task(
                task_id="QG-101", project="quantgrid",
                title="Different task", owner="project-owner",
            )

    def test_transition_and_agent_result_are_audited(self):
        self.create()
        self.ledger.transition(
            task_id="QG-101", to_status="running",
            actor="executive", summary="Assigned to engineering",
        )
        result = self.ledger.record_agent_result(
            task_id="QG-101", agent_id="engineering",
            summary="Patch prepared", evidence=["commit:abc123"],
        )
        self.assertEqual(result["outcome"], "reported")
        events = self.ledger.list_events("QG-101")
        self.assertEqual([event["event_type"] for event in events],
                         ["task_created", "status_transition", "agent_result"])
        self.assertEqual(events[-1]["evidence"], ["commit:abc123"])

    def test_pass_requires_evidence(self):
        self.create()
        self.ledger.transition(
            task_id="QG-101", to_status="running",
            actor="executive", summary="Work started",
        )
        with self.assertRaises(ValueError):
            self.ledger.transition(
                task_id="QG-101", to_status="passed",
                actor="assurance", summary="Looks good",
            )
        self.assertEqual(self.ledger.get_task("QG-101")["status"], "running")

    def test_invalid_transition_is_rejected(self):
        self.create()
        with self.assertRaises(ValueError):
            self.ledger.transition(
                task_id="QG-101", to_status="passed",
                actor="assurance", summary="No work performed",
                evidence=["ci:run-123"],
            )

    def test_terminal_passed_task_cannot_be_reopened(self):
        self.create()
        self.ledger.transition(
            task_id="QG-101", to_status="running",
            actor="executive", summary="Work started",
        )
        self.ledger.transition(
            task_id="QG-101", to_status="passed",
            actor="assurance", summary="Verified",
            evidence=["ci:run-123"],
        )
        with self.assertRaises(ValueError):
            self.ledger.transition(
                task_id="QG-101", to_status="running",
                actor="executive", summary="Restart",
            )

    def test_unknown_task_is_not_created_by_result(self):
        with self.assertRaises(KeyError):
            self.ledger.record_agent_result(
                task_id="missing", agent_id="engineering", summary="No task",
            )

    def test_invalid_identifiers_and_evidence_are_rejected(self):
        with self.assertRaises(ValueError):
            self.ledger.create_task(
                task_id="../unsafe", project="quantgrid",
                title="Bad ID", owner="project-owner",
            )
        self.create()
        with self.assertRaises(ValueError):
            self.ledger.record_agent_result(
                task_id="QG-101", agent_id="engineering",
                summary="Bad evidence", evidence=[""],
            )

    def test_task_persists_across_ledger_instances(self):
        self.create()
        reopened = AgentLedger(Path(self.temp_dir.name) / "ledger.sqlite3")
        self.assertEqual(reopened.get_task("QG-101")["status"], "planned")

    def test_owner_approval_state_cannot_be_self_cleared(self):
        self.create()
        task = self.ledger.transition(
            task_id="QG-101", to_status="needs_owner_approval",
            actor="executive", summary="Deployment approval requested",
        )
        self.assertEqual(task["status"], "needs_owner_approval")
        with self.assertRaises(ValueError):
            self.ledger.transition(
                task_id="QG-101", to_status="running",
                actor="executive", summary="Attempt to self-clear approval",
            )
        self.assertEqual(self.ledger.get_task("QG-101")["status"],
                         "needs_owner_approval")
        self.assertEqual(len(self.ledger.list_events("QG-101")), 2)


if __name__ == "__main__":
    unittest.main()
