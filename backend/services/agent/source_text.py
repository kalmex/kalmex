"""Request-scoped source material and the one boundary that issues its references."""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from dataclasses import dataclass

from services.agent.evidence import limits


@dataclass(frozen=True)
class SourceText:
    id: str
    label: str
    kind: str
    made: str
    text: str
    cache_key: str = ''
    attachment: str | None = None


def _bounded(text: str) -> str:
    # Cut at a complete line, so a price at the boundary cannot become a smaller price.
    end = min(limits.SOURCE_CHARS, 5000)
    return text if len(text) <= end else text[:end + 1].rpartition('\n')[0]


def _load(ctx, key: str) -> dict | None:
    from services.background.job_client import WorkspaceBoundClient

    client = ctx.require_client()
    if isinstance(client, WorkspaceBoundClient):
        member = (client.table('workspace_members').select('user_id').eq('workspace_id', ctx.workspace_id)
                  .eq('user_id', ctx.person_id).limit(1).execute().data)
        if not member:
            return None
    rows = (client.table('kalmex_picture_transcriptions').select('text,label,kind,attachment_id')
            .eq('user_id', ctx.workspace_id).eq('author_id', ctx.person_id)
            .eq('source_key', key).not_.is_('text', 'null').limit(1).execute().data or [])
    return _unpack(rows[0]) if rows else None


def _writer(ctx, key: str, label: str, kind: str, attachment: str | None, claim: str):
    from services.auth import principal
    from services.supabase_client import ScopedClient

    params = {'p_user': ctx.workspace_id, 'p_person': ctx.person_id, 'p_key': key,
              'p_label': label, 'p_kind': kind, 'p_attachment': attachment, 'p_claim': claim}
    fn = 'kalmex_picture_transcription_put'
    client = ctx.require_client()
    if isinstance(client, ScopedClient):
        who = principal()
        if not who or str(who.person_id) != str(ctx.person_id):
            raise PermissionError('picture transcription person differs from the request')
        # Validate the reviewed function entry before sending a paid read.
        # (the scoped client's own rpc builds the request, as for every other work function)
        request = client.rpc(fn, {**params, 'p_text': None})

        def put(text):
            request.params['p_text'] = text
            return request.execute().data
        return put

    return lambda text: client.rpc(fn, {**params, 'p_text': text}).execute().data


def _give_back(ctx, key: str, claim: str) -> None:
    """A read that failed lets the next one begin at once, instead of when its turn runs out."""
    ctx.require_client().rpc('kalmex_picture_transcription_release', {
        'p_user': ctx.workspace_id, 'p_key': key, 'p_claim': claim}).execute()


def _cache_identity(kind: str, id: str, digest: str) -> str:
    identity = hashlib.sha256(json.dumps(['words-v3', kind, id, digest]).encode()).digest()
    return str(uuid.UUID(bytes=identity[:16]))


def _unpack(row):
    """An older release kept its notes about a picture behind the words, after a mark of their own."""
    return {**row, 'text': row['text'].partition('\x1f')[0]}


async def picture(ctx, *, id: str, label: str, kind: str, mime: str, data: bytes,
                  attachment: str | None = None) -> SourceText:
    """One stored transcription per image revision and reader; only the server writes it."""
    from services import ai, saves
    from services.agent.connectors import ToolFailed
    from services.agent.source_transcription import RULE, read_twice

    from services.source_validation import digest

    ctx.require_client()
    key = _cache_identity(kind, id, digest(data))
    cached = await asyncio.to_thread(_load, ctx, key)
    if cached is None:
        claim = str(uuid.uuid4())
        put = _writer(ctx, key, label, kind, attachment, claim)
        try:
            async with asyncio.timeout(45):
                cached = await asyncio.to_thread(put, None)
                while 'text' not in cached and not cached.get('claimed'):
                    await asyncio.sleep(0.5)
                    cached = await asyncio.to_thread(put, None)
        except TimeoutError:
            raise ToolFailed(RULE['unavailable']) from None
        if 'text' not in cached:
            try:
                text = _bounded((await read_twice(ctx, ai.Image.from_bytes(data, mime))).text)
            except BaseException:
                await asyncio.shield(saves.note('a picture that was not read', _give_back, ctx, key, claim))
                raise
            cached = await asyncio.to_thread(put, text)
        if 'text' not in cached:
            raise ToolFailed(RULE['unavailable'])
        cached = _unpack(cached)
    return SourceText(id, label, kind, 'transcribed', cached['text'], key, attachment)
