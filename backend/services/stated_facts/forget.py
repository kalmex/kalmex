"""One forget, begin to finish. The Facts window and the chat both call forget_fact; nothing else
forgets a fact.

    1 begin   (the person's token)  rights, the forget record, the rows it hides by origin: R1 the message that said
                                    the fact, R2 what read it, R5 what is in flight          -> a forget id
    2 scan    (server, forget:*)    the fact's text read with the forgetter's own token and held in memory only; each
                                    request from a writer without fact links checked: R3 Kalmex states it, R4 a person
                                    states it; the database checks each proposed row again and hides it; the forget's state becomes "scanned"
    3 finish  (the person's token)  deletes the fact, removes the stater's own source message, adds R5, moves the chats

The scan runs inside the forget, before the answer (measured at 10,000 requests). A forget that does not
finish (scan or finish fails, the request is cancelled) is ended by kalmex_forget_abort, and one nobody ended (a dead
process) stops holding the fact after 10 minutes. A scan that
fails ends the forget before finish: nothing is deleted, nothing is hidden (rows hide only when the forget is done),
and the person is told it did not complete. Nothing here logs a text; the log holds counts and times.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time

from services.stated_facts import forget_scan

logger = logging.getLogger(__name__)


class ForgetLimited(Exception):
    """The person began more forgets than the data allows in an hour (a loop of forgets loads the server)."""


class ScanFailed(Exception):
    """The scan did not complete; the forget was not finished."""


class _HourLimit:
    def __init__(self, n: int, window: float = 3600.0, clock=time.monotonic):
        self.n, self.window, self.clock = n, window, clock
        self.seen: dict[str, list[float]] = {}

    def take(self, person: str) -> bool:
        now = self.clock()
        kept = [t for t in self.seen.get(str(person), []) if t > now - self.window]
        if len(kept) >= self.n:
            self.seen[str(person)] = kept
            return False
        self.seen[str(person)] = kept + [now]
        return True


LIMIT = _HourLimit(int(forget_scan.DATA['forgets_per_hour']))


def scope_mark(rows):
    items = sorted((r['id'], r['status'], r['label'], r['value']) for r in rows)
    return hashlib.sha256(json.dumps(items).encode()).hexdigest()


def preview(client, workspace_id, fact_id):
    data = client.rpc('kalmex_fact_copy_counts', {'p_user': workspace_id, 'p_facts': [fact_id]}).execute().data
    if not data.get('removing'):
        raise ValueError('Unavailable')
    return {'removing': data['removing'], 'staying': data.get('staying') or [], 'mark': scope_mark(data['removing'])}


async def change(client, name, params):
    def run():
        return client.rpc(name, params).execute().data

    try:
        return await asyncio.to_thread(run)
    except Exception as exc:
        if getattr(exc, 'code', None) != '40001':
            raise
        return await asyncio.to_thread(run)


def _fact_texts(client, workspace_id: str, forget_id: str, expected=None) -> list[str]:
    """Every value of the facts of the forget (label and value as one line, the quote as another), whether or not its
    source chat is in Trash: the database gives them to the forgetter's own forget, and to nobody else."""
    rows = client.rpc('kalmex_fact_forget_facts', {'p_user': workspace_id, 'p_forget': forget_id}).execute().data or []
    if expected is not None and scope_mark(rows) != expected:
        raise ScanFailed()
    texts = []
    for r in rows:
        texts.append(': '.join(str(r.get(k) or '') for k in ('label', 'value') if r.get(k)))
        texts.append(forget_scan.Quote(str(r.get('source_quote') or '')))
    return texts


def scan(client, workspace_id: str, person_id: str, forget_id: str, expected=None) -> dict:
    """Steps 2 of the path: counts only (requests read, rows proposed, rows the database hid)."""
    began = time.perf_counter()
    texts = _fact_texts(client, workspace_id, forget_id, expected)
    state = forget_scan.Scan(forget_scan.Anchors.of(texts))
    del texts
    after = None
    size = int(forget_scan.DATA['page_size'])
    while True:
        page = client.rpc('kalmex_forget_scan_page_v2', {'p_user': workspace_id, 'p_forget': forget_id, 'p_after': after,
                                                      'p_limit': size}).execute().data or []
        state.feed(page)
        if len(page) < size:
            break
        after = page[-1]['id']
    proposed = state.proposals()
    hidden = 0
    batch = int(forget_scan.DATA['hide_batch'])
    for i in range(0, len(proposed), batch):
        rows = [{'reader': 'request', 'id': rid, 'rule': rule} for rid, rule in proposed[i:i + batch]]
        out = client.rpc('kalmex_forget_hide', {'p_user': workspace_id, 'p_forget': forget_id,
                                                'p_rows': rows}).execute().data or {}
        hidden += int(out.get('hidden') or 0)
    client.rpc('kalmex_forget_scan_close', {'p_user': workspace_id, 'p_forget': forget_id}).execute()
    result = {'requests': state.n, 'proposed': len(proposed), 'hidden': hidden, 
              'ms': round((time.perf_counter() - began) * 1000)}
    logger.info('forget scan: %s', result)          # counts and a time, never a text
    return result


async def forget_fact(client, workspace_id: str, person_id: str, fact_id: str, expected=None) -> dict:
    """Forget one fact (and its linked values) for the signed-in person. Raises what the database raises at begin and
    finish (fact_forget_role, fact_not_found, ...), ForgetLimited, or ScanFailed."""
    if not LIMIT.take(person_id):
        raise ForgetLimited()
    forget_id = await asyncio.to_thread(lambda: client.rpc('kalmex_fact_forget_begin', {
        'p_user': workspace_id, 'p_fact': fact_id}).execute().data)
    finished = False
    try:
        try:
            await asyncio.to_thread(scan, client, workspace_id, person_id, forget_id, expected)
        except Exception as exc:  # noqa: BLE001 - the type only: an error text could hold a stored text
            logger.error('a forget scan failed: %s', type(exc).__name__)
            raise ScanFailed() from None
        out = await asyncio.to_thread(lambda: client.rpc('kalmex_fact_forget_finish', {
            'p_user': workspace_id, 'p_forget': forget_id}).execute().data)
        finished = True
        return out
    finally:
        if not finished:
            # the one end for every way out (a failed scan, a failed finish, a cancelled request): the fact is readable
            # again at once. A process that dies never gets here; the database's own 10 minute limit covers that.
            await asyncio.shield(asyncio.to_thread(_abort, client, workspace_id, forget_id))


def _abort(client, workspace_id: str, forget_id: str) -> None:
    try:
        client.rpc('kalmex_forget_abort', {'p_user': workspace_id, 'p_forget': forget_id}).execute()
    except Exception as exc:  # noqa: BLE001 - the type only
        logger.error('a forget could not be ended: %s', type(exc).__name__)


async def forget_soft(client, workspace_id, person_id, ids, request=None):
    params = {'p_user': str(workspace_id), 'p_person': str(person_id), 'p_facts': ids, 'p_request': request}
    result = await change(client, 'kalmex_fact_forget_soft', params)
    if not isinstance(result, dict) or result.get('forgotten') != len(ids):
        raise RuntimeError('No forget receipt')
    return result
