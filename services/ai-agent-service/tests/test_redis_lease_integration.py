"""Integration tests against dedicated CI Redis only."""
import importlib.util
import multiprocessing as mp
import os
from pathlib import Path
import time
import unittest
from unittest.mock import patch

import redis
from fastapi import HTTPException

spec = importlib.util.spec_from_file_location("lease_module", Path(__file__).resolve().parents[2] / "trading-service/Backend/presentation/api/ai_inference_lease.py")
lease = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lease)
KEY = "quantgrid:ai:inference:v1"
URL = "redis://127.0.0.1:6379/15"


def contender(queue, release):
    try:
        with lease.inference_lease():
            queue.put(200)
            release.wait(15)
    except HTTPException as exc:
        queue.put(exc.status_code)


@unittest.skipUnless(os.getenv("QUANTGRID_AI_ISOLATED_REDIS_TEST") == "true", "isolated CI Redis required")
class LeaseIntegration(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"QUANTGRID_AI_RATE_REDIS_URL": URL})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.client = redis.Redis.from_url(URL)
        self.client.delete(KEY)
        self.addCleanup(self.client.close)
        self.addCleanup(self.client.delete, KEY)

    def test_process_contention(self):
        ctx = mp.get_context("spawn")
        queue, release = ctx.Queue(), ctx.Event()
        workers = [ctx.Process(target=contender, args=(queue, release)) for _ in range(5)]
        try:
            for worker in workers:
                worker.start()
            results = [queue.get(timeout=20) for _ in workers]
            self.assertEqual(sorted(results), [200,429,429,429,429])
        finally:
            release.set()
            for worker in workers:
                worker.join(5)
                if worker.is_alive():
                    worker.terminate()
                    worker.join(5)
        self.assertFalse(self.client.exists(KEY))

    def test_expired_owner_cannot_release_successor(self):
        with self.assertRaises(HTTPException) as lost, lease.inference_lease():
            self.client.pexpire(KEY, 50)
            deadline = time.monotonic() + 3
            while self.client.exists(KEY) and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertFalse(self.client.exists(KEY))
            successor = lease.inference_lease()
            successor.__enter__()
            replacement = self.client.get(KEY)
        try:
            self.assertEqual(lost.exception.status_code,503)
            self.assertIsNotNone(replacement)
            self.assertEqual(self.client.get(KEY), replacement)
        finally:
            successor.__exit__(None,None,None)
        self.assertFalse(self.client.exists(KEY))

    def test_unavailable_redis(self):
        with patch.dict(os.environ, {"QUANTGRID_AI_RATE_REDIS_URL":"redis://127.0.0.1:1/15"}):
            with self.assertRaises(HTTPException) as error:
                with lease.inference_lease():
                    self.fail("guard bypassed")
            self.assertEqual(error.exception.status_code,503)

    def test_lost_lease_discards_result(self):
        with self.assertRaises(HTTPException) as error:
            with lease.inference_lease():
                # Simulate loss of volatile lock state without touching other keys.
                self.client.delete(KEY)
        self.assertEqual(error.exception.status_code,503)
