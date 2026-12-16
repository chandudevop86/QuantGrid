import os
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone
from unittest.mock import patch, MagicMock
from watchdog_ai import market_expected, telegram_status


class WatchdogTests(unittest.TestCase):
    def test_session(self):
        now = datetime(2026, 12, 3, 5, tzinfo=timezone.utc)
        self.assertTrue(market_expected(now, set()))
        self.assertFalse(market_expected(now, {"2026-12-03"}))
        self.assertFalse(market_expected(now.replace(hour=15), set()))

    def test_delivery_dedup_recovery(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            "QUANTGRID_TELEGRAM_BOT_TOKEN": "123456:" + "a"*30,
            "QUANTGRID_TELEGRAM_CHAT_ID": "123"
        }), patch("urllib.request.build_opener") as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = b'{"ok":true}'
            state = Path(directory)
            report = {"checks": [{"name":"ai_monitor","ok":False}]}
            self.assertTrue(telegram_status(report,state_dir=state)["delivered"])
            self.assertFalse(telegram_status(report,state_dir=state)["delivered"])
            self.assertTrue(telegram_status({"checks":[]},state_dir=state)["delivered"])
            self.assertEqual(opener.call_count,2)

    def test_failed_delivery_retries(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            "QUANTGRID_TELEGRAM_BOT_TOKEN": "123456:" + "b"*30,
            "QUANTGRID_TELEGRAM_CHAT_ID": "123"
        }), patch("urllib.request.build_opener") as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.status = 200
            response.read.side_effect = [b'{"ok":false}', b'{"ok":true}']
            state = Path(directory)
            report = {"checks": [{"name":"ai_monitor","ok":False}]}
            self.assertFalse(telegram_status(report,state_dir=state)["delivered"])
            self.assertFalse((state / "telegram-notification.json").exists())
            self.assertTrue(telegram_status(report,state_dir=state)["delivered"])
