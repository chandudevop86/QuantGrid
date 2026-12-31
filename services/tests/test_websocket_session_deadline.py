"""Deterministic authorization deadline tests without a real broker or server."""
import asyncio
import unittest
from Backend.presentation.api.websocket_session import run_authenticated_websocket_loop


class Revoked(Exception):
    pass


class WebSocketSessionDeadlineTests(unittest.IsolatedAsyncioTestCase):
    async def test_continuous_frames_do_not_postpone_revocation(self):
        now = 0.0
        checks = []
        frames = 0
        async def receive():
            nonlocal now, frames
            now += 0.5
            frames += 1
            if frames > 20:
                self.fail("session check starved by continuous inbound frames")
        async def verify_session():
            checks.append(now)
            # A reset happened after the first three frames.
            if frames >= 3:
                raise Revoked
        async def publish():
            self.fail("continuous receive must not be treated as an idle timeout")
        with self.assertRaises(Revoked):
            await run_authenticated_websocket_loop(
                receive=receive, verify_token=lambda: None,
                verify_session=verify_session, connected=lambda: True,
                publish_dashboard=publish, clock=lambda: now,
            )
        self.assertEqual(checks, [5.0])
        self.assertEqual(frames, 10)

    async def test_valid_continuous_session_rechecks_at_each_deadline(self):
        now = 0.0
        checks = []

        async def receive():
            nonlocal now
            now += 0.5

        async def verify_session():
            checks.append(now)

        async def publish():
            self.fail("continuous frames are not idle")

        await run_authenticated_websocket_loop(
            receive=receive, verify_token=lambda: None,
            verify_session=verify_session, connected=lambda: now < 11,
            publish_dashboard=publish, clock=lambda: now,
        )
        self.assertEqual(checks, [5.0, 10.0])

    async def test_token_expiry_still_checked_on_each_frame(self):
        frames = 0
        async def receive():
            nonlocal frames
            frames += 1
        def verify_token():
            if frames >= 2:
                raise Revoked
        async def unexpected():
            self.fail("DB deadline should not have been reached")
        with self.assertRaises(Revoked):
            await run_authenticated_websocket_loop(
                receive=receive, verify_token=verify_token,
                verify_session=unexpected, connected=lambda: True,
                publish_dashboard=unexpected, clock=lambda: 0.0,
            )
        self.assertEqual(frames, 2)

    async def test_idle_revalidation_precedes_dashboard_delivery(self):
        events = []
        async def receive():
            raise asyncio.TimeoutError
        async def verify_session():
            events.append("revalidate")
        async def publish():
            events.append("publish")
        await run_authenticated_websocket_loop(
            receive=receive, verify_token=lambda: None,
            verify_session=verify_session, connected=lambda: not events,
            publish_dashboard=publish, clock=lambda: 0.0,
        )
        self.assertEqual(events, ["revalidate", "publish"])

    async def test_revoked_idle_session_never_publishes_dashboard(self):
        async def receive():
            raise asyncio.TimeoutError
        async def verify_session():
            raise Revoked
        async def publish():
            self.fail("revoked session received dashboard data")
        with self.assertRaises(Revoked):
            await run_authenticated_websocket_loop(
                receive=receive, verify_token=lambda: None,
                verify_session=verify_session, connected=lambda: True,
                publish_dashboard=publish, clock=lambda: 0.0,
            )


if __name__ == "__main__":
    unittest.main()
