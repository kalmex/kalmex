"""Chat history: threads, long histories read in pages, and saved results reopened.

Everything here only reads, except sharing and retrying, which call one guarded database function
each. Nothing here calls a model or writes a charge: reopening a thread or a result reads what was
saved when it was made.

Every read uses the caller's own database client (services.supabase_client.get_supabase inside a
request), so the database row rules decide what is visible: the person's own threads and results,
and the ones their authors shared with the business. Owners and admins see no more than members.

Pages of a thread are read newest first by a cursor on (created_at, id), never by offset, so new
messages arriving while someone scrolls back cannot shift or repeat a page. Each turn is shown as the
person's message and, once it ended, Kalmex's reply (or the reason it did not finish).
"""
from __future__ import annotations

import base64
import re
import time
from services.result_preview import summary
from datetime import datetime, timezone
from uuid import UUID

PAGE_TURNS = 25                 # one page: up to 25 turns = up to 50 messages
MAX_PAGE_TURNS = 100
THREAD_PAGE = 20
RESULT_PAGE = 20
STALE_SECONDS = 240             # a reply still "working" after this long has stopped (as kalmex_chat_begin)
TURN_FIELDS = 'id,author_id,message,reply,status,metrics,created_at,started_at,retried_by,partial_reply,partial_at'
THREAD_FIELDS = 'id,kind,title,title_custom,summary,summary_status,started_at,last_message_at,closed_at,author_id,shared_at,shared_by,title_source_turn_id'
# a list shows no cost (S18 - WORK-HANDOFF-S1-FIX2, M-A): the one cost a saved result shows is read when it is opened
RESULT_LIST_FIELDS = ('id,conversation_id,job_id,kind,title,model,provider,completed_at,'
                      'author_id,shared_at,details')
RESULT_FIELDS = ('id,conversation_id,job_id,work_id,work_revision,kind,title,answer,details,inputs,model,provider,'
                 'usage,cost_usd,cost_basis,ledger_table,ledger_ref,completed_at,created_at,author_id,shared_at,shared_by')

# Turns this backend process is answering right now, and turns whose failure it could not save.
_answering: set[str] = set()
_unsaved_failures: dict[str, float] = {}


class NotFound(ValueError):
    pass


def clean_id(value) -> str:
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError):
        raise NotFound('Not found') from None


# ------------------------------------------------------------------ turns this process is answering

def answering(turn_id: str):
    """Context manager: this process is writing the reply of this turn."""
    from contextlib import contextmanager

    @contextmanager
    def mark():
        _answering.add(str(turn_id))
        try:
            yield
        finally:
            _answering.discard(str(turn_id))
    return mark()


def note_unsaved_failure(turn_id: str):
    """The reply of this turn failed and even saving the failure failed (the database refused writes):
    this process remembers it, so the history offers a retry at once instead of after the stale limit."""
    _unsaved_failures[str(turn_id)] = time.time()
    if len(_unsaved_failures) > 5000:
        for key, _ in sorted(_unsaved_failures.items(), key=lambda kv: kv[1])[:1000]:
            _unsaved_failures.pop(key, None)


# ------------------------------------------------------------------ cursors

def encode_cursor(created_at: str, turn_id: str) -> str:
    return base64.urlsafe_b64encode(f'{created_at}|{turn_id}'.encode()).decode().rstrip('=')


def decode_cursor(cursor: str) -> tuple[str, str]:
    try:
        raw = base64.urlsafe_b64decode(cursor + '=' * (-len(cursor) % 4)).decode()
        stamp, turn = raw.split('|', 1)
        datetime.fromisoformat(stamp.replace('Z', '+00:00'))
        return stamp, clean_id(turn)
    except Exception:
        raise ValueError('Invalid history position') from None


STALE_HEARTBEAT = 45.0


def _stamp(value) -> datetime:
    return datetime.fromisoformat(str(value).replace('Z', '+00:00')).astimezone(timezone.utc)


# ------------------------------------------------------------------ messages

METER_FIELDS = ('used_tokens', 'budget_tokens', 'window_tokens', 'percent', 'turns', 'turns_summarized', 'summarized_at',
                'summarizing')
WAITING_STALE_SECONDS = 15 * 60     # as the database closes a message left waiting (kalmex_chat_begin_queued)


def turn_state(turn: dict, now: float | None = None) -> str:
    """done | failed | working | stopped (a reply that stopped without saving its end).

    Feature 4.1: an answer of this chat saves its text and a heartbeat every few seconds (partial_at); a
    working turn whose last save is older than STALE_HEARTBEAT has lost its answering process and shows
    Retry at once, instead of after the 4-minute limit."""
    status = turn.get('status')
    if status in ('done', 'failed'):
        return status
    tid = str(turn.get('id'))
    if tid in _answering:
        return 'working'
    if tid in _unsaved_failures:
        return 'stopped'
    now = time.time() if now is None else now
    if status == 'waiting':
        # BRAIN-CONTEXT: a message sent while the reply before it was still being written; it starts by itself
        try:
            waited = now - _stamp(turn['created_at']).timestamp()
        except Exception:
            waited = 0
        return 'stopped' if waited > WAITING_STALE_SECONDS else 'working'
    try:
        # a message that waited its turn counts from when its answer began
        age = now - _stamp(turn.get('started_at') or turn['created_at']).timestamp()
    except Exception:
        age = 0
    if turn.get('partial_at'):
        try:
            if now - _stamp(turn['partial_at']).timestamp() > STALE_HEARTBEAT:
                return 'stopped'
        except Exception:
            pass
    return 'stopped' if age > STALE_SECONDS else 'working'


def messages_of(turn: dict, me: str | None, writable: bool, now: float | None = None) -> list[dict]:
    """One stored turn as the history shows it: the person's message, then the reply once it ended.
    A reply that did not finish is never shown as a complete answer: it is the plain reason it did not
    finish, with a retry for its author."""
    state = turn_state(turn, now)
    mine = bool(me) and str(turn.get('author_id') or '') == str(me)
    retry = writable and mine and not turn.get('retried_by') and state in ('failed', 'stopped')
    out = [{
        'id': f"{turn['id']}:message", 'turn_id': str(turn['id']), 'role': 'user',
        'author_id': turn.get('author_id'), 'mine': mine, 'content': turn.get('message') or '',
        'created_at': turn.get('created_at'), 'state': state,
        'pending': state == 'working', 'can_retry': bool(retry and state == 'stopped'),
        'retried_by': turn.get('retried_by'),
    }]
    if state == 'working':
        # An archived, unfinished message retains the last recorded partial reply.
        out[0]['reply_so_far'] = turn.get('partial_reply') or ''
    metrics = turn.get('metrics') or {}
    if state == 'done':
        out.append({
            'id': f"{turn['id']}:reply", 'turn_id': str(turn['id']), 'role': 'assistant', 'complete': True,
            'content': turn.get('reply') or '', 'created_at': turn.get('created_at'),
            'model': metrics.get('model'), 'cost_usd': metrics.get('estimated_cost_usd'),
            'model_calls': metrics.get('model_calls'), 'path': metrics.get('path'),
            # only the two records the reply details read: the rest of the row's figures stay on the server
            'metrics': {k: metrics[k] for k in ('routing', 'stages') if metrics.get(k)},
            # the chat's meter (BRAIN-CONTEXT): how full the conversation was at this reply, when it was summarized
            **({'context': {k: metrics['context'].get(k) for k in METER_FIELDS}}
               if isinstance(metrics.get('context'), dict) else {}),
        })
    elif state == 'failed':
        out.append({
            'id': f"{turn['id']}:reply", 'turn_id': str(turn['id']), 'role': 'error', 'complete': False,
            'content': turn.get('reply') or 'This reply did not finish. Your message is saved.',
            'created_at': turn.get('created_at'), 'can_retry': bool(retry), 'retried_by': turn.get('retried_by'),
            # the application's failure code (never provider text): the screens say it in the person's language;
            # the AI provider paused requests (owner feedback item 48) also says when Kalmex can answer again
            'failure_code': failure_code(metrics),
            'failure_reason': failure_code({'failure_code': metrics.get('router_code')}),
            'failure_model': metrics.get('model') if failure_code(metrics) == 'model_unavailable' else None,
            'resume_at': metrics.get('resume_at') if failure_code(metrics) == 'provider_paused' else None,
        })
    return out


def failure_code(metrics: dict) -> str | None:
    """A failed turn's application failure code (a short lower-case word), else None."""
    code = metrics.get('failure_code') if isinstance(metrics, dict) else None
    return code if isinstance(code, str) and re.fullmatch(r'[a-z_]{1,40}', code) else None


ENDED = ('done', 'failed')      # a turn in one of these states holds two messages: the person's and the reply


def stored_message_count(client, workspace: str, cid: str) -> int:
    """The number of messages a thread holds: every turn's message, plus the reply of every turn that
    ended (done or failed). Paging a thread returns exactly this many."""
    def count(**filters):
        q = client.table('kalmex_chat_turns').select('id', count='exact', head=True) \
            .eq('user_id', workspace).eq('conversation_id', cid)
        for key, value in filters.items():
            q = q.in_(key, value)
        return q.execute().count or 0
    return count() + count(status=list(ENDED))


# ------------------------------------------------------------------ threads

TITLE_CUT = 90      # the database names a chat after its first message, cut at this many letters (20261024140000)


def shown_title(title, custom: bool = False, *, first_message: str | None = None) -> str:
    """A chat's title as the lists show it. Only a title the database made and cut (not one a person named, and
    exactly TITLE_CUT letters with a longer matching first message) ends at its last whole word with "...".
    A missing source is never evidence that a title was cut."""
    text = str(title or '')
    source = re.sub(r'\s+', ' ', first_message or '')
    if custom or len(text) != TITLE_CUT or len(source) <= TITLE_CUT or source[:TITLE_CUT] != text:
        return text.strip()
    text = text.strip()
    cut = text[:TITLE_CUT].rsplit(' ', 1)[0].rstrip(' ,.;:-') if ' ' in text[:TITLE_CUT] else text[:TITLE_CUT]
    return cut + '...'


def _title_source(client, workspace, row):
    # Only the ambiguous boundary needs a read. Use the person's scoped client and both row keys.
    if row.get('title_custom') or len(str(row.get('title') or '')) != TITLE_CUT:
        return None
    turns = client.table('kalmex_chat_turns').select('message').eq('user_id', workspace) \
        .eq('conversation_id', row['id']).order('created_at').order('id').limit(1).execute().data or []
    return turns[0].get('message') if turns else None


FIRST_TURNS_MAX = 1000     # one page's read of first messages; past it, the per-chat read (rare: long chats)


def _title_sources(client, workspace, rows) -> dict:
    """The first message of every chat of one page whose title is at the ambiguous boundary (see _title_source), in
    ONE read for the page, not one per chat (CHECK-P2-FIX M-2): the earliest turns of those chats, the first of each
    kept. A chat with no turn has none (its title is never taken as cut); only when the read reached its bound does a
    chat it did not reach get its own read."""
    need = [str(r['id']) for r in rows
            if not r.get('title_custom') and len(str(r.get('title') or '')) == TITLE_CUT]
    if not need:
        return {}
    turns = client.table('kalmex_chat_turns').select('conversation_id,message').eq('user_id', workspace)         .in_('conversation_id', need).order('created_at').order('id').limit(FIRST_TURNS_MAX).execute().data or []
    first: dict = {}
    for t in turns:
        first.setdefault(str(t.get('conversation_id')), t.get('message'))
    if len(turns) >= FIRST_TURNS_MAX:
        for r in rows:
            if str(r['id']) in need and str(r['id']) not in first:
                first[str(r['id'])] = _title_source(client, workspace, r)
    return first


def _thread(row: dict, me: str | None, first_message=None) -> dict:
    mine = bool(me) and str(row.get('author_id') or '') == str(me)
    return {
        'id': row['id'], 'title': shown_title(row.get('title'), bool(row.get('title_custom')), first_message=first_message) or 'New chat', 'kind': row.get('kind'),
        'title_custom': bool(row.get('title_custom')),
        'started_at': row.get('started_at'), 'last_message_at': row.get('last_message_at'),
        'closed_at': row.get('closed_at'), 'summary': row.get('summary') or '',
        'author_id': row.get('author_id'), 'mine': mine,
        'shared': row.get('shared_at') is not None, 'shared_at': row.get('shared_at'),
        'can_write': mine,
    }


def _titles_shown(client, workspace: str, rows: list[dict]) -> list[dict]:
    """A title the database took from a message is a second copy of it: it stands as the message may be quoted now. A
    database too slow to say so leaves those titles out; the chats are listed and opened all the same."""
    from services import db_retry
    from services.words_shown import shown
    items = [(None if r.get('title_custom') else r.get('title_source_turn_id'), r.get('title')) for r in rows]
    try:
        titles = shown(client, workspace, items)
    except Exception as exc:
        if not db_retry.is_away(exc):
            raise
        titles = [None if message else title for message, title in items]
    return [{**r, 'title': title or ''} for r, title in zip(rows, titles)]


def _chat_page(client, workspace: str, me: str | None, scope: str, offset: int, limit: int) -> list[dict]:
    """The rows of one page of the chat list, most recent first. The database applies the access rule, the scope, the
    order and the page in one statement and sends only these rows: nothing is cut down here."""
    rows = client.rpc('kalmex_chat_page', {'p_user': workspace, 'p_scope': scope, 'p_person': me, 'p_limit': limit,
                                           'p_offset': offset}).select(THREAD_FIELDS) \
        .order('last_message_at', desc=True).order('id').execute().data or []
    return _titles_shown(client, workspace, rows)


def list_threads(client, workspace: str, me: str | None, *, scope: str = 'all', offset: int = 0,
                 limit: int = THREAD_PAGE) -> dict:
    """Conversation threads, most recent first: 'mine', 'shared' (shared by others) or 'all' that the
    person may read. Older chats of the earlier chat screen stay in /chats."""
    if scope not in ('all', 'mine', 'shared'):
        raise ValueError('Choose all, mine or shared')
    offset, limit = max(0, int(offset)), max(1, min(50, int(limit)))
    rows = _chat_page(client, workspace, me, scope, offset, limit + 1)
    more = len(rows) > limit
    # The page already carries the recorded titles. Only the optional ellipsis
    # needs the original message. Never spend the last of the page on formatting.
    from services import db_retry
    left = db_retry.remaining()
    try:
        sources = {} if left is not None and left < db_retry.MIN_ASK_SECONDS else _title_sources(client, workspace, rows[:limit])
    except Exception as exc:
        if not db_retry.is_away(exc):
            raise
        sources = {}
    return {'threads': [_thread(r, me, sources.get(str(r['id']))) for r in rows[:limit]], 'offset': offset, 'limit': limit,
            'next_offset': offset + limit if more else None}


def thread_row(client, workspace: str, cid: str) -> dict:
    rows = client.rpc('kalmex_chat_read', {'p_user': workspace, 'p_chat': clean_id(cid)}) \
        .select(THREAD_FIELDS).execute().data or []
    if not rows:
        raise NotFound('Conversation not found')
    return _titles_shown(client, workspace, rows)[0]


def thread(client, workspace: str, me: str | None, cid: str, *, compact=False) -> dict:
    """A thread's header: who it belongs to, whether it is shared, what it is waiting for, how many
    messages it holds, and its first page of saved results."""
    cid = clean_id(cid)
    row = thread_row(client, workspace, cid)
    if compact:
        return _runtime_head(client, workspace, me, row)
    head = _thread_head(client, workspace, me, row, stored_message_count(client, workspace, cid))
    return _with_context(client, workspace, cid, head)


def _runtime_head(client, workspace, me, row):
    # The runtime draws the transcript from events. Only legacy chat detection
    # needs a turn, never its words, a total, the results or a continuity note.
    cid = str(row['id'])
    turns = (client.table('kalmex_chat_turns').select('id').eq('user_id', workspace)
             .eq('conversation_id', cid).limit(1).execute().data)
    head = _thread(row, me, _title_source(client, workspace, row))
    head['has_messages'] = bool(turns)
    return _with_context(client, workspace, cid, head)


def _with_context(client, workspace, cid, head):
    from services.brain.chat_context import read

    try:
        head['open_items'] = client.rpc('kalmex_open_item_rows', {
            'p_user': workspace, 'p_chat': cid,
        }).execute().data or {}
    except Exception:
        # A failed reminder read must not take down the conversation.
        pass
    head['marks'] = (client.table('kalmex_turn_marks').select('turn_id,role,kind,fact_id,label,at')
                     .eq('user_id', workspace).eq('conversation_id', cid).order('at').execute().data or [])
    context = read(client, workspace, cid)
    head['context'] = {key: value for key, value in context.items() if key not in ('figures', 'source_requests')}
    return head


def _thread_head(client, workspace: str, me: str | None, row: dict, message_count: int) -> dict:
    cid = str(row['id'])
    session = client.table('kalmex_chat_sessions').select('id,note,created_at').eq('user_id', workspace) \
        .eq('id', cid).limit(1).execute().data or []
    head = _thread(row, me, _title_source(client, workspace, row))
    head.update(continuity_note=(session[0]['note'] if session else ''),
                message_count=message_count,
                results=list_results(client, workspace, me, conversation=cid, limit=10)['results'])
    return head


def messages_page(client, workspace: str, me: str | None, cid: str, *, before: str | None = None,
                  limit: int = PAGE_TURNS) -> dict:
    """One page of a thread, newest turns first, the page itself in reading order. `next_before` is
    the cursor of the next older page (null at the start of the thread); the first page also carries
    the stored message count."""
    cid = clean_id(cid)
    return _messages_of_page(client, workspace, me, thread_row(client, workspace, cid), before=before, limit=limit)


def _messages_of_page(client, workspace: str, me: str | None, row: dict, *, before: str | None = None,
                      limit: int = PAGE_TURNS) -> dict:
    cid = str(row['id'])
    limit = max(1, min(MAX_PAGE_TURNS, int(limit)))
    writable = bool(me) and str(row.get('author_id') or '') == str(me)
    q = client.table('kalmex_chat_turns').select(TURN_FIELDS).eq('user_id', workspace).eq('conversation_id', cid)
    if before:
        stamp, turn = decode_cursor(before)
        q = q.or_(f'created_at.lt.{stamp},and(created_at.eq.{stamp},id.lt.{turn})')
    rows = q.order('created_at', desc=True).order('id', desc=True).limit(limit + 1).execute().data or []
    if writable and not before and any(r.get('status') == 'working' for r in rows):
        # a reply whose sign-in ended (or that passed the stale limit) is closed now, so it shows Retry
        released = client.rpc('kalmex_chat_release_turns', {'p_user': workspace, 'p_conversation': cid}).execute().data
        if released:
            close_left_running(client, workspace, me, cid)
            rows = client.table('kalmex_chat_turns').select(TURN_FIELDS).eq('user_id', workspace) \
                .eq('conversation_id', cid).order('created_at', desc=True).order('id', desc=True) \
                .limit(limit + 1).execute().data or []
    more = len(rows) > limit
    rows = list(reversed(rows[:limit]))
    now = time.time()
    messages = [m for t in rows for m in messages_of(t, me, writable, now)]
    out = {'conversation_id': cid, 'messages': messages, 'turns': len(rows),
           'next_before': encode_cursor(rows[0]['created_at'], rows[0]['id']) if more and rows else None,
           'can_write': writable}
    if not before:
        # a chat that fits on its first page is counted from the turns just read, as stored_message_count counts them
        out['message_count'] = (stored_message_count(client, workspace, cid) if more
                                else len(rows) + sum(t.get('status') in ENDED for t in rows))
    return out


def resume(client, workspace: str, me: str | None, *, compact=False) -> dict:
    """Continue anywhere: the person's most recent own thread with its latest page and context, so a
    second device picks up the same conversation where the first one left it. The chat's row and its message count are
    read once, for both parts."""
    rows = _chat_page(client, workspace, me, 'mine', 0, 1)
    if not rows:
        return {'thread': None}
    if compact:
        return {'thread': _runtime_head(client, workspace, me, rows[0])}
    page = _messages_of_page(client, workspace, me, rows[0])
    return {'thread': _thread_head(client, workspace, me, rows[0], page['message_count']), 'page': page}


def share_thread(client, workspace: str, cid: str, shared: bool) -> dict:
    return client.rpc('kalmex_chat_share', {'p_user': workspace, 'p_chat': clean_id(cid),
                                            'p_shared': bool(shared)}).execute().data


# ------------------------------------------------------------------ saved results

def _cost_of(client, workspace: str, row: dict) -> dict:
    """The one cost a saved result shows (S18 - WORK-HANDOFF-S1-FIX2, check CHECK-S1-FIX.md M-A; engineering rules 6
    and 8). A result made by a request of the chat (its request through kalmex_result_requests: a document a work made,
    a report of a turn) shows THE REQUEST'S settled ledger total, `ledger.request_cost`, the one read behind the chat's
    price mark and the conversation's own answer: the conversation's charges and its work's. The saved row's own figure
    is never shown for it: the S13 trigger (kalmex_private.chat_result_cost) reads only the job's own ledger rows, and a
    work's charges are under the request's tag, so a work's document was saved with no cost of its own. While a charge
    of the request is still open it shows no amount (not settled yet); with no charge recorded, no amount either (no
    record is never shown as 0). A result older than the request record (no request) keeps the figure saved with it."""
    rid = row.get('request_id')
    if not rid:
        basis = row.get('cost_basis') or 'none'
        known = row.get('cost_usd') is not None and basis != 'none'
        return {'cost_usd': float(row['cost_usd']) if known else None, 'cost_basis': basis if known else 'none'}
    from services.usage import ledger
    got = ledger.request_cost(client, workspace, str(rid))
    if not got.get('recorded'):
        return {'cost_usd': None, 'cost_basis': 'none'}
    if got.get('open'):
        return {'cost_usd': None, 'cost_basis': 'open'}
    return {'cost_usd': float(got['total_usd']), 'cost_basis': got.get('basis') or 'estimated'}


def _result(client, workspace: str, row: dict, me: str | None, full: bool) -> dict:
    mine = bool(me) and str(row.get('author_id') or '') == str(me)
    out = {k: row.get(k) for k in row if k not in ('cost_usd', 'cost_basis')}
    out.update(mine=mine, shared=row.get('shared_at') is not None, can_share=mine)
    out.update(_cost_of(client, workspace, row) if full else {})
    inputs = out.get('inputs') or {}
    brief = dict(inputs.get('brief') or {})
    if full and 'search_proof' in brief:
        from services.brain.search_proof import shared
        evidence = brief.pop('search_proof')
        out['search_proof'] = shared(evidence)
        if mine and not out['shared'] and any(r.get('private') for r in evidence):
            out['search_proof'].append({'private': True})
        out['inputs'] = {**inputs, 'brief': brief}
    if not full:
        details = row.get('details') or {}
        out['details'] = {k: details.get(k) for k in ('format', 'specialist', 'checked', 'sources_read',
                                                      'artifact_id', 'answer_chars') if k in details}
    return out


def list_results(client, workspace: str, me: str | None, *, scope: str = 'all', conversation: str | None = None,
                 offset: int = 0, limit: int = RESULT_PAGE) -> dict:
    """Saved results, newest first, without their full text: 'mine', 'shared' (shared by others) or
    'all' the person may read; or the results of one thread."""
    if scope not in ('all', 'mine', 'shared'):
        raise ValueError('Choose all, mine or shared')
    offset, limit = max(0, int(offset)), max(1, min(50, int(limit)))
    q = client.table('kalmex_result_list').select(RESULT_LIST_FIELDS + ',answer,conversation_title,request_id,request_seq').eq('user_id', workspace)
    if conversation:
        q = q.eq('conversation_id', clean_id(conversation))
    if scope == 'mine':
        q = q.eq('author_id', me)
    elif scope == 'shared':
        q = q.not_.is_('shared_at', 'null').neq('author_id', me)
    rows = q.order('completed_at', desc=True).order('id').range(offset, offset + limit).execute().data or []
    more = len(rows) > limit
    results = []
    for row in rows[:limit]:
        item = _result(client, workspace, row, me, False)
        item.update(summary(item.pop('answer', '') or ''))
        results.append(item)
    return {'results': results, 'offset': offset, 'limit': limit,
            'next_offset': offset + limit if more else None}


def result(client, workspace: str, me: str | None, rid: str) -> dict:
    """Reopen a saved result: exactly what was delivered when the work finished, with what was asked,
    the model and the cost. One read; no model is called and nothing is charged."""
    rows = client.table('kalmex_result_list').select(RESULT_FIELDS + ',conversation_title,request_id,request_seq').eq('user_id', workspace) \
        .eq('id', clean_id(rid)).limit(1).execute().data or []
    if not rows:
        raise NotFound('Result not found')
    item = _result(client, workspace, rows[0], me, True)
    # Keep the reopen response's existing alias; the list uses conversation_title.
    item['chat_title'] = item.pop('conversation_title', None)
    return item


def share_result(client, workspace: str, rid: str, shared: bool) -> dict:
    return client.rpc('kalmex_chat_result_share', {'p_user': workspace, 'p_result': clean_id(rid),
                                                   'p_shared': bool(shared)}).execute().data


# ------------------------------------------------------------------ retry

def close_left_running(client, workspace: str, me: str | None, cid: str) -> int:
    """A reply that stopped is released here (it shows Retry): an action it left in flight on record is closed as
    unknown at the same moment (services/agent/receipts.py `close_left_running`), so nothing says "Running" for
    ever and the Retry does not send it again by itself. Never fails the page or the retry: the receipt reads
    unknown either way."""
    try:
        from services.agent import receipts
        from services.agent.store import ChatRecords
        store = ChatRecords(client, workspace, me, clean_id(cid))
        return receipts.close_left_running(store, store.left_running())
    except Exception as exc:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).warning('the actions a stopped reply left running in chat %s were not closed '
                                            '(%s)', cid, type(exc).__name__)
        return 0
