"""The steps of one answer, as they happen and as they are kept: what the AI was given, each time it thought, each tool,
each card, the words. The loop (loop.py) tells it, the screen draws it (hud/flow), live and days later from one record.

    flow = Flow(say)                        `say(step)`: this step began, changed or ended
    flow.begin(kind, **more) / flow.end(step, state, **more)
    flow.ask / heard / refused / answered   one call of the AI, told by the loop
    flow.tool / tool_done                   one tool call
    flow.close(state, code)                 whatever still runs ends now
    keep(client, workspace, request, flow)  the one record, written once after the answer
    read(record, person, request)           the record as its author may see it now

A background job (jobs.py) has the same Flow, kept in the job's own row while it works: `Flow(say, kept=...)` goes on
with what a stop or a restart left, so a job has one chart from its card to its result.

A step: {'n', 'kind': asked|goal|given|think|said|tool|card|again|answer|own, 'round', 'at' and 'ms' (milliseconds), 'state':
running|done|failed|stopped, 'name' (its tool), 'in': [{'key', 'value'}], 'out': [line],
'found' (how many mails or results), 'more' (lines not shown), 'from': [{'kind', 'label', 'url'}], 'cost_usd', 'model', 'code', 'action_id'}.
`turn`: the tools of this round ran one after the other. What a tool gave stands here in a few short lines and by its
address, never whole.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import uuid

from services import db_retry
from services.ai.sealed import open_text
from services.mind import facts, words
from services.mind.joint import Joint, follows

logger = logging.getLogger(__name__)
PART, REMARK = 'flow', 'wrong:'         # the parts of kalmex_request_reads: the steps; a sentence of the person on one
LINE, LINES, SOURCES, WORDS = 160, 6, 10, 400
BY_ID = ('facts', 'customers')            # what the AI was given that is kept by its id, never by its words
REMARKS = 40                            # sentences one answer keeps at most
# what a person sees of each tool's call: its arguments in this order, each with its words on the screen (hud.flow.key.*).
# An argument that is not here is the machine's (an id, a revision, the goal's background) and never shown;
# tests/test_mind_words.py holds the two lists against the tools.
SHOWN = {
    'change_card': (),
    'search_mail': ('query', 'unread_only', 'mailbox', 'limit'), 'read_mail': (),
    'write_draft': ('from', 'to', 'subject', 'text'), 'save_draft': ('from', 'to', 'subject', 'text'),
    'send_draft': ('from', 'to', 'subject', 'text'), 'get_calendar': ('start', 'end'),
    'add_calendar_block': ('title', 'start', 'end', 'calendar'), 'get_tasks': (), 'save_task': ('title', 'due', 'note', 'state'),
    'find_customers': ('query',), 'save_customer': ('name', 'company', 'phone', 'email', 'address', 'notes'),
    'remember': ('about', 'value'), 'forget': ('everything',), 'calculate': ('expression',),
    'get_weather': ('city', 'country'), 'web_search': ('query',), 'browse_page': ('url', 'question'), 'open_page': ('page', 'url'), 'read_file': (),
    'create_document': ('title',), 'create_picture': ('title', 'description', 'shape'), 'today': (), 'action_log': ('period',), 'job': ('action', 'title', 'steps', 'change', 'limit_usd'),
    'kalmex_help': (), 'cost': (), 'ask_choices': ('questions',), 'close_card': (), 'stop_answer': ()}
_QUIET = ('id', 'action_id', 'request_id', 'workspace_id')       # of a developer's own tool
_QUERY = (('is:unread', 'unread'), ('is:read', 'read'), ('is:starred', 'starred'), ('is:important', 'important'),
          ('has:attachment', 'with a file'), ('in:inbox', 'in the inbox'), ('in:sent', 'sent'), ('in:anywhere', 'everywhere'),
          ('in:spam', 'in spam'), ('in:trash', 'in the bin'), ('category:', 'in the group '), ('label:', 'with the label '),
          ('filename:', 'with a file named '), ('subject:', 'about '), ('from:', 'from '), ('to:', 'to '),
          ('newer_than:', 'from the last '), ('older_than:', 'older than '), ('after:', 'after '), ('before:', 'before '))


def cut(value, size: int = LINE) -> str:
    text = re.sub(r'\s+', ' ', value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)).strip()
    return text if len(text) <= size else text[:size].rstrip() + '...'


def unmarked(text: str) -> str:
    """The AI's words for a short line: without the signs of headings, bold, lists, links and tables."""
    lines = []
    for line in str(text or '').splitlines():
        if re.fullmatch(r'[\s|:-]*', line):
            continue
        if line.strip().startswith('|'):
            line = ', '.join(c.strip() for c in line.strip().strip('|').split('|') if c.strip()) + ';'
        line = re.sub(r'^\s*(#{1,6}|[-*+]|>)\s+', '', line)
        lines.append(re.sub(r'!?\[([^\]]*)\]\([^)]*\)', r'\1', re.sub(r'(\*\*|__|`+|~~)', '', line)))
    return ' '.join(lines)


def first_sentence(text: str) -> str:
    """The first sentence of a longer text, for a list: no heading, no table, no list."""
    for line in str(text or '').splitlines():
        if re.match(r'\s*(#{1,6}\s|\||[-*+]\s|\d+[.)]\s|>|```)', line) or not (plain := unmarked(line).strip()):
            continue
        return cut(re.split(r'(?<=[^\W\d][.!?])\s+(?=\S)', plain)[0], 200)
    return cut(unmarked(text), 200)


def asked_words(query: str) -> str:
    """A mail search in a person's words: Gmail's own signs are the machine's."""
    out = re.sub(r'\{([^}]*)\}', lambda m: ' ' + ' or '.join(m[1].split()) + ' ', f' {query} ')
    out = re.sub(r'(newer_than|older_than):(\d+)([dmy])', lambda m: f"{m[1]}:{m[2]} {dict(d='day', m='month', y='year')[m[3]]}"
                 + ('s' if m[2] != '1' else ''), out)
    out = re.sub(r'(?<=[\s({])-(?=\S)', 'not ', out)
    for sign, word in _QUERY:
        out = re.sub(rf'(?<![\w:]){re.escape(sign)}', word, out)
    out = re.sub(r'\s*\bOR\b\s*', ' or ', out)
    return re.sub(r'\s+', ' ', out.replace('(', ' ').replace(')', ' ').replace('"', '')).strip()


def said(name: str, key: str, value, zone: str = 'UTC') -> str:
    """One argument or result as a person reads it."""
    from services.mind import actions
    if name == 'search_mail' and key == 'query':
        return cut(asked_words(str(value)), 240)
    if key in ('start', 'end', 'due'):
        return actions._when(value, zone)
    if key == 'limit_usd':
        return actions.money_text(value)
    if key in ('state', 'action', 'period'):
        return str(value).replace('_', ' ')
    if key == 'questions':
        return cut(' / '.join(str(q.get('question') or '') for q in value if isinstance(q, dict)), 240)
    if key == 'steps' and isinstance(value, (list, tuple)):
        return cut(' / '.join(str(v) for v in value), 240)
    return cut(actions.plain_text(value), 240)


def plain_value(value) -> str:
    """A part of the business as a person reads it: a list by its names."""
    if isinstance(value, (list, tuple)):
        value = ', '.join(str(v.get('name') or v.get('label') or v) if isinstance(v, dict) else str(v).replace('_', ' ') for v in value)
    return cut(value, 120)


class Flow:
    def __init__(self, say=None, *, kept: dict | None = None, in_turn: bool = False):
        self.zone = 'UTC'                    # the business's own clock, once it is known
        self.steps, self.say = ended((kept or {}).get('steps') or [], 'stopped'), say or (lambda step: None)
        self.started, self.in_turn = time.monotonic() - ((kept or {}).get('ms') or 0) / 1000, in_turn
        self.before = max((s['round'] for s in self.steps), default=0)      # the rounds of earlier runs of a job
        self.round, self.calling, self.writing = self.before, None, None
        self.wrote, self.now = [], []       # the AI's words as its company sent them: finished rounds, this round
        self.begun = ''                     # and those before this round, of an answer that goes on (loop.GO_ON)
        self.kept = {}                      # what is known at the end only: see `committed`

    def _ms(self) -> int:
        return int((time.monotonic() - self.started) * 1000)

    def begin(self, kind: str, **more) -> dict:
        step = {'n': len(self.steps) + 1, 'kind': kind, 'round': self.round, 'at': self._ms(), 'ms': None,
                'state': 'running', **more}
        self.steps.append(step)
        self.say(step)
        return step

    def end(self, step: dict, state: str = 'done', **more) -> dict:
        if step['state'] == 'running':
            step.update(ms=self._ms() - step['at'], state=state)
        step.update({k: v for k, v in more.items() if v not in (None, [], '')})
        self.say(step)
        return step

    # ---------------------------------------------------------------- one call of the AI
    def ask(self, round_: int, model: str) -> None:
        self.round, self.now, self.writing = self.before + round_, [], None
        self.calling = self.begin('think', model=model)

    def heard(self, piece) -> None:
        """Words as they come. The first one ends the thinking the person waited for."""
        text = open_text(piece)
        self.now.append(text)               # blanks too: in code that goes on they are the indentation
        if self.writing is None and text.strip():
            self.end(self.calling)
            self.writing = self.begin('answer')

    def refused(self, code: str) -> None:
        """This try did not come to an end: its words, if any, do not stand."""
        if self.writing:
            self.end(self.writing, 'failed', kind='said', code=code)
        self.end(self.calling, 'failed', code=code)
        self.calling['state'] = 'failed'
        self.say(self.calling)
        self.now, self.writing = [], None

    def goes_on(self, cost: float | None) -> None:
        """The length limit cut these words, and the next call goes on with them: one text in two steps."""
        piece = follows(self.begun, ''.join(self.now), cut=True)
        self.end(self.calling, cost_usd=cost)
        if self.writing:
            self.end(self.writing, kind='said', out=[cut(unmarked(piece), WORDS)])
        self.begun, self.now, self.writing = self.begun + piece, [], None

    def once_more(self, cost: float | None) -> None:
        """Nothing of this call stands, and it is made again. What stood before it still does."""
        self.end(self.calling, cost_usd=cost)
        if self.writing:
            self.end(self.writing, kind='said', out=[cut(unmarked(''.join(self.now)), WORDS)])
        self.now, self.writing = [], None

    def answered(self, cost: float | None, tools: bool) -> str:
        """The call is over. Words before tool calls were not the answer yet; gives them back, short."""
        said, self.begun = (self.begun + follows(self.begun, ''.join(self.now))).strip(), ''
        self.end(self.calling, cost_usd=cost)
        if self.writing:
            self.end(self.writing, **({'kind': 'said', 'out': [cut(unmarked(said), WORDS)]} if tools else {}))
        if said:
            self.wrote.append(said)
        self.now, self.writing = [], None
        return said

    # ---------------------------------------------------------------- one tool call
    def tool(self, name: str, args: dict) -> dict:
        order = SHOWN.get(name)             # a tool a developer added shows all it was given, by its own names
        shown = [{'key': k, 'value': said(name, k, args[k], self.zone)} for k in (args if order is None else order)
                 if args.get(k) not in (None, '', [], {}, False)]
        return self.begin('tool', name=name, **({'in': shown} if shown else {}), **({'turn': True} if self.in_turn else {}))

    def tool_done(self, step: dict, got, cost: float, known: list) -> None:
        try:
            out, more, sources = brief(step['name'], got, self.zone)
        except Exception as exc:  # noqa: BLE001 - a result of an odd shape never costs the answer
            logger.info('the result of %s is not shown (%s)', step['name'], type(exc).__name__)
            out, more, sources = [], 0, []
        found = next((len(got[k]) for k in ('messages', 'results') if isinstance(got, dict) and isinstance(got.get(k), list)), None)
        failed = isinstance(got, dict) and bool(got.get('error'))
        action = got.get('action_id') if isinstance(got, dict) else None
        step.update({'facts': used} if (used := facts.used(known, json.dumps([step.get('in'), out], ensure_ascii=False))) else {})
        self.end(step, 'failed' if failed else 'done', out=out, more=more or None, cost_usd=round(cost, 6) or None,
                 found=found, **{'from': sources}, **({'kind': 'card', 'action_id': action} if action else {}))

    # ---------------------------------------------------------------- the end
    def close(self, state: str, code: str | None = None) -> None:
        running = [s for s in self.steps if s['state'] == 'running']
        for step in running:
            self.end(step, state, code=code)
        if code and state == 'failed' and not running and not any(s['state'] == 'failed' for s in self.steps[-1:]):
            self.end(self.begin('own'), 'failed', code=code)

    def committed(self, *, stopped: bool = False, last: bool = False) -> None:
        """The words the person reads are stored. What the AI wrote is kept as a fingerprint, so a reader can compare the
        two and need not believe a sentence. `last`: only the last words are the result (a job)."""
        on_screen = Joint(self.begun)(''.join(self.now)) if stopped else ''
        said = [s for s in (*self.wrote, (self.begun + on_screen).strip()) if s]
        said = said[-1:] if last else said
        self.close('stopped' if stopped else 'done')
        if not any(s['kind'] == 'answer' for s in self.steps):
            self.end(self.begin('answer' if said else 'own'), 'stopped' if stopped else 'done')
        self.kept['wrote'] = {'sha256': fingerprint('\n\n'.join(said)), 'chars': len('\n\n'.join(said)), 'parts': len(said)}

    def record(self) -> dict:
        now = self._ms()                    # a step that still runs says how long: a job may be stopped from here
        return {'v': 1, 'steps': [stored({**s, 'ms': now - s['at']} if s['state'] == 'running' else s) for s in self.steps[:300]],
                'ms': now, **self.kept}


def ended(steps: list, state: str) -> list:
    """These steps where nothing runs any more: what still ran when a job was stopped, or its server, ends as `state`."""
    return [{**s, 'state': state} if s['state'] == 'running' else dict(s) for s in steps]


def given(ctx, prepared, offered) -> dict:
    """What the AI has in front of it, by name (the saved facts and the customers are kept by their ids)."""
    return {'messages': len(prepared.rows), 'summary': prepared.summary, 'now': ctx.now.strftime('%Y-%m-%d %H:%M'),
            'business': [{'key': k, 'value': plain_value(v)} for k, v in ctx.business.for_block().items()],
            'files': [f['name'] for f in prepared.files], 'tools': [t.name for t in offered],
            'facts': [{'id': str(f['id']), 'label': f['label']} for f in ctx.facts],
            'customers': [{'id': str(c['id']), 'label': cut(c['name'], 60)} for c in prepared.customers]}


def stored(step: dict) -> dict:
    """A step without the names of saved facts and customers: they are read again, so one that is gone is gone here too."""
    if step['kind'] != 'given' or 'given' not in step:
        return dict(step)
    return {**step, 'given': {**step['given'], **{k: [f['id'] if isinstance(f, dict) else f for f in step['given'][k] or ()] for k in BY_ID if k in step['given']}}}


def shown(step: dict) -> dict:
    """A step as it goes to the screen: no id of a fact or a customer."""
    out = {k: v for k, v in step.items() if k != 'facts'}
    if 'given' in out:
        out['given'] = {**out['given'], **{k: [f['label'] for f in out['given'][k] or () if isinstance(f, dict)] for k in BY_ID if k in out['given']}}
    return out


def fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8', 'surrogatepass')).hexdigest()


# ------------------------------------------------------------------ what a tool gave, in a few lines

def _mail(m: dict) -> dict:
    from services.mind import mail
    return {'kind': 'mail', 'label': cut(f"{mail.writer(m.get('sender'))}: {m.get('subject') or ''}", 120), 'url': mail.url(m)}


def _page(r: dict) -> dict:
    return {'kind': 'page', 'label': cut(r.get('title') or r.get('url') or '', 120), 'url': r.get('url')}


def _named(row, zone: str = 'UTC') -> str:
    """One row of a list in a line: what a person would call it, and when."""
    from services.mind import actions
    if not isinstance(row, dict):
        return cut(actions.plain_text(row))
    name = next((str(row[k]) for k in ('title', 'summary', 'name', 'what', 'label', 'subject') if row.get(k)), '')
    when = next((str(row[k]) for k in ('due', 'start', 'at', 'time', 'date', 'status', 'email') if isinstance(row.get(k), str)), '')
    if re.match(r'\d{4}-\d\d-\d\d', when):
        when = actions._when(when, zone)
    return cut(', '.join(x for x in (name, when) if x) or actions.plain_text(row))


def brief(name: str, got, zone: str = 'UTC') -> tuple[list, int, list]:
    """(short lines, how many more there were, where it came from)."""
    if not isinstance(got, dict):
        return [cut(got)], 0, []
    if got.get('error'):
        return [cut(got['error'], WORDS)], 0, []
    if got.get('action_id') or name in ('ask_choices', 'search_mail') and got.get('shown'):
        return [], 0, []                                    # its card, its question or its mails stand in the chat
    if name == 'search_mail' and 'messages' in got:
        rows = got['messages']
        return [], 0, [_mail(m) for m in rows[:SOURCES]]
    if name == 'read_mail':
        return [cut(got.get('body') or '')], 0, [_mail(got)]
    if name == 'web_search':
        rows = got.get('results') or []
        return [], 0, [_page(r) for r in rows[:SOURCES]]
    if name == 'browse_page':
        page = _page({'title': got.get('title'), 'url': got.get('source')}) if got.get('source') else None
        return [cut(got.get('text') or got.get('note') or '')], 0, [page] if page else []
    if name == 'calculate':
        return [cut(' - '.join(str(got[k]) for k in ('result', 'weekday', 'note') if got.get(k) is not None))], 0, []
    if name == 'read_file':
        size = f"{got['rows']} rows: {', '.join(map(str, got.get('columns') or ()))}" if 'rows' in got else got.get('content') or ''
        return [cut(size)], 0, [{'kind': 'file', 'label': cut(got.get('name') or '', 120), 'url': None}]
    if name in ('write_draft', 'save_draft', 'send_draft'):
        to = got.get('to') or []
        return [cut(f"{', '.join(to) if isinstance(to, list) else to}: {got.get('subject') or ''}")], 0, []
    if name in ('create_document', 'job', 'create_picture'):
        return [cut(got.get('title') or got['name'])] if got.get('title') or got.get('name') else [], 0, []
    if name in ('remember', 'forget'):
        return [], 0, []                                    # the saved line stands under the answer
    if name == 'cost':
        return [cut(f"{words(f'cost.{k}')}: {got[k]}") for k in ('this_chat', 'today', 'this_month', 'month_limit') if got.get(k)], 0, []
    if name == 'open_page':
        return [cut(got.get('opens') or got['button'])], 0, []
    if name in SHOWN:                                       # Kalmex's own: the things it found, by their names
        lists = [v for v in got.values() if isinstance(v, list)]
        rows = [_named(row, zone) for value in lists for row in value]
        if name == 'get_weather':
            from services.mind import actions
            rows = [cut(actions.plain_text(got[k])) for k in ('place', 'city', 'today', 'now', 'text', 'summary') if got.get(k)] or rows
        return rows[:LINES], max(0, len(rows) - LINES), []
    from services.mind import actions                       # a developer's own tool: what it gave, by its own names
    rows = [f'{actions.plain_name(k)}: {actions.plain_text(v)}' for k, v in got.items() if k not in _QUIET and v not in (None, '', [], {})]
    return [cut(r) for r in rows[:LINES]], max(0, len(rows) - LINES), []


# ------------------------------------------------------------------ the record

def keep(client, workspace_id: str, request_id: str, part: str, content: dict) -> None:
    with db_retry.repeatable():             # a part is kept once: the first stays
        client.rpc('kalmex_mind_keep', {'p_user': str(workspace_id), 'p_request': str(request_id), 'p_part': part,
                                        'p_content': content}).execute()


def _rows(record, request_id: str) -> list[dict]:
    return (record.client.table('kalmex_request_reads').select('part,content,created_at')
            .eq('user_id', record.workspace_id).eq('conversation_id', record.cid).eq('request_id', str(request_id))
            .or_(f'part.eq.{PART},part.like.{REMARK}*').order('created_at').execute().data or [])


def _remarks(rows: list, job: str | None) -> list[dict]:
    return [{k: r['content'].get(k) for k in ('step', 'text')} | {'at': r['created_at']}
            for r in rows if r['part'].startswith(REMARK) and r['content'].get('job') == job]


def _visible(client, workspace_id: str, person_id: str, kept: list) -> list[dict]:
    """Kept steps as they may be shown now: a fact forgotten and a customer deleted since are not named, and a step whose lines
    held the fact is empty."""
    from services import customers
    from services.stated_facts import store
    ids = {i for s in kept for i in (*s.get('facts', ()), *(s.get('given') or {}).get('facts', ()))}
    viewer, there, out = store.viewer(client, str(workspace_id), str(person_id)), {}, []
    for start in range(0, len(ids), 200):
        there |= {str(f['id']): f for f in store.by_ids(client, viewer, sorted(ids)[start:start + 200])}
    called = customers.names_of(client, workspace_id, {i for s in kept for i in (s.get('given') or {}).get('customers', ())})
    for s in kept:
        if any(i not in there for i in s.get('facts', ())):
            s = {k: v for k, v in s.items() if k not in ('in', 'out', 'more', 'from', 'found')} | {'gone': True}
        if s.get('given'):
            s = {**s, 'given': {**s['given'], 'facts': [{'label': there[i]['label']} for i in s['given']['facts'] if i in there],
                                **({'customers': [{'label': cut(called[i], 60)} for i in s['given']['customers'] if i in called]} if 'customers' in s['given'] else {})}}
        out.append(shown(s))
    return out


def _words(wrote: dict | None, text: str | None) -> dict | None:
    """Whether the stored words are the ones the AI wrote, compared now."""
    if not wrote or text is None:
        return None
    return {'state': 'own' if not wrote['chars'] else 'same' if fingerprint(text) == wrote['sha256'] else 'changed',
            'chars': len(text), 'wrote': wrote['chars'], 'parts': wrote['parts']}


def _instruction(kept: dict) -> dict:
    from services.mind.context import INSTRUCTION
    return {'text': INSTRUCTION, 'same': kept.get('instruction') == fingerprint(INSTRUCTION)}


def read(record, person_id: str, request_id: str) -> dict | None:
    """The steps of one answer as its author may see them now (blocking), or None. The table's own rules give nothing to
    anyone else, nothing of a chat in the bin and nothing of a message that held a forgotten fact."""
    from services.registry import reads
    rows = _rows(record, request_id)
    kept = next((r['content'] for r in rows if r['part'] == PART), None)
    if kept is None:
        return None
    answer = (record.client.table('kalmex_request_answers').select('text').eq('user_id', record.workspace_id)
              .eq('request_id', str(request_id)).limit(1).execute().data or [])
    charge = reads.charge(record.client, str(record.workspace_id), str(request_id)) or {}
    return {'steps': _visible(record.client, record.workspace_id, person_id, kept['steps']), 'ms': kept['ms'],
            'words': _words(kept.get('wrote'), (answer[0]['text'] or '') if answer else None),
            'cost_usd': charge.get('total_usd'), 'instruction': _instruction(kept), 'remarks': _remarks(rows, None)}


def read_job(record, person_id: str, row: dict) -> dict | None:
    """The same of a background job, from its own row (its author's alone) as jobs.py read it: without the words of what
    was forgotten since."""
    rid, kept = str(row['request_id']), row.get('flow') or {}
    if not kept.get('steps'):
        return None
    steps = kept['steps'] if row['state'] == 'running' else ended(kept['steps'], 'stopped')
    done = row['state'] == 'done'
    return {'steps': _visible(record.client, record.workspace_id, person_id, steps), 'ms': kept['ms'],
            'words': _words(kept.get('wrote'), str(row['result'] or '').strip() if done else None),
            'cost_usd': float(row['cost_usd'] or 0), 'instruction': _instruction(kept),
            'remarks': _remarks(_rows(record, rid), str(row['id'])),
            'job': {'title': row['title'], 'state': row['state'], 'result': row['result'] if done else None}}


def remark(record, request_id: str, steps: list, step: int, text: str, job: str | None = None) -> str | None:
    """The person's sentence on a step, kept with that answer or job; the reason when it can not be."""
    if not any(s['n'] == step for s in steps):
        return 'not_found'
    if len(_rows(record, request_id)) > REMARKS:
        return 'too_many'
    keep(record.client, record.workspace_id, request_id, REMARK + str(uuid.uuid4()),
         {'step': step, 'text': text, **({'job': job} if job else {})})
    return None
