"""Periodic authorization of authenticated WebSockets, independent of traffic."""
import asyncio


SESSION_RECHECK_SECONDS = 5.0


async def run_authenticated_websocket_loop(
    *, receive, verify_token, verify_session, connected, publish_dashboard,
    clock=None,
):
    """Revalidate an accepted session even when receive never becomes idle.

    The caller validates the session at handshake, provides an asynchronous
    database-backed verifier and closes on authorization failure. Deadline
    arithmetic uses a monotonic clock rather than the wall clock.
    """
    clock = clock if clock is not None else asyncio.get_running_loop().time
    deadline = clock() + SESSION_RECHECK_SECONDS
    while connected():
        # Preserve token expiry checking for each inbound frame.
        verify_token()
        if clock() >= deadline:
            await verify_session()
            deadline = clock() + SESSION_RECHECK_SECONDS

        # Frequent successful receives must not restart the authorization timer.
        try:
            await asyncio.wait_for(receive(), timeout=max(0, deadline - clock()))
        except asyncio.TimeoutError:
            if not connected():
                break
            await verify_session()
            # The caller revalidates once more after dashboard computation,
            # immediately before delivering any data.
            await publish_dashboard()
            deadline = clock() + SESSION_RECHECK_SECONDS
