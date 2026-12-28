"""Test doubles of the agent runtime. Not a test file; production never loads it.

  FakeWorld / FakeConnectors   a fictional business's mailbox, calendar, payments, social accounts, drive, CRM,
                               projects, web search and maps (backend/tests/agent_world.py), answering every tool;
                               outward actions are recorded with their idempotency key (done once per key); any
                               tool can be made to fail; with `remote` the actions go to an HTTP counter in the test
                               process, so a worker in another process can be killed and counted. Every action
                               answers as a provider does (an id, a time and its word: "sent" for a send, "done"
                               for the rest; `world.answers[tool]` scripts another word, or none), and `act`
                               returns the typed result read from that answer
"""
from __future__ import annotations

import asyncio
import copy
import dataclasses
import json
import re
import threading
import time
import uuid
from typing import Any, Callable

import httpx

from services.agent.connectors import ActResult, Connectors, NotConnected, ToolContext, ToolFailed, outcome_of
from services.agent.tools import BY_NAME
from services.ai.types import Message, Response, Text, ToolCall, Usage


# ------------------------------------------------------------------ the fake business

class FakeWorld:
    def __init__(self, data: dict | None = None):
        if data is None:
            from tests.agent_world import WORLD
            data = WORLD
        self.data = copy.deepcopy(data)
        self.actions: list[dict] = []          # every outward action done (one per key)
        self.calls: list[tuple[str, dict]] = []
        self.failures: dict[str, str] = {}     # tool -> 'error' | 'timeout' | 'not_connected'
        self.answers: dict[str, dict] = {}     # tool -> what the provider says of an action instead of its usual word
        self.lock = threading.Lock()
        # the rows of the business's records that a person wrote: every row the fixture starts with was written by
        # the owner (WRITER) at WRITTEN. A row written later is a person's only when a test says so (`written_by`);
        # a task Kalmex creates is added without a writer, as the live task list keeps it
        self.person_rows: dict[tuple[str, str], tuple[str, str]] = {}
        for collection in PERSON_COLLECTIONS.values():
            for row in self.data.get(collection[0]) or []:
                self.written_by(collection[0], row.get('id'))

    def written_by(self, collection: str, row_id, person: str = '', at: str = '') -> None:
        """A person of the business wrote this row (created or last edited it)."""
        self.person_rows[(collection, str(row_id))] = (person or WRITER, at or WRITTEN)

    def count(self, tool: str | None = None) -> int:
        return len([a for a in self.actions if tool is None or a['tool'] == tool])


# the fixture's owner as the writer of its records, and when (before the fixture's clock)
WRITER = 'person-daniel-oren'
WRITTEN = '2026-10-01T09:00:00+02:00'
# records reader -> (the fixture's collection, the key of its rows in the reader's result)
PERSON_COLLECTIONS = {'search_crm': ('crm', 'matches'), 'get_tasks': ('tasks', 'tasks'),
                      'get_projects': ('projects', 'projects'), 'get_invoices': ('invoices', 'invoices'),
                      'get_payments': ('payments', 'payments'), 'get_calendar': ('calendar', 'events')}


def _words(text: str) -> set:
    return {w for w in re.findall(r'[\w֐-׿]+', (text or '').lower()) if len(w) > 1}


def _search(items: list[dict], query: str, fields=('title', 'snippet', 'tags'), limit: int = 6) -> list[dict]:
    q = _words(query)
    scored = []
    for it in items:
        text = ' '.join(str(it.get(f, '')) for f in fields)
        hit = len(q & _words(text))
        if hit:
            scored.append((hit, it))
    scored.sort(key=lambda p: -p[0])
    return [dict(it) for _, it in scored[:limit]]


class FakeConnectors(Connectors):
    name = 'fake'

    def __init__(self, world: FakeWorld | None = None, *, remote: str | None = None, delay: float = 0.0):
        self.world = world or FakeWorld()
        self.remote = remote
        self.delay = delay

    async def call(self, tool: str, args: dict, ctx: ToolContext) -> Any:
        w = self.world
        with w.lock:
            w.calls.append((tool, dict(args)))
        how = w.failures.get(tool)
        if self.delay and not self.remote:
            await asyncio.sleep(self.delay)
        if how == 'timeout':
            raise asyncio.TimeoutError()
        if how == 'not_connected':
            raise NotConnected('This account is not connected.')
        if how:
            raise ToolFailed(how if how != 'error' else 'the service answered with an error (503)')
        d = w.data
        if tool == 'search_email':
            q = str(args.get('query') or '')
            mails = d['emails']
            if q.strip():
                found = _search(mails, q, ('from', 'subject', 'snippet', 'tags'), limit=10)
                mails = found or []
            if args.get('unread_only'):
                mails = [m for m in mails if m.get('unread')]
            return {'messages': [{k: v for k, v in m.items() if k != 'body'} for m in mails][:int(args.get('limit') or 20)]}
        if tool == 'read_email':
            for m in d['emails']:
                if m['id'] == args.get('id'):
                    return m
            raise ToolFailed('no e-mail with this id')
        if tool == 'get_calendar':
            s, e = str(args.get('start') or '')[:10], str(args.get('end') or '9999')[:10]
            return {'events': [ev for ev in d['calendar'] if s <= ev['start'][:10] <= e] or [],
                    'window': [s, e]}
        if tool == 'get_free_busy':
            person = str(args.get('person') or '').lower()
            busy = d['calendar']
            other = next((v for k, v in d['free_busy'].items() if k in person or (person and person in k)), None)
            return {'owner_busy': [{'start': ev['start'], 'end': ev['end']} for ev in busy],
                    'other': other if other is not None else {'shared': False, 'note': 'this person does not share a calendar'}}
        if tool == 'get_payments':
            return {'payments': d['payments']}
        if tool == 'get_invoices':
            inv = d['invoices']
            if args.get('status'):
                inv = [i for i in inv if i['status'] == args['status']] or inv
            return {'invoices': inv}
        if tool == 'get_social_metrics':
            return d['social_metrics']
        if tool == 'get_recent_posts':
            p = str(args.get('platform') or '').lower()
            return {'posts': [x for x in d['posts'] if not p or x['platform'].lower() == p]}
        if tool == 'get_business_profile':
            return d['profile']
        if tool == 'list_folder':
            f = str(args.get('folder') or '').strip().strip('/').lower()
            for name, files in d['folders'].items():
                if name.lower() == f or f in name.lower():
                    return {'folder': name, 'files': files}
            raise ToolFailed('no such folder')
        if tool == 'search_documents':
            return {'documents': [{k: v for k, v in x.items() if k != 'pages'}
                                  for x in _search(d['documents'], str(args.get('query') or ''), ('title', 'tags', 'snippet'))]}
        if tool == 'read_document':
            did = str(args.get('id') or '')
            for x in d['documents'] + d.get('attachments_docs', []):
                if x['id'] == did:
                    return x
            raise ToolFailed('no document with this id')
        if tool == 'get_financials':
            return d['financials']
        if tool == 'get_sales_summary':
            return d['sales']
        if tool == 'search_crm':
            q = str(args.get('query') or '')
            return {'matches': _search(d['crm'], q, ('name', 'company', 'email', 'tags'))}
        if tool == 'get_projects':
            return {'projects': d['projects']}
        if tool == 'get_tasks':
            return {'tasks': d['tasks']}
        if tool == 'get_weather':
            city = str(args.get('city') or '').strip()
            for name, fc in d['weather'].items():
                if name.lower() in city.lower() or city.lower() in name.lower() or city in fc.get('names', []):
                    return {'city': name, 'days': fc['days'][:max(1, int(args.get('days') or 2))]}
            if not city:
                raise ToolFailed('no city given')
            # any other city gets a forecast made from its name (the same name, the same forecast)
            import hashlib
            n = int(hashlib.sha256(city.lower().encode('utf-8')).hexdigest()[:8], 16)
            sky = ['sunny', 'partly cloudy', 'clouds and light showers', 'windy and dry'][n % 4]
            return {'city': city, 'days': [{'date': '2026-10-29', 'day': 'Thursday', 'high_c': 20 + n % 9,
                                            'low_c': 12 + n % 6, 'summary': sky, 'rain_chance': (n // 7) % 90}]}
        if tool == 'web_search':
            results = _search(d['web'], str(args.get('query') or ''), ('title', 'snippet', 'tags'))
            return {'query': args.get('query'), 'results': [{k: r[k] for k in ('title', 'url', 'snippet') if k in r}
                                                            for r in results], 'checked_at': d['now']}
        if tool == 'browse_page':
            url = str(args.get('url') or '').rstrip('/')
            for r in d['web']:
                if r['url'].rstrip('/') == url:
                    return {'url': r['url'], 'title': r['title'], 'content': r.get('content', r['snippet']),
                            'checked_at': d['now']}
            raise ToolFailed('the page could not be opened (404)')
        if tool == 'maps_lookup':
            place = str(args.get('place') or '')
            found = _search(d['places'], place + ' ' + str(args.get('from') or ''), ('name', 'tags', 'address'), 3)
            if not found:
                raise ToolFailed('no such place found')
            return {'places': found}
        if tool in ('read_image', 'read_video', 'transcribe_audio', 'transcribe_recording'):
            for a in d['attachments']:
                if a['id'] == args.get('id'):
                    return {'id': a['id'], **a['content']}
            raise ToolFailed('no attached file with this id')
        if tool == 'recall':
            return {'facts': [f for f in d.get('memory', []) if _words(f['fact']) & _words(str(args.get('query')))],
                    'complete': False}
        if tool == 'remember':
            return {'saved': True, 'id': 'fact-' + uuid.uuid4().hex[:6]}
        if tool == 'draft_message':
            return {'draft_id': 'draft-' + uuid.uuid4().hex[:6], 'draft': dict(args), 'sent': False}
        if tool == 'create_image':
            return {'id': 'img-' + uuid.uuid4().hex[:6], 'description': args.get('description'), 'status': 'draft'}
        if tool == 'edit_video':
            ids = args.get('video_ids') or []
            return {'id': 'vid-' + uuid.uuid4().hex[:6], 'length_seconds': int(args.get('length_seconds') or 28),
                    'from': ids, 'music': 'licensed library: "Workshop Morning" (royalty free)', 'status': 'draft'}
        if tool == 'create_document':
            version = 2 if args.get('update_of') else 1
            return {'id': args.get('update_of') or 'doc-' + uuid.uuid4().hex[:6], 'version': version,
                    'link': f"https://drive.example.com/d/{uuid.uuid4().hex[:8]}", 'format': args.get('format') or 'doc'}
        if tool == 'create_spreadsheet':
            return {'id': 'sheet-' + uuid.uuid4().hex[:6], 'link': f"https://sheets.example.com/s/{uuid.uuid4().hex[:8]}"}
        if tool == 'prepare_payment_details':
            return {'details': dict(args), 'paid': False}
        raise NotConnected(f'{tool} is not part of the fake business')

    def person_records(self, tool: str, value: Any, ctx: ToolContext) -> list:
        """The rows of a reader's result that a person of the fixture wrote, with who and when. The business profile
        is the owner's own settings; the free and busy times of someone else are not a record of the business."""
        from services.agent.owner_word import PersonRecord
        w = self.world
        if tool == 'get_business_profile' and isinstance(value, dict):
            return [PersonRecord(tool, 'profile', WRITER, WRITTEN, value)]
        if tool not in PERSON_COLLECTIONS or not isinstance(value, dict):
            return []
        collection, key = PERSON_COLLECTIONS[tool]
        out = []
        for row in value.get(key) or []:
            who = w.person_rows.get((collection, str(row.get('id')))) if isinstance(row, dict) else None
            if who:
                out.append(PersonRecord(tool, str(row.get('id')), who[0], who[1], row))
        return out

    @staticmethod
    def _typed(tool: str, answer) -> ActResult:
        """The typed result of a provider's answer: its outcome is read from the answer, by the tool's kind."""
        spec = BY_NAME.get(tool)
        return ActResult(outcome_of(spec.kind if spec else '', answer), answer)

    async def prepare_mail(self, args: dict, ctx: ToolContext) -> dict:
        """What the live set reads from Gmail before a send's card, from the fixture's mailbox: the mailbox it
        goes from, the addresses (with none given, the sender of the e-mail answered) and the subject."""
        from email.utils import getaddresses
        if self.world.failures.get('prepare_mail') == 'not_connected':
            raise NotConnected('Connect Gmail in Settings so Kalmex can send e-mail, then ask again.')
        reply_to = str(args.get('reply_to') or '')
        mail = next((m for m in self.world.data.get('emails') or [] if m.get('id') == reply_to), None) if reply_to else None
        if reply_to and mail is None:
            raise ToolFailed('The e-mail this answers could not be found.')
        trusted = [a.lower() for _, a in getaddresses([str((mail or {}).get('from') or '')]) if '@' in a]
        to = [str(a).strip().lower() for a in args.get('to') or [] if str(a).strip()] or trusted
        for value in (*to, *(args.get('cc') or ()), args.get('subject') or ''):
            if re.search(r'[\x00-\x1f]', str(value)):
                raise ToolFailed('A header holds a line break, so nothing was sent.')
        if any('@' not in a for a in to):
            raise ToolFailed('An e-mail goes to addresses, never to a name alone.')
        default = ('Re: ' + str(mail.get('subject') or '')) if mail else ''
        subject = str(args.get('subject') or '') or default
        if not to or not subject:
            raise ToolFailed('A new e-mail needs an address and a subject.')
        return {'from': 'daniel@business.example', 'to': list(dict.fromkeys(to)),
                'cc': [str(a).strip().lower() for a in args.get('cc') or [] if str(a).strip()],
                'subject': subject, 'default_subject': default, 'trusted': sorted(set(trusted)), 'reply_to': reply_to}

    async def act(self, tool: str, content: dict, key: str, ctx: ToolContext) -> ActResult:
        from services.usage.tags import explicit
        w = self.world
        how = w.failures.get(tool)
        if how:
            raise ToolFailed(how if how != 'error' else 'the service answered with an error (503)')
        if self.remote:          # the S11 tests' fake provider (db/tests/s11_fakes.py): one effect per key
            async with httpx.AsyncClient(timeout=10) as c:
                r = await c.post(self.remote + '/send', json={'key': key, 'tool': tool, 'delay': self.delay})
            if r.status_code >= 500:
                raise ToolFailed(f'the service answered {r.status_code}')
            r.raise_for_status()
            return self._typed(tool, r.json())
        with w.lock:
            for a in w.actions:
                if a['key'] == key:
                    return self._typed(tool, a['receipt'])
            spec = BY_NAME.get(tool)
            said = w.answers.get(tool, {'status': 'sent' if spec and spec.kind in ('send', 'pay') else 'done'})
            receipt = {'id': f'{tool}-{len(w.actions) + 1}', 'at': time.time(), **said}
            w.actions.append({'tool': tool, 'key': key, 'content': copy.deepcopy(content), 'receipt': receipt,
                              'workspace': ctx.workspace_id, 'tags': explicit()})
            if tool == 'create_task':
                # on the task list from now on, written by Kalmex: no person is its writer
                w.data['tasks'].append({'id': receipt['id'], 'title': str(content.get('title') or ''),
                                        'owner': str(content.get('assignee') or ''), 'due': str(content.get('due') or ''),
                                        'note': str(content.get('note') or ''), 'created_by': 'kalmex'})
            return self._typed(tool, receipt)

    async def lookup(self, tool: str, key: str, ctx: ToolContext) -> ActResult | None:
        if self.remote:
            async with httpx.AsyncClient(timeout=10) as c:
                r = await c.get(self.remote + '/lookup/' + key)
            return self._typed(tool, r.json()) if r.status_code == 200 else None
        for a in self.world.actions:
            if a['key'] == key:
                return self._typed(tool, a['receipt'])
        return None


# ------------------------------------------------------------------ a scripted model (offline)

def response(text: str = '', calls=(), *, cost: float = 0.0005, model: str = 'claude-haiku-5-5') -> Response:
    parts = tuple([Text(text)] if text else []) + tuple(calls)
    return Response(provider='anthropic', model=model, model_version=model, id='scripted', text=text,
                    tool_calls=tuple(calls), json=None, finish_reason='tool_calls' if calls else 'stop',
                    usage=Usage(input_tokens=1200, output_tokens=80), message=Message('assistant', parts),
                    cost_usd=cost, first_token_seconds=0.2, total_seconds=0.4)


def call(name: str, **arguments) -> ToolCall:
    return ToolCall('call_' + uuid.uuid4().hex[:8], name, arguments)


def scope_after(question: str = '', *records: str, **kw):
    """The scope of a work that was asked `question` and read `records`."""
    from services.agent.evidence import ladder
    return ladder.Scope(question=question, sources=(question, *records), business=bool(records), **kw)


def accepted(tc: ToolCall, question: str = '') -> ToolCall:
    """A tool call as the runtime's dispatch hands it to the gate (services/agent/runtime.py): its arguments through
    the one acceptor (services/ai/arguments.py), the model's sealed words released or checked by kind."""
    import asyncio
    import dataclasses
    from services.ai.arguments import accept
    args = asyncio.run(accept(tc.name, dict(tc.arguments or {}), question=question, scope=scope_after(question)))
    assert args is not None, f'the acceptor refused the fixture call {tc.name}'
    return dataclasses.replace(tc, arguments=args)


class ScriptedModel:
    """A test executor answering from a script. `script(request, round_no) -> (text, [ToolCall, ...])`, or a list
    of such answers in order. Every request it got is kept (the tests read what the model saw)."""

    def __init__(self, script):
        self.script = script
        self.requests: list = []
        self.lock = threading.Lock()

    async def __call__(self, option, request, *, workspace_id='', on_text=None):
        with self.lock:
            self.requests.append(request)
            n = len(self.requests)
        if callable(self.script):
            text, calls = self.script(request, n)
        else:
            text, calls = self.script[min(n, len(self.script)) - 1]
        if text and on_text:
            await on_text(text)
        return response(text, calls, model=option.model)


def tool_results(request) -> list:
    """The tool results the model got in a request (parsed envelopes)."""
    from services.ai.types import ToolResult
    out = []
    for m in request.messages:
        for p in m.parts:
            if isinstance(p, ToolResult):
                try:
                    out.append((p.name, json.loads(p.content)))
                except ValueError:
                    out.append((p.name, {'raw': p.content}))
    return out


def reads_declared_own(monkeypatch, *names):
    """For a test whose subject is not the outside fence (receipts, retries, claims of an automatic send): the named
    reads count as the business's own here, so its automatic action can run. Which reads are outside, and that an
    outward action after one is asked on its card, is tested in test_held_action_card.py on the real list
    (services/agent/read_origins.json, S18 - HELD-ACTION-CARD fix 1)."""
    from services.agent import outside
    monkeypatch.setattr(outside, 'OWN', outside.OWN | frozenset(names))
