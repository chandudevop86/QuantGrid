from __future__ import annotations

import asyncio
from typing import Any

from Backend.infrastructure.broker.dhan_status import dhan_credentials, _jwt_expired


class DhanSdkUnavailable(RuntimeError):
    pass


def dhan_sdk_client() -> Any:
    credentials = dhan_credentials()
    client_id = credentials["client_id"]
    access_token = credentials["access_token"]
    if not client_id or not access_token:
        raise DhanSdkUnavailable("broker not configured")
    if _jwt_expired(access_token):
        raise DhanSdkUnavailable("broker token expired")
    try:
        from dhanhq import DhanContext, dhanhq
    except Exception as exc:
        raise DhanSdkUnavailable("dhanhq package is not installed") from exc
    return dhanhq(DhanContext(client_id, access_token))


def dhan_market_feed_class() -> Any:
    try:
        from dhanhq import DhanContext, MarketFeed
    except Exception as exc:
        raise DhanSdkUnavailable("dhanhq package is not installed") from exc
    credentials = dhan_credentials()
    if not credentials["client_id"] or not credentials["access_token"]:
        raise DhanSdkUnavailable("broker not configured")
    if _jwt_expired(credentials["access_token"]):
        raise DhanSdkUnavailable("broker token expired")
    class CredentialGuardedMarketFeed(MarketFeed):
        _credential_failure = None
        _credential_poll_seconds = 0.5

        def run(self):
            self._credential_failure = None
            super().run()
            if self._credential_failure is not None:
                raise self._credential_failure

        def _reject_credentials(self, message):
            failure = DhanSdkUnavailable(message)
            self._credential_failure = failure
            self._running = False
            raise failure

        def _require_current_credentials(self):
            current = dhan_credentials()
            if not current["client_id"] or not current["access_token"]:
                self._reject_credentials("broker not configured")
            if _jwt_expired(current["access_token"]):
                self._reject_credentials("broker token expired")
            if (self.client_id, self.access_token) != (current["client_id"], current["access_token"]):
                self._reject_credentials("broker credentials changed; recreate market feed")
        async def _guard_io(self, operation):
            self._require_current_credentials()
            task = asyncio.create_task(operation())
            try:
                while not task.done():
                    await asyncio.wait({task}, timeout=self._credential_poll_seconds)
                    self._require_current_credentials()
                self._require_current_credentials()
                return task.result()
            finally:
                if not task.done():
                    # Do not await an indefinitely blocked/cancellation-resistant
                    # transport. The provider owns bounded loop cleanup.
                    task.cancel()
                    await asyncio.wait({task}, timeout=self._credential_poll_seconds)
                if task.done() and not task.cancelled():
                    # Retrieve exceptions even if credential rejection won the race.
                    task.exception()

        async def connect(self):
            return await self._guard_io(super().connect)

        async def get_instrument_data(self):
            return await self._guard_io(super().get_instrument_data)

    return DhanContext(credentials["client_id"], credentials["access_token"]), CredentialGuardedMarketFeed
