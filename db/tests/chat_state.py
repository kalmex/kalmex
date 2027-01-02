"""One chat as the events of its stream build it, read with a person's own token. No address gives this: the screen builds
it from the stream (GET /brain/v2/chats/{cid}/stream), frame by frame."""
from __future__ import annotations


def built(token: str, ws: str, cid: str) -> dict | None:
    """{requests, actions, outputs, ..., live}, or None where this person may not read the chat."""
    from services.brain import stream
    from services.brain.record import REPLAY_LIMIT, DbRecord
    from services.supabase_client import RequestAccess
    client = RequestAccess(token, ws).client()
    if not client.table('kalmex_chat_directory').select('id').eq('user_id', ws).eq('id', cid).limit(1).execute().data:
        return None
    record = DbRecord(client, ws, cid)
    events, after = [], max(0, record.newest_seq() - REPLAY_LIMIT)
    while batch := record.events_after(after):
        events += batch
        after = batch[-1]['seq']
    return stream.state_of(stream._filled(record, events)) | {'live': record.live_parts()}


def of(headers: dict, cid: str) -> dict | None:
    """The same for the headers a test calls the server with."""
    return built(headers['Authorization'].removeprefix('Bearer '), headers['X-Kalmex-Workspace'], cid)
