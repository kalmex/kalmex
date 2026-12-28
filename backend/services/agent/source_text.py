"""Request-scoped source material and the one boundary that issues its references."""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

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
    picture_headings: tuple[tuple[int, int], ...] = ()
    picture_failures: tuple[str, ...] = ()
    picture_checks: tuple[str, ...] = ()
    csv_info: dict | None = None
    csv_columns: dict | None = field(default=None, repr=False, compare=False)
    record_ends: tuple = ()
    file_version: str = ''
    characters: int = 0

    def view(self):
        shown = len(self.record_ends)
        rows = self.csv_info['rows']
        return dict(self.csv_info, shown=shown, preview=shown < rows, coverage=f'showing {shown} of {rows} rows')

    @classmethod
    def page_pictures(cls, page: str, pictures: list[tuple[str, str, str]],
                      failures: tuple[str, ...] = ()) -> SourceText:
        keys, headings = [], []
        text = ''
        for key, address, agreed in pictures:
            keys.append(key)
            heading = address + '\n'
            headings.append((len(text), len(text) + len(heading)))
            text += heading + agreed + '\n\n'
        return cls(page, page, 'page picture', 'transcribed', text.rstrip(), ','.join(keys),
                   picture_headings=tuple(headings), picture_failures=failures)

    def _picture_sections(self):
        for index, (start, end) in enumerate(self.picture_headings):
            if end > len(self.text):
                break
            next_heading = self.picture_headings[index + 1][0] if index + 1 < len(self.picture_headings) else None
            yield self.text[start:end], self.text[end:next_heading]

    def grounded(self) -> str:
        if self.picture_headings:
            return ''.join(text for _, text in self._picture_sections())
        return self.text


def extracted(row: dict) -> SourceText:
    from services import chat_text
    if row.get('mime') == chat_text.CSV:
        return chat_text.document(row)
    pages = row.get('pages') or ()
    texts = [p.get('text') or '' for p in pages if isinstance(p, dict)]
    text = row.get('text') or '\n'.join(texts)
    return SourceText(str(row['id']), row['name'][:2048], 'attachment', 'extracted', _bounded(text),
                      attachment=str(row['id']), characters=len(text) if row.get('mime') == chat_text.PLAIN else 0)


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


_review = ContextVar('picture_review', default=None)


@contextmanager
def picture_review():
    """A tool may read several pictures concurrently. Keep its review notes out of model results."""
    checks = []
    token = _review.set(checks)
    try:
        yield checks
    finally:
        _review.reset(token)


def _cache_text(reading) -> str:
    """Keep review options outside the evidence, within the same 5000 character cache limit."""
    text = _bounded(reading.text)
    for check in reading.checks:
        if len(text) + 1 + len(check) <= min(limits.SOURCE_CHARS, 5000):
            text += '\x1f' + check
    return text


def _unpack(row):
    text, *checks = row['text'].split('\x1f')
    return {**row, 'text': text, 'checks': tuple(checks)}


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
                text = _cache_text(await read_twice(ctx, ai.Image.from_bytes(data, mime)))
            except BaseException:
                await asyncio.shield(saves.note('a picture that was not read', _give_back, ctx, key, claim))
                raise
            cached = await asyncio.to_thread(put, text)
        if 'text' not in cached:
            raise ToolFailed(RULE['unavailable'])
        cached = _unpack(cached)
    checks = cached.get('checks', ())
    if (review := _review.get()) is not None:
        review.extend(checks)
    return SourceText(id, label, kind, 'transcribed', cached['text'], key, attachment, picture_checks=checks)
