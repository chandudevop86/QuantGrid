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
        self.healthy = {"checks": [{"name": "dhan_authentication", "ok": True}]}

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
        self.assertIn("Recovered: dhan_authentication", json.loads(self.send.call_args.args[0].data)["text"])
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

    def test_partial_recovery_and_changed_reason(self):
        self.notify(self.failure)
        timeout = {"name": "dhan_authentication", "ok": False, "reason": "api_timeout"}
        self.notify({"checks": [timeout]})
        self.assertNotIn("Recovered", json.loads(self.send.call_args.args[0].data)["text"])
        scanner = {"name": "auto_paper_scanner", "ok": False, "reason": "scan_failed"}
        self.notify({"checks": [*self.healthy["checks"], scanner]})
        text = json.loads(self.send.call_args.args[0].data)["text"]
        self.assertIn("Recovered: dhan_authentication", text)
        self.assertIn("auto_paper_scanner: scan_failed", text)

    def test_missing_check_is_not_recovery(self):
        self.notify(self.failure)
        self.notify({"checks": []})
        text = json.loads(self.send.call_args.args[0].data)["text"]
        self.assertNotIn("Recovered", text)
        self.assertIn("No longer reported: dhan_authentication", text)

    def test_new_chat_has_no_prior_incident(self):
        self.notify(self.failure)
        with patch.dict(os.environ, {"QUANTGRID_TELEGRAM_CHAT_ID": "456"}):
            self.assertEqual(self.notify(self.healthy)["reason"], "no_transition")
            self.assertTrue(self.notify(self.failure)["delivered"])
        self.assertEqual(self.send.call_count, 2)

    def test_market_close_is_not_a_successful_scan(self):
        self.notify({"checks": [{"name": "auto_paper_scanner", "ok": False, "reason": "scan_failed"}]})
        self.notify({"checks": [{"name": "auto_paper_scanner", "ok": True, "reason": "outside_market_hours"}]})
        text = json.loads(self.send.call_args.args[0].data)["text"]
        self.assertIn("No longer reported: auto_paper_scanner", text)
        self.assertNotIn("Recovered", text)
