"""Server-sent event encoding for request and live streams."""
from __future__ import annotations

import json

PADDING = ': ' + ' ' * 2048 + '\n\n'


async def sse(events):
    """Server-sent event frames of a stream of events. The first text frame is padded so intermediaries
    that hold back small writes pass the first words at once (SSE comments are never shown)."""
    from services import db_retry
    db_retry.each_call_on_its_own()      # a stream makes its database calls over minutes: not the request's one end
    first_text = True
    async for event in events:
        if event.get('type') == 'keepalive':
            yield ': keepalive\n\n'
            continue
        frame = 'data: ' + json.dumps(event, ensure_ascii=False, default=str) + '\n\n'
        if event.get('type') == 'text' and first_text:
            frame += PADDING
            first_text = False
        yield frame


def response(events):
    from fastapi.responses import StreamingResponse
    return StreamingResponse(sse(events), media_type='text/event-stream',
                             headers={'Cache-Control': 'no-cache, no-transform', 'X-Accel-Buffering': 'no'})
