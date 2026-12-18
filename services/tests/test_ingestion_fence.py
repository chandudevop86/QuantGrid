"""Offline tests of a production-like fence and independent readers (no credentials or orders)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from Backend.application import ingestion_fence as fence


class FakeRedis:
    def __init__(self):
        self.records = {}
        self.fail_writes = False

    def set_json(self, key, record, *, ttl_seconds):
        if self.fail_writes:
            return False
        self.records[key] = dict(record)
        return True

    def get_json(self, key):
        return self.records.get(key)


class IngestionFenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.redis = FakeRedis()
        self.key = fence.redis_key("NIFTY", "1m")
        self.first = "a" * 32
        self.second = "b" * 32

    def publish(self, healthy, attempt):
        return fence.publish_fenced_outcome(
            self.directory, self.redis, "NIFTY", "1m", healthy, attempt,
        )

    def read(self):
        return fence.read_fenced_outcome(self.directory, self.redis, "NIFTY", "1m")

    def seed_success(self):
        self.assertTrue(self.publish(False, self.first))
        self.assertTrue(self.publish(True, self.first))
        self.assertTrue(self.read()["healthy"])

    def test_previous_redis_success_is_blocked_after_invalidation_write_failure(self):
        self.seed_success()
        old = dict(self.redis.records[self.key])
        self.redis.fail_writes = True
        self.assertFalse(self.publish(False, self.second))
        self.assertEqual(self.redis.records[self.key], old)
        self.assertIs(self.read()["healthy"], False)

        # A separate process sees the *same stale Redis success*. It must
        # still refuse readiness using the shared durable fence, not a
        # process-local failure flag.
        code = """
import json, sys
from pathlib import Path
from types import SimpleNamespace
from Backend.application.ingestion_fence import read_fenced_outcome
cached = json.loads(sys.argv[2])
reader = SimpleNamespace(get_json=lambda key: cached[key])
outcome = read_fenced_outcome(Path(sys.argv[1]), reader, 'NIFTY', '1m')
assert outcome is not None and outcome['healthy'] is False
"""
        subprocess.run(
            [sys.executable, "-c", code, str(self.directory),
             json.dumps(self.redis.records)], env=os.environ.copy(), check=True, timeout=15,
        )
        self.redis.fail_writes = False
        self.assertTrue(self.publish(False, self.second))
        self.assertTrue(self.publish(True, self.second))
        self.assertTrue(self.read()["healthy"])

    def test_failed_success_publication_leaves_fence_closed(self):
        self.seed_success()
        self.assertTrue(self.publish(False, self.second))
        self.redis.fail_writes = True
        self.assertFalse(self.publish(True, self.second))
        self.assertIs(self.read()["healthy"], False)

    def test_superseded_attempt_cannot_publish_success(self):
        self.assertTrue(self.publish(False, self.first))
        self.assertTrue(self.publish(False, self.second))
        self.assertFalse(self.publish(True, self.first))
        self.assertIs(self.read()["healthy"], False)
        self.assertTrue(self.publish(True, self.second))
        self.assertEqual(self.read()["attempt_id"], self.second)

    def test_mismatched_redis_generation_and_expired_fence_fail_closed(self):
        with patch.object(fence, "time", return_value=1000.0):
            self.seed_success()
            record = dict(self.redis.records[self.key])
            self.redis.records[self.key]["attempt_id"] = self.second
            self.assertIsNone(self.read())
            self.redis.records[self.key] = record
        with patch.object(fence, "time", return_value=1121.0):
            self.assertIsNone(self.read())

    def test_disk_write_failure_refuses_previous_success_if_redis_can_invalidate(self):
        self.seed_success()
        with patch.object(fence, "_write_marker", side_effect=OSError("simulated disk failure")):
            self.assertFalse(self.publish(False, self.second))
        self.assertIsNone(self.read())
        self.assertIs(self.redis.records[self.key]["healthy"], False)

    def test_missing_or_unsafe_marker_refused(self):
        self.seed_success()
        marker = next(self.directory.glob("*.json"))
        marker.chmod(0o644)
        self.assertIsNone(self.read())
        marker.unlink()
        self.assertIsNone(self.read())

    def test_production_requires_fence_without_optional_configuration(self):
        with patch.dict(os.environ, {"QUANTGRID_ENV": "production"}, clear=True):
            self.assertEqual(fence.fence_directory(), Path("/var/lib/quantgrid/ingestion-fence"))
        with patch.dict(os.environ, {"QUANTGRID_ENV": "test"}, clear=True):
            self.assertIsNone(fence.fence_directory())

    def test_reader_does_not_use_healthy_marker_during_publication(self):
        self.seed_success()
        with fence._locked_marker(self.directory, self.key, write=True):
            self.assertIsNone(self.read())


if __name__ == "__main__":
    unittest.main()
