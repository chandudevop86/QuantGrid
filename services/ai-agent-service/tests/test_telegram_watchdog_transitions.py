import importlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import watchdog_ai


class TelegramTransitionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state = Path(directory.name)
        env = patch.dict(os.environ, {
            "QUANTGRID_TELEGRAM_BOT_TOKEN": "123456:" + "x" * 30,
            "QUANTGRID_TELEGRAM_CHAT_ID": "123",
        })
        env.start()
        self.addCleanup(env.stop)
        mock = patch("urllib.request.build_opener")
        self.opener = mock.start()
        self.addCleanup(mock.stop)
        self.send = self.opener.return_value.open
        self.response = self.send.return_value.__enter__.return_value
        self.response.status = 200
        self.response.read.return_value = b'{"ok":true}'
        self.failure = {"checks": [{"name": "dhan_authentication",
                                    "ok": False, "reason": "token_expired"}]}
        self.healthy = {"checks": []}

    def notify(self, report):
        return watchdog_ai.telegram_status(report, state_dir=self.state)

    def test_broker_failure_restart_and_recovery(self):
        self.assertEqual(self.notify(self.healthy)["reason"], "no_transition")
        self.assertTrue(self.notify(self.failure)["delivered"])
        payload = json.loads(self.send.call_args.args[0].data)
        self.assertIn("dhan_authentication: token_expired", payload["text"])
        importlib.reload(watchdog_ai)
        self.assertEqual(self.notify(self.failure)["reason"], "no_transition")
        self.assertTrue(self.notify(self.healthy)["delivered"])
        self.assertIn("Recovered", json.loads(self.send.call_args.args[0].data)["text"])
        self.assertEqual(self.notify(self.healthy)["reason"], "no_transition")
        self.assertEqual(self.send.call_count, 2)

    def test_transport_failure_preserves_previous_state(self):
        self.assertTrue(self.notify(self.failure)["delivered"])
        path = self.state / "telegram-notification.json"
        previous = path.read_bytes()
        self.send.side_effect = TimeoutError("simulated timeout")
        self.assertEqual(self.notify(self.healthy)["reason"], "delivery_failed")
        self.assertEqual(path.read_bytes(), previous)
        self.send.side_effect = None
        self.assertTrue(self.notify(self.healthy)["delivered"])

    def test_invalid_configuration_never_calls_transport(self):
        with patch.dict(os.environ, {"QUANTGRID_TELEGRAM_BOT_TOKEN": "invalid"}):
            self.assertEqual(self.notify(self.failure)["reason"], "invalid_configuration")
        self.opener.assert_not_called()

    def test_changed_failure_signature_sends_new_alert(self):
        self.assertTrue(self.notify(self.failure)["delivered"])
        report = {"checks": [{"name": "instrument_master", "ok": False,
                              "reason": "invalid_contract"}]}
        self.assertTrue(self.notify(report)["delivered"])
        self.assertEqual(self.notify(report)["reason"], "no_transition")
        self.assertEqual(self.send.call_count, 2)


class DashboardTelegramTests(TelegramTransitionTests):
    def test_daily_and_events_deduplicate(self):
        from datetime import datetime, timezone
        from dashboard_telegram import dashboard_notifications
        event = {"kind": "fix_committed", "pr": 236, "sha": "a" * 40}
        before = datetime(2026, 12, 13, 2, 29, tzinfo=timezone.utc)
        after = datetime(2026, 12, 13, 2, 30, tzinfo=timezone.utc)
        with patch.dict(os.environ, {"QUANTGRID_TELEGRAM_DASHBOARD_ENABLED": "true"}):
            def run(now, events=()):
                return dashboard_notifications(self.healthy, state_dir=self.state, now=now, events=events)
            self.assertEqual(run(before)["delivered"], 0)
            self.assertEqual(run(after, [event, event])["delivered"], 2)
            self.assertEqual(run(after, [event])["delivered"], 0)
            self.assertEqual(run(after.replace(day=14), [event])["delivered"], 1)

    def test_dashboard_failure_retries(self):
        from datetime import datetime, timezone
        from dashboard_telegram import dashboard_notifications
        now = datetime(2026, 12, 13, 3, tzinfo=timezone.utc)
        with patch.dict(os.environ, {"QUANTGRID_TELEGRAM_DASHBOARD_ENABLED": "true"}):
            self.send.side_effect = TimeoutError()
            self.assertEqual(dashboard_notifications(self.healthy, state_dir=self.state, now=now)["reason"], "delivery_failed")
            self.send.side_effect = None
            self.assertEqual(dashboard_notifications(self.healthy, state_dir=self.state, now=now)["delivered"], 1)

    def test_dashboard_disabled(self):
        from dashboard_telegram import dashboard_notifications
        with patch.dict(os.environ, {"QUANTGRID_TELEGRAM_DASHBOARD_ENABLED": "false"}):
            self.assertEqual(dashboard_notifications(self.healthy, state_dir=self.state)["reason"], "disabled")
            self.send.assert_not_called()


class EngineeringDashboardTests(unittest.TestCase):
    def test_exact_head_ci_and_event_transitions(self):
        from engineering_dashboard import collect, events_for
        sha = "a" * 40
        def fetch(path):
            if path.startswith("/pulls"):
                return [{"number": 237, "head": {"sha": sha}}]
            return {"total_count": 3, "workflow_runs": [
                {"name": "CI", "head_sha": sha, "status": "completed", "conclusion": "success"},
                {"name": "CI", "head_sha": sha, "status": "completed", "conclusion": "failure"},
                {"name": "Security", "head_sha": "b" * 40, "status": "completed", "conclusion": "success"},
            ]}
        snapshot = collect(fetch)
        self.assertEqual(snapshot["rows"], [{"pr": 237, "sha": sha, "passed": 1, "failed": 0}])
        self.assertEqual(events_for(snapshot, {})[0]["kind"], "fix_committed")
        self.assertEqual(events_for(snapshot, snapshot), [])

    def test_stale_evidence_is_not_reported_as_current(self):
        from datetime import datetime, timezone, timedelta
        from dashboard_telegram import engineering_summary
        now = datetime.now(timezone.utc)
        data = {"observed_at": (now - timedelta(hours=3)).isoformat(), "rows": []}
        self.assertIn("stale", engineering_summary(data, now))
        data["observed_at"] = now.isoformat()
        data["rows"] = [{"pr": 237, "passed": 4, "failed": 2}]
        self.assertIn("4/6 passed, 2 failed", engineering_summary(data, now))


class V4PublisherTests(unittest.TestCase):
    def test_publish_deduplicates_and_rejects_unstructured_payload(self):
        from publish_v4_event import publish
        from dashboard_telegram import read_engineering_events, _event_message
        event = {"kind": "fix_committed", "pr": 237, "sha": "a" * 40,
                 "run_id": "11111111-2222-3333-4444-555555555555"}
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            self.assertTrue(publish(event, state))
            self.assertFalse(publish(event, state))
            self.assertEqual(read_engineering_events(state), [event])
            self.assertIn("publisher-reported", _event_message(event))
            with self.assertRaises(ValueError):
                publish(dict(event, extra="untrusted"), state)
            self.assertEqual((state / "engineering-events.json").stat().st_mode & 0o777, 0o600)


    def test_invalid_history_preserved(self):
        from publish_v4_event import publish
        event = {"kind": "fix_committed", "pr": 237, "sha": "a" * 40,
                 "run_id": "11111111-2222-3333-4444-555555555555"}
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            path = state / "engineering-events.json"
            for raw in (b'{}', b' ' * 65537):
                path.write_bytes(raw)
                with self.assertRaises(ValueError):
                    publish(event, state)
                self.assertEqual(path.read_bytes(), raw)
            with self.assertRaises(ValueError):
                publish(dict(event, kind=[]), state)

    def test_malformed_event_does_not_break_reader(self):
        from dashboard_telegram import read_engineering_events
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / "engineering-events.json").write_text(json.dumps([{"kind": []}]))
            self.assertEqual(read_engineering_events(state), [])
