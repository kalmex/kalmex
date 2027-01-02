"""Gmail and Calendar routes for the local Google stand-in."""
from __future__ import annotations

import asyncio
import base64
import re
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.responses import JSONResponse, Response

COMPOSE = {'https://www.googleapis.com/auth/gmail.compose', 'https://www.googleapis.com/auth/gmail.modify',
           'https://mail.google.com/'}
DRAFT_READ = COMPOSE | {'https://www.googleapis.com/auth/gmail.readonly'}
CALENDAR_WRITE = {'https://www.googleapis.com/auth/calendar', 'https://www.googleapis.com/auth/calendar.events'}
CALENDAR_READ = CALENDAR_WRITE | {'https://www.googleapis.com/auth/' + scope for scope in (
    'calendar.readonly', 'calendar.events.readonly', 'calendar.app.created', 'calendar.events.freebusy',
    'calendar.events.owned', 'calendar.events.owned.readonly', 'calendar.events.public.readonly')}
CALENDAR_LIST = {'https://www.googleapis.com/auth/' + scope for scope in (
    'calendar', 'calendar.readonly', 'calendar.calendarlist', 'calendar.calendarlist.readonly')}
FREE_BUSY = {'https://www.googleapis.com/auth/' + scope for scope in (
    'calendar', 'calendar.readonly', 'calendar.events.freebusy', 'calendar.freebusy')}
DEFAULT_DATE = datetime(2026, 10, 26, 9, 0, tzinfo=timezone.utc).timestamp()
EVENT_ID = re.compile(r'^[a-v0-9]{5,1024}$')


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip('=')


def unb64(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + '=' * (-len(data) % 4))


def not_found():
    from fastapi.responses import JSONResponse
    return JSONResponse({'error': {'code': 404, 'message': 'Requested entity was not found.', 'status': 'NOT_FOUND',
                                   'errors': [{'message': 'Not Found', 'domain': 'global', 'reason': 'notFound'}]}}, 404)


def bad_request(message: str):
    from fastapi.responses import JSONResponse
    return JSONResponse({'error': {'code': 400, 'message': message, 'status': 'INVALID_ARGUMENT',
                                   'errors': [{'message': message, 'domain': 'global', 'reason': 'invalid'}]}}, 400)


def base_subject(subject: str) -> str:
    s = (subject or '').strip()
    while True:
        cut = re.sub(r'^(re|fwd?|aw|tr)\s*:\s*', '', s, flags=re.I)
        if cut == s:
            return s.lower()
        s = cut


# ------------------------------------------------------------------ the mail of an account

def normalise(m: dict, owner: str) -> dict:
    """A planted or sent message with every field the API answers with."""
    m.setdefault('thread', m['id'])
    m.setdefault('to', owner)
    m.setdefault('cc', '')
    m.setdefault('snippet', (m.get('body') or '')[:100])
    m.setdefault('body', m.get('snippet', ''))
    m.setdefault('date', DEFAULT_DATE)
    m.setdefault('labels', ['INBOX', 'UNREAD'])
    m.setdefault('attachments', [])
    m.setdefault('message_id', f"<{m['id']}@standin.example>")
    m.setdefault('in_reply_to', '')
    m.setdefault('references', '')
    return m


def looked_at(m: dict) -> str:
    """What Gmail found when a mail came in: here everybody is who they say, unless the mail that is planted says something else in `arrived` ('' when Gmail writes nothing)."""
    if 'arrived' in m:
        return m['arrived'] or ''
    address = parseaddr(m['from'])[1]
    domain = address.rpartition('@')[2]
    return (f'mx.google.com;\r\n       dkim=pass header.i=@{domain} header.s=s1 header.b=Ab3dE;\r\n       spf=pass (google.com: domain of {address} designates 192.0.2.7 as permitted sender) smtp.mailfrom={address};'
            f'\r\n       dmarc=pass (p=NONE sp=NONE dis=NONE) header.from={domain}')


def came_in(m: dict) -> list:
    """The headers Gmail puts on top of a mail from outside, in the order it writes them (backend/tests/test_mail_arrived.py). None on one that was written here."""
    if {'SENT', 'DRAFT'} & set(m['labels']):
        return []
    top = looked_at(m)
    return [{'name': name, 'value': value} for name, value in (
        ('Received', 'by 2002:adf:f882:0:b0:3a4:d0c1:d603 with SMTP id u2csp479991wrp; Thu, 31 Dec 2026 18:23:07 -0800 (PST)'), ('ARC-Authentication-Results', top and 'i=1; ' + top),
        ('Received', 'from mail.standin.example (mail.standin.example. [192.0.2.7])\r\n        by mx.google.com with ESMTPS id 5b1f17b1804b1; Thu, 31 Dec 2026 18:23:07 -0800 (PST)'), ('Authentication-Results', top)) if value]


def render(m: dict) -> dict:
    """A message as the API answers it (format=full)."""
    headers = [*came_in(m), {'name': 'From', 'value': m['from']}, {'name': 'To', 'value': m['to']},
               {'name': 'Subject', 'value': m['subject']}, {'name': 'Message-ID', 'value': m['message_id']},
               {'name': 'Date', 'value': datetime.fromtimestamp(m['date'], timezone.utc)
                .strftime('%a, %d %b %Y %H:%M:%S +0000')}]
    if m.get('cc'):
        headers.append({'name': 'Cc', 'value': m['cc']})
    if m.get('in_reply_to'):
        headers.append({'name': 'In-Reply-To', 'value': m['in_reply_to']})
    if m.get('reply_to'):
        headers.append({'name': 'Reply-To', 'value': m['reply_to']})
    if m.get('references'):
        headers.append({'name': 'References', 'value': m['references']})
    for name, value in (m.get('extra_headers') or {}).items():
        headers.append({'name': name, 'value': value})
    text = {'mimeType': 'text/plain', 'filename': '', 'body': {'data': b64((m.get('body') or '').encode())}}
    if m['attachments']:
        parts = [text] + [{'mimeType': 'application/octet-stream', 'filename': name,
                           'body': {'attachmentId': f'att{i}', 'size': 1024}} for i, name in enumerate(m['attachments'])]
        payload = {'mimeType': 'multipart/mixed', 'headers': headers, 'parts': parts, 'body': {'size': 0}}
    else:
        payload = {**text, 'headers': headers}
    return {'id': m['id'], 'threadId': m['thread'], 'labelIds': list(m['labels']), 'snippet': m['snippet'],
            'internalDate': str(int(m['date'] * 1000)), 'payload': payload}


def in_format(message: dict, request) -> dict:
    """The message as `format` and `metadataHeaders` of the request ask: metadata holds the named headers and no text."""
    if request.query_params.get('format') != 'metadata':
        return message
    names = {name.lower() for name in request.query_params.getlist('metadataHeaders')}
    headers = [h for h in message['payload']['headers'] if not names or h['name'].lower() in names]
    return {**message, 'payload': {'mimeType': message['payload']['mimeType'], 'headers': headers}}


def _date(value: str) -> float | None:
    try:
        return datetime.strptime(value, '%Y/%m/%d').replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        try:
            return datetime.strptime(value, '%Y-%m-%d').replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            return None


def _span(value: str) -> float | None:
    m = re.fullmatch(r'(\d+)([dmy])', value or '')
    if not m:
        return None
    return int(m.group(1)) * {'d': 86400, 'm': 30 * 86400, 'y': 365 * 86400}[m.group(2)]


def tokens(q: str) -> list[str]:
    """A Gmail search split into its terms and signs: op:"a phrase", "a phrase", a word, and { } ( ) OR -."""
    return re.findall(r'-?[a-z_0-9]+:"[^"]*"|-?[a-z_0-9]+:(?=[({])|-?"[^"]*"|-(?=[({])|[(){}]|[^\s(){}]+', q or '', flags=re.I)


def tree(q: str):
    """('all' | 'any', parts) | ('not', part) | ('op', op, value), as Gmail reads it: words stand for "and", OR joins its two
    neighbours, { } is "one of these", ( ) a group; an operator before a group holds for every word in it."""
    items, at = tokens(q), 0

    def group(end: str, op: str):
        nonlocal at
        parts, join = [], False
        while at < len(items) and items[at] != end:
            raw = items[at]
            at += 1
            if raw in ('OR', 'AND'):
                join = raw == 'OR' and bool(parts)
                continue
            if raw in (')', '}'):
                continue
            neg = raw.startswith('-') and (len(raw) > 1 or (at < len(items) and items[at] in ('(', '{')))
            term = raw[1:] if neg else raw
            inner = op
            if term.endswith(':') and at < len(items) and items[at] in ('(', '{'):
                inner, term = term[:-1].lower(), ''
            if not term and at < len(items) and items[at] in ('(', '{'):
                term = items[at]
                at += 1
            if term in ('(', '{'):
                part = ('any' if term == '{' else 'all', group(')' if term == '(' else '}', inner))
            elif re.match(r'^[a-z_0-9]+:', term, re.I):
                name, _, value = term.partition(':')
                part = ('op', name.lower(), value)
            else:
                part = ('op', op, term)
            part = ('not', part) if neg else part
            if join:
                before = parts.pop()
                parts.append(('any', [*(before[1] if before[0] == 'any' else [before]), part]))
            else:
                parts.append(part)
            join = False
        at += 1
        return parts
    return ('all', group('', ''))


def holds(m: dict, node, now: float) -> bool:
    if node[0] == 'not':
        return not holds(m, node[1], now)
    if node[0] == 'all':
        return all(holds(m, n, now) for n in node[1])
    if node[0] == 'any':
        return any(holds(m, n, now) for n in node[1]) if node[1] else True
    op, value = node[1], node[2].strip('"').strip()
    low = value.lower()
    if op == 'from':
        ok = low in m['from'].lower()
    elif op == 'to':
        ok = low in (m['to'] + ' ' + m['cc']).lower()
    elif op == 'cc':
        ok = low in m['cc'].lower()
    elif op == 'subject':
        ok = all(w in m['subject'].lower() for w in low.split())
    elif op == 'after':
        d = _date(value)
        ok = d is not None and m['date'] >= d
    elif op == 'before':
        d = _date(value)
        ok = d is not None and m['date'] < d
    elif op == 'newer_than':
        d = _span(value)
        ok = d is not None and m['date'] >= now - d
    elif op == 'older_than':
        d = _span(value)
        ok = d is not None and m['date'] < now - d
    elif op == 'has':
        ok = (low == 'attachment' and bool(m['attachments'])) or (low == 'userlabels' and False)
    elif op == 'filename':
        ok = any(low in a.lower() for a in m['attachments'])
    elif op == 'in':
        if low == 'anywhere':
            ok = True
        else:
            ok = low.upper() in m['labels']
    elif op == 'label':
        ok = low.upper() in m['labels']
    elif op == 'category':
        ok = {'primary': 'CATEGORY_PERSONAL'}.get(low, 'CATEGORY_' + low.upper()) in m['labels']
    elif op == 'is':
        ok = {'unread': 'UNREAD' in m['labels'], 'read': 'UNREAD' not in m['labels'],
              'starred': 'STARRED' in m['labels']}.get(low, False)
    elif op == 'rfc822msgid':
        ok = m['message_id'].strip('<>').lower() == low.strip('<>')
    else:
        text = ' '.join((m['from'], m['to'], m['subject'], m.get('body') or '', ' '.join(m['attachments']))).lower()
        ok = all(w in text for w in low.split())
    return ok


def matches(m: dict, q: str, now: float) -> bool:
    if not holds(m, tree(q), now):
        return False
    if 'in:anywhere' not in (q or '').lower() and ('TRASH' in m['labels'] or 'SPAM' in m['labels'] or 'DRAFT' in m['labels']):
        return False
    return True


def page(request, key, items):
    offset = int(request.query_params.get('pageToken') or 0)
    count = int(request.query_params.get('maxResults') or 100)
    result = {key: items[offset:offset + count], 'resultSizeEstimate': len(items)}
    if offset + count < len(items):
        result['nextPageToken'] = str(offset + count)
    return result


def instant(value, fallback='UTC'):
    raw = value.get('dateTime') or value['date']
    dt = datetime.fromisoformat(raw.replace('Z', '+00:00'))
    return dt if dt.tzinfo else dt.replace(tzinfo=ZoneInfo(value.get('timeZone') or fallback))


def install(api, s, bearer, refused, unauthenticated, insufficient):
    gmail = '/gmail/v1/users/me'
    calendar = '/calendar/v3'

    async def authorize(request, scopes, endpoint, item=''):
        await asyncio.sleep(s.delay)
        token = bearer(request)
        if token is None:
            return None, JSONResponse(unauthenticated, 401)
        if not set(token.scopes) & scopes:
            return None, JSONResponse(insufficient, 403)
        if denial := refused(token, endpoint, item):
            return None, denial
        account = next(a for a in s.accounts.values() if a.sub == token.sub)
        return account.email, None

    @api.get(gmail + '/drafts')
    async def list_drafts(request: Request):
        who, denial = await authorize(request, DRAFT_READ, 'drafts')
        if denial:
            return denial
        with s.lock:
            items = [{'id': did, 'message': {'id': draft['id'], 'threadId': draft['threadId']}}
                     for did, draft in s.drafts.get(who, {}).items()]
        return JSONResponse(page(request, 'drafts', items))

    @api.get(gmail + '/drafts/{did}')
    async def get_draft(did: str, request: Request):
        who, denial = await authorize(request, DRAFT_READ, 'draft', did)
        if denial:
            return denial
        draft = s.drafts.get(who, {}).get(did)
        return JSONResponse({'id': did, 'message': draft}) if draft else not_found()

    async def save_draft(request, did=None):
        who, denial = await authorize(request, COMPOSE, 'draft_write', did or '')
        if denial:
            return denial
        content = (await request.json()).get('message') or {}
        raw, thread = content.get('raw'), content.get('threadId')
        if not isinstance(raw, str):
            return bad_request('A raw MIME message is required.')
        try:
            message = BytesParser(policy=policy.default).parsebytes(unb64(raw))
        except ValueError:
            return bad_request('Invalid MIME message.')
        existing_thread = [m for m in s.mail.get(who, ()) if m.get('thread', m['id']) == thread]
        if thread and (not message.get('In-Reply-To') or not message.get('References')
                or not any(base_subject(str(message['Subject'])) == base_subject(m['subject'])
                           for m in existing_thread)):
            return bad_request('The MIME headers and thread must match a message.')
        from uuid import uuid4
        with s.lock:
            drafts = s.drafts.setdefault(who, {})
            if did and did not in drafts:
                return not_found()
            did = did or uuid4().hex
            draft = {'threadId': thread or drafts.get(did, {}).get('threadId') or uuid4().hex[:16], 'id': uuid4().hex, 'raw': raw}
            drafts[did] = draft
        return JSONResponse({'id': did, 'message': draft})

    @api.post(gmail + '/drafts')
    async def create_draft(request: Request):
        return await save_draft(request)

    @api.put(gmail + '/drafts/{did}')
    async def update_draft(did: str, request: Request):
        return await save_draft(request, did)

    async def send(request, from_draft: bool):
        """users.messages.send and users.drafts.send: the message is kept in the account's Sent (labels SENT) with every
        header it carried. `s.send_faults[email]` scripts what Gmail does ({mode, status, count}): refuse (a 4xx, not
        sent), error_before (a 5xx, not sent), error_after (a 5xx, but sent: the answer is lost), ok."""
        who, denial = await authorize(request, COMPOSE, 'send')
        if denial:
            return denial
        body = await request.json()
        with s.lock:
            fault = s.send_faults.get(who) or {}
            mode, left = 'ok', fault.get('count')
            if fault and (left is None or left > 0):
                mode = fault['mode']
                if left is not None:
                    fault['count'] = left - 1
        s._log(grant_type='send', endpoint='drafts' if from_draft else 'messages', outcome=mode,
               sub=next((a.sub for a in s.accounts.values() if a.email == who), ''))
        if mode == 'refuse':
            status = int(fault.get('status', 400))
            return JSONResponse({'error': {'code': status, 'message': 'The send was refused.', 'status': 'FAILED_PRECONDITION',
                                           'errors': [{'message': 'refused', 'domain': 'global', 'reason': 'failedPrecondition'}]}}, status)
        if mode == 'error_before':
            return JSONResponse({'error': {'code': 503, 'message': 'Backend Error', 'status': 'UNAVAILABLE'}}, 503)
        with s.lock:
            drafts = s.drafts.get(who, {})
            if from_draft:
                draft = drafts.get(str(body.get('id') or ''))
                if draft is None:
                    return not_found()
                raw, thread = draft['raw'], draft['threadId']
            else:
                raw, thread = body.get('raw'), body.get('threadId')
        if not isinstance(raw, str):
            return bad_request('A raw MIME message is required.')
        try:
            message = BytesParser(policy=policy.default).parsebytes(unb64(raw))
        except ValueError:
            return bad_request('Invalid MIME message.')
        if not message.get('To') or not message.get('Subject'):
            return bad_request('Recipient address required.')
        from uuid import uuid4
        mid = uuid4().hex[:16]
        text = message.get_body(('plain',))
        stored = {'id': mid, 'thread': thread or mid, 'from': who, 'to': str(message['To']), 'cc': str(message.get('Cc') or ''),
                  'subject': str(message['Subject']), 'body': text.get_content() if text is not None else '',
                  'labels': ['SENT'], 'date': s.now(), 'message_id': f'<{mid}@standin.example>',
                  'in_reply_to': str(message.get('In-Reply-To') or ''), 'references': str(message.get('References') or ''),
                  'extra_headers': {name: str(message[name]) for name in message.keys() if name.lower().startswith('x-')}}
        with s.lock:
            s.mail.setdefault(who, []).append(stored)
            s.sent.setdefault(who, []).append(raw)
            if from_draft:
                drafts.pop(str(body.get('id') or ''), None)
        if mode == 'error_after':
            return JSONResponse({'error': {'code': 503, 'message': 'Backend Error', 'status': 'UNAVAILABLE'}}, 503)
        return JSONResponse({'id': mid, 'threadId': stored['thread'], 'labelIds': ['SENT'],
                             'internalDate': str(int(stored['date'] * 1000))})

    @api.post(gmail + '/drafts/send')
    async def send_draft(request: Request):
        return await send(request, True)

    @api.post(gmail + '/messages/send')
    async def send_message(request: Request):
        return await send(request, False)

    @api.post('/_standin/send-fault')
    async def send_fault(request: Request):
        """Script the next sends of an account: {email, mode (ok, refuse, error_before, error_after), status, count};
        {email, clear: true} clears."""
        body = await request.json()
        with s.lock:
            if body.get('clear'):
                s.send_faults.pop(body['email'], None)
            else:
                s.send_faults[body['email']] = {'mode': body['mode'], 'status': body.get('status', 400),
                                                'count': body.get('count')}
        return {'ok': True}

    @api.get('/_standin/sent')
    async def sent(email: str):
        with s.lock:
            return {'sent': [dict(m) for m in s.mail.get(email, []) if 'SENT' in m.get('labels', ())],
                    'raw': list(s.sent.get(email, []))}

    @api.get(calendar + '/users/me/calendarList')
    async def calendars(request: Request):
        who, denial = await authorize(request, CALENDAR_LIST, 'calendar')
        if denial:
            return denial
        return JSONResponse({'kind': 'calendar#calendarList', 'items': [{'id': who}]})

    @api.get(calendar + '/calendars/{cid}/events')
    async def events(cid: str, request: Request):
        who, denial = await authorize(request, CALENDAR_READ, 'calendar')
        if denial:
            return denial
        target = who if cid == 'primary' else cid.lower()
        role = 'owner' if who == target else s.calendar_shares.get((who, target))
        if not role:
            return not_found()
        # Google's accessRole 'none' (a calendar in the list that gives no access): an answer with no events
        items = [] if role == 'none' else list(s.events.get(target, {}).values())
        lo = request.query_params.get('timeMin')
        hi = request.query_params.get('timeMax')
        if lo:
            items = [e for e in items if instant(e['end']) > datetime.fromisoformat(lo)]
        if hi:
            items = [e for e in items if instant(e['start']) < datetime.fromisoformat(hi)]
        items.sort(key=lambda e: instant(e['start']))
        return JSONResponse({'accessRole': role, **page(request, 'items', items)})

    @api.post(calendar + '/calendars/{cid}/events')
    async def insert_event(cid: str, request: Request):
        who, denial = await authorize(request, CALENDAR_WRITE, 'calendar_insert')
        if denial:
            return denial
        if cid not in ('primary', who):
            return not_found()
        event = await request.json()
        eid = event.get('id') or ''
        if not EVENT_ID.fullmatch(eid) or 'attendees' in event or request.query_params.get('sendUpdates') != 'none':
            return bad_request('A valid id and a block with no attendees or updates are required.')
        try:
            if instant(event['end']) <= instant(event['start']):
                return bad_request('The event must end after it starts.')
        except (KeyError, ValueError):
            return bad_request('Invalid event dates.')
        with s.lock:
            items = s.events.setdefault(who, {})
            if eid in items:
                return JSONResponse({'error': {'code': 409, 'status': 'ALREADY_EXISTS'}}, 409)
            items[eid] = event = {**event, 'htmlLink': f'https://www.google.com/calendar/event?eid={eid}'}
        return JSONResponse(event)

    @api.get(calendar + '/calendars/{cid}/events/{eid}')
    async def get_event(cid: str, eid: str, request: Request):
        who, denial = await authorize(request, CALENDAR_READ, 'calendar_get', eid)
        if denial:
            return denial
        if cid not in ('primary', who):
            return not_found()
        event = s.events.get(who, {}).get(eid)
        return JSONResponse(event) if event else not_found()

    @api.patch(calendar + '/calendars/{cid}/events/{eid}')
    async def patch_event(cid: str, eid: str, request: Request):
        """events.patch: what is sent is merged into the event, a null takes a field out. An event says when it is by a
        day or by an hour, never by both."""
        who, denial = await authorize(request, CALENDAR_WRITE, 'calendar_patch', eid)
        if denial:
            return denial
        change = await request.json()
        with s.lock:
            event = s.events.get(who, {}).get(eid) if cid in ('primary', who) else None
            if event is None:
                return not_found()
            merged = dict(event)
            for key, value in change.items():
                merged[key] = {k: v for k, v in {**(event.get(key) or {}), **value}.items() if v is not None} \
                    if isinstance(value, dict) else value
            if any(('date' in merged[k]) == ('dateTime' in merged[k]) for k in ('start', 'end')) \
                    or request.query_params.get('sendUpdates') != 'none' or instant(merged['end']) <= instant(merged['start']):
                return bad_request('Invalid start or end time.')
            s.events[who][eid] = merged
        return JSONResponse(merged)

    @api.delete(calendar + '/calendars/{cid}/events/{eid}')
    async def delete_event(cid: str, eid: str, request: Request):
        who, denial = await authorize(request, CALENDAR_WRITE, 'calendar_delete', eid)
        if denial:
            return denial
        if cid not in ('primary', who) or s.events.get(who, {}).pop(eid, None) is None:
            return not_found()
        return Response(status_code=204)

    @api.post(calendar + '/freeBusy')
    async def free_busy(request: Request):
        who, denial = await authorize(request, FREE_BUSY, 'free_busy')
        if denial:
            return denial
        body = await request.json()
        lo, hi = datetime.fromisoformat(body['timeMin']), datetime.fromisoformat(body['timeMax'])
        results = {}
        for item in body.get('items', ()):
            cid = item['id']
            target = who if cid == 'primary' else cid
            if target != who and s.calendar_shares.get((who, target)) in (None, 'none'):
                results[cid] = {'errors': [{'domain': 'global', 'reason': 'notFound'}]}
                continue
            spans = []
            for event in s.events.get(target, {}).values():
                if event.get('transparency') == 'transparent' or event.get('status') == 'cancelled':
                    continue
                start, end = max(lo, instant(event['start'])), min(hi, instant(event['end']))
                if start < end:
                    spans.append({'start': start.isoformat(), 'end': end.isoformat()})
            results[cid] = {'busy': spans}
        return JSONResponse({'calendars': results})

    @api.post('/_standin/draft-edit')
    async def edit_draft(request: Request):
        """A person edits a draft in Gmail. Whether Gmail keeps a custom header after a web edit is open until
        switch-on day, so the default is the case where it does: every header stays and only the text (and To or
        Subject when given) changes, so only the edit hash tells the edited draft apart. `rebuild: true` is the other
        case: the message is written again without Kalmex's header."""
        body = await request.json()
        with s.lock:
            draft = s.drafts[body['email']][body['id']]
            message = BytesParser(policy=policy.default).parsebytes(unb64(draft['raw']))
            if body.get('rebuild'):
                del message['X-Kalmex-Draft']
            for header in ('To', 'Subject'):
                if body.get(header.lower()):
                    message.replace_header(header, body[header.lower()])
            if body.get('text') is not None:
                message.set_content(body['text'])
            draft['raw'] = b64(message.as_bytes())
        return {'edited': True}

    @api.get('/_standin/drafts')
    async def drafts(email: str):
        with s.lock:
            return {'drafts': [{**draft, 'draftId': did}
                               for did, draft in s.drafts.get(email, {}).items()]}

    @api.get('/_standin/calendar-events')
    async def calendar_events(email: str):
        return {'events': list(s.events.get(email, {}).values())}

    @api.post('/_standin/seed-google-content')
    async def seed(request: Request):
        body = await request.json()
        who = body['email']
        with s.lock:
            s.mail[who] = body.get('mail', [])
            s.events[who] = {event['id']: event for event in body.get('events', ())}
        return {'mail': len(s.mail[who]), 'events': len(s.events[who])}
