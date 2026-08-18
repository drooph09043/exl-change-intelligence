"""Server-sent event stream for live platform changes.

`GET /api/events` holds one long-lived connection per browser and pushes a
`PlatformEvent` whenever a schema change lands, so the lineage canvas repaints
without polling.

SSE rather than WebSockets, deliberately: this traffic is one-directional
(server to browser) and low-frequency (a human editing columns), and the edit
itself already has a perfectly good transport in the REST call that caused it.
WebSockets would only earn their extra machinery if two people co-edited the
same draft.

Authentication note: `EventSource` cannot set an `Authorization` header, so the
token is accepted as a query parameter here. That is the standard workaround
for SSE, and it is why this route validates the token itself rather than
depending on the shared bearer dependency.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse

from app.core.exceptions import AuthenticationError
from app.core.logging import get_logger
from app.services.events import PlatformEvent, get_event_bus

logger = get_logger(__name__)

router = APIRouter(prefix="/events", tags=["events"])

#: Seconds between keep-alive comments. Proxies and load balancers commonly
#: drop an idle connection at 30-60s; a comment line resets that timer without
#: reaching the client's `onmessage` handler.
HEARTBEAT_SECONDS = 15.0


def _format(event: PlatformEvent) -> str:
    """Render an event as an SSE frame."""
    return f"event: {event.type}\ndata: {event.model_dump_json()}\n\n"


async def _stream(request: Request) -> AsyncIterator[str]:
    """Yield SSE frames until the client disconnects.

    A heartbeat is emitted whenever no real event arrives within
    `HEARTBEAT_SECONDS`, which doubles as the disconnect check: `receive` only
    reports a dropped connection between awaits.
    """
    bus = get_event_bus()
    events = bus.subscribe()

    # Tell the client the stream is live before anything happens, so the UI can
    # show a connected indicator rather than waiting for the first real change.
    yield ": connected\n\n"

    try:
        while True:
            if await request.is_disconnected():
                break
            try:
                event = await asyncio.wait_for(
                    events.__anext__(), timeout=HEARTBEAT_SECONDS
                )
            except asyncio.TimeoutError:
                yield ": heartbeat\n\n"
                continue
            except StopAsyncIteration:  # pragma: no cover - bus never stops
                break
            yield _format(event)
    finally:
        await events.aclose()


@router.get(
    "",
    summary="Subscribe to live platform change events (SSE)",
    response_class=StreamingResponse,
)
async def stream_events(
    request: Request,
    token: str = Query(
        description="JWT access token. Passed as a query parameter because "
        "EventSource cannot send an Authorization header."
    ),
) -> StreamingResponse:
    """Open the server-sent event stream.

    Raises:
        AuthenticationError: When the token is missing, malformed or expired.
    """
    try:
        from app.core.security import decode_access_token
    except ImportError as exc:  # pragma: no cover - security always present
        raise AuthenticationError("The security layer is unavailable.") from exc

    claims = decode_access_token(token)
    if not claims.get("sub"):
        raise AuthenticationError("Token is missing its subject claim.")

    logger.info("event_stream_opened", extra={"user": claims.get("sub")})

    return StreamingResponse(
        _stream(request),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            # Without this, nginx buffers the stream and nothing arrives until
            # the response closes -- which for SSE is never.
            "X-Accel-Buffering": "no",
        },
    )
