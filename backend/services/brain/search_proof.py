"""Answer evidence from connector results. Never parse the answer or take links from tool arguments."""
from __future__ import annotations

import base64
import ipaddress
import json
import logging
import zlib
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.parse import quote

from services.agent.trusted_links import address_of

logger = logging.getLogger(__name__)


def title(value):
    return ' '.join(str(value or '').replace('\x00', '').split())[:300]


def address(value):
    if isinstance(value, str) and value.lower().startswith(('https://', 'http://')):
        got = address_of(value)
        if got:
            from services import page_reader
            try:
                page_reader.opened(got.text())
                try:
                    literal = ipaddress.ip_address(got.host.strip('[]'))
                except ValueError:
                    # Reject alternative numeric forms interpreted by browsers as IP addresses.
                    if got.host.split('.')[-1].isdigit() or '.' not in got.host:
                        return None
                else:
                    page_reader.urlguard.check_address(str(literal), allow_local=False)
                return got.text()
            except (page_reader.PageRefused, page_reader.urlguard.UnsafeUrl, ValueError):
                return None


def search(query, pages):
    from services.web_search import source_trust
    kept = {}
    for row in pages:
        url = address(row.get('url')) if isinstance(row, dict) else None
        if url and source_trust(url) != 'deny':
            kept.setdefault(url, {'url': url, 'title': title(row.get('title'))})
    return {'query': query, 'pages': list(kept.values())}


def public(rows):
    """Allow only query/result pairs. A direct page could have come from a private message."""
    return [search(r['query'], r['pages']) for r in rows if isinstance(r, dict)
            and isinstance(r.get('query'), str) and isinstance(r.get('pages'), list)]


def chunks(rows):
    """Keep each lookup.done below the note limit, including jsonb overhead."""
    for row in rows:
        if 'pages' not in row:
            yield row
            continue
        part = {'query': row['query'], 'pages': []}
        for page in row['pages']:
            if len(json.dumps([part, page], ensure_ascii=False).encode()) > 5800:
                yield part
                part = {'more': True, 'pages': []}
            part['pages'].append(page)
        yield part


@dataclass(frozen=True)
class Reader:
    """Who opens the sources of which request. It runs no tool, so it carries no fact of the business."""
    workspace_id: str
    person_id: str | None
    conversation_id: str
    turn_id: str | None = None
    client: Any = field(default=None, repr=False)

    def require_client(self):
        if self.client is None:
            raise RuntimeError('Opening a source needs a database client.')
        return self.client


SEALED_AT_ONCE = 3600         # bytes of one sealed list: under the limit of a note once sealed


def private(ctx, data) -> list[dict]:
    """Which mails, events or file one read gave, sealed: ids and titles, never their text. A long list is several rows."""
    from services.vault import seal_resume
    items = []
    for kind, rows, field in [('mail', [data.get('message'), *(data.get('messages') or [])], 'subject'),
                              ('calendar', data.get('events') or [], 'summary')]:
        for row in rows:
            if isinstance(row, dict) and row.get('id') and row.get(field):
                items.append({'kind': kind, 'id': row['id'], 'title': title(row[field])})
    if data.get('attachment'):
        items.append({'kind': 'file', 'id': data['attachment']})
    parts, size = [], 0
    for item in items:
        more = len(json.dumps(item))
        if not parts or size + more > SEALED_AT_ONCE:
            parts.append([])
            size = 0
        parts[-1].append(item)
        size += more
    return [{'sealed': seal_resume(ctx.workspace_id, 'request', ctx.turn_id, 'proof',
                                   {'owner': ctx.person_id, 'items': part})} for part in parts]


def visible(ctx, row):
    """Recheck the author, current service and exact account, even on replay. Fail closed."""
    from services.vault import open_resume
    from services.connectors import google_tools, store, use
    from services.agent.connectors import _source_row
    from services.storage_bucket import BUCKET
    out, accounts = [], {}
    try:
        data = open_resume(ctx.workspace_id, 'request', ctx.turn_id, 'proof', row['sealed'])
        if not ctx.person_id or data['owner'] != ctx.person_id:
            return []
        for item in data['items']:
            kind = item['kind']
            if kind == 'file':
                file = _source_row(ctx, item['id'])
                path = 'sources/' + ctx.workspace_id + '/' + file['sha256']
                link = ctx.client.storage.from_(BUCKET).create_signed_url(path, 300)
                out.append({'title': title(file['name']), 'url': link['signedURL'], 'kind': kind})
                continue
            if kind not in accounts:
                accounts[kind] = {str(r['id']): store.called(r) for r in google_tools.connections(ctx, kind)
                                  if use.state(r, kind) == 'connected'}
            account, _, key = item['id'].partition(':')
            if account not in accounts[kind] or not key:
                continue
            name = accounts[kind][account]
            if kind == 'mail':
                url = 'https://mail.google.com/mail/u/?authuser=' + quote(name, safe='') + '#all/' + quote(key, safe='')
            else:
                eid = base64.urlsafe_b64encode(f'{key} {name}'.encode()).decode().rstrip('=')
                url = 'https://calendar.google.com/calendar/event?eid=' + eid
            out.append({'kind': kind, 'title': item['title'], 'url': url})
    except Exception as exc:
        logger.debug('Source no longer available: %s', type(exc).__name__)
    return out


def opened(url, name='', reason=None):
    url = address(url)
    if url:
        return {'refused': url, 'reason': reason} if reason else {'read': url, 'title': title(name)}


def searches(value):
    return value.get('search_proof') or [search(value['query'], value['results'])]


def work(cp, ctx):
    """The leased checkpoint has full research even if the model saw only a short excerpt."""
    from services.agent.trusted_links import TrustedLinks, search_links
    from services.agent.work_read import OWN_WORDS
    from services.agent.tools import BY_NAME
    rows = []
    for result in cp.get('research') or []:
        if result.get('searched') and (search_links(result) or not result.get('results')):
            rows.extend(searches(result))
        elif result.get('searched') and result.get('results'):
            # A long page's model excerpt can be cut in the checkpoint. Its full research row is authoritative.
            page = result['results'][0]
            if row := opened(page.get('url'), page.get('title')):
                rows.append(row)
    ledger = TrustedLinks.load(cp.get('links') or [], same_work=True)
    for message in cp.get('messages') or []:
        for p in message.get('parts') or []:
            if p.get('t') != 'result':
                continue
            try:
                body = json.loads(p['content'])
            except (TypeError, ValueError):
                continue
            if not isinstance(body, dict) or body.get('source_tool') != p.get('name'):
                continue
            data = body.get('data') or {}
            if not isinstance(data, dict):
                continue
            spec = BY_NAME.get(p.get('name'))
            if not spec or spec.kind != 'read':
                continue
            if spec.ability == 'read_page':
                if body.get('available'):
                    row = opened(data.get('url') or data.get('source_pointer'), data.get('title'))
                else:
                    args = (cp.get('accepted') or {}).get(p.get('id')) or {}
                    reason = body.get('reason')
                    row = opened(ledger.opens(args.get('url')), reason=reason) if reason in OWN_WORDS else None
                if row and row not in rows:
                    rows.append(row)
            elif ctx and body.get('available'):
                rows.extend(private(ctx, data))
    return rows


def unpack(value):
    if not isinstance(value, str):
        return []
    try:
        reader = zlib.decompressobj()
        raw = reader.decompress(base64.b64decode(value), 2_000_000)
        return json.loads(raw) if reader.eof else []
    except (ValueError, zlib.error):
        return []


def chat(ctx, value, research):
    if research:
        return searches(research)
    if isinstance(value, dict):
        return private(ctx, value)
    return private(ctx, {'attachment': getattr(value, 'attachment', None)})


def present(ctx, rows):
    shown = []
    for row in rows:
        if 'sealed' in row:
            shown.extend(visible(ctx, row))
        else:
            shown.append(row)
    return shown


def display(event):
    """Only give the screen the names available to this viewer."""
    data = event['data']
    asked = data.get('asked') or {}
    notes = data.get('notes') or []
    if event['type'] == 'lookup.done' and 'proof' in asked:
        rows = [asked['proof']]
        data = {**data, 'asked': {k: v for k, v in asked.items() if k != 'proof'}}
    elif event['type'] == 'answer.committed' and data.get('written_by') == 'work':
        proof = next((n['search_proof'] for n in notes if isinstance(n, dict) and 'search_proof' in n), None)
        if not proof:
            return event
        rows = unpack(proof)
        data = {**data, 'notes': [n for n in notes if not isinstance(n, dict) or 'search_proof' not in n]}
    else:
        return event
    # A chat may stay open while access changes. Keep private names off the stream altogether.
    shown = [{'maps': True} if 'maps' in r else {'private': True} if 'sealed' in r else r
             for r in rows if isinstance(r, dict)]
    if event['type'] == 'lookup.done':
        data['asked']['evidence'] = shown
    else:
        data['notes'].append({'evidence': shown})
    return {**event, 'data': data}


ENDED = ('stopped', 'failed')         # work that ended without its result: stopped, failed, or cut off at its cost limit


def unfinished(client, ws, person, *, work_item=None, request=None, chat=None):
    """What a work that ended without its result had already found: its searches and the pages, mails, events and files
    it read, from its own saved state. Nothing is copied anywhere: the state is opened when somebody looks, with their
    own client, so a chat they may not read, a mailbox that is not theirs and a work a forget reached give nothing."""
    from services.brain.model_feed import visible_ids
    from services.vault import open_resume
    column, value = ('id', work_item) if work_item else ('request_id', request)
    rows = (client.table('kalmex_work_items').select('id,request_id,conversation_id,author_id,reason_code,checkpoint')
            .eq('user_id', str(ws)).eq(column, str(value)).in_('state', ENDED).limit(1).execute().data or [])
    if chat and rows and str(rows[0]['conversation_id']) != str(chat):
        return []
    if not rows or not rows[0].get('checkpoint') or rows[0].get('reason_code') == 'forgotten':
        return []
    item = rows[0]
    if str(item['id']) not in visible_ids(client, ws, 'work', [item['id']]):
        return []
    by = Reader(str(ws), str(item['author_id']), str(item['conversation_id']), turn_id=str(item['request_id']), client=client)
    try:
        found = work(open_resume(str(ws), 'work', str(item['id']), 'checkpoint', item['checkpoint']), by)
    except Exception as exc:  # noqa: BLE001 - a state that cannot be opened shows nothing; the type only
        logger.warning('What an unfinished work found could not be opened: %s', type(exc).__name__)
        return []
    return present(replace(by, person_id=str(person) if person else None), found)


def private_for(record, rid, person):
    if not person:
        return []
    ctx = Reader(record.workspace_id, person, record.cid, turn_id=rid, client=record.client)
    events = record._rows(record.client.table('kalmex_request_events').select('type,data')
                          .eq('user_id', record.workspace_id).eq('conversation_id', record.cid)
                          .eq('request_id', rid).in_('type', ['lookup.done', 'answer.committed']).order('seq'))
    rows = []
    for event in events:
        data = event['data']
        if event['type'] == 'lookup.done':
            rows.append((data.get('asked') or {}).get('proof') or {})
        elif data.get('written_by') == 'work':
            for note in data.get('notes') or []:
                if isinstance(note, dict) and 'search_proof' in note:
                    rows.extend(unpack(note['search_proof']))
    shown = present(ctx, [r for r in rows if isinstance(r, dict) and 'sealed' in r])
    for row in rows:
        if isinstance(row, dict) and 'maps' in row:
            from services.agent import maps
            try:
                shown.extend(maps.replay(ctx, row))
            except Exception as exc:
                logger.warning('Maps proof unavailable: %s', type(exc).__name__)
    return shown


def shared(rows):
    """Only pages returned by searches may carry read status into a shared result."""
    groups = public(rows)
    urls = {page['url'] for group in groups for page in group['pages']}
    from services.agent.work_read import OWN_WORDS
    for row in rows:
        if not isinstance(row, dict):
            continue
        if row.get('read') in urls:
            groups.append({'read': row['read']})
        if row.get('refused') in urls and row.get('reason') in OWN_WORDS:
            groups.append({'refused': row['refused'], 'reason': row.get('reason')})
    return groups
