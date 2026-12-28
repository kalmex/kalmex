"""What a row of the Action log leads to: the name of the thing, the message it came from, and what the person who looks
may do with it now.

    kind_of(row)                                  the one word a row is folded and worded by
    fold(rows, day)                               rows of the same kind and end on the same day as one line
    name_facts(client, ws, rows)                  the title of a fact's row for the model
    open_doors(client, ws, rows, person)          name, message and `can` of the rows a screen shows

The rows are already cut to what is shown, so nothing here is asked for a row nobody sees. Everything is read with the
caller's own client, so a chat, a task or a result the person lost has no door. `can` is the same rule the act itself
asks: a fact's rights come from the database's own (kalmex_action_facts), a work's Stop is its author's, a waiting card
is its asker's. A press still goes through the act's own route, which checks again.
"""
from __future__ import annotations

import uuid

FACT_KINDS = ('kept', 'rule', 'confirmed', 'restored', 'forgotten', 'undone', 'erased', 'refused')
TITLE_MAX = 240              # a row's words, in code points (a receipt's summary holds up to 2000)
WORDS_SHOWN = 160            # of the message a row came from
KEYS_MAX = 100               # rows read again by their keys in one call


def kind_of(row: dict) -> str:
    """A fact's event by its kind, a record by the tool that made it, everything else by what it is."""
    if not row.get('readable'):
        return 'blind'
    if row.get('actions'):
        return 'several'
    if str(row.get('id') or '').startswith('output:'):
        return 'result'
    kind = str(row.get('kind') or '')
    return str(row.get('tool') or kind) if kind == 'record' else kind


def fold(rows: list[dict], day) -> list[dict]:
    """The lines a list shows: one row alone as it is, rows of the same kind and end on the same day as one line that
    names its rows by key (a row in a chat the person may not read has no key: it stands in the line itself). Folded
    before the list is cut into pages, so no page holds half a line."""
    lines, at = [], {}
    for row in rows:
        kind = kind_of(row)
        same = None if kind == 'several' else (day(row['at']), kind, row['state'], bool(row.get('needs_you')))
        if same is None or same not in at:
            if same is not None:
                at[same] = len(lines)
            lines.append([row])
        else:
            lines[at[same]].append(row)
    return [line[0] if len(line) == 1 else _folded(line, day) for line in lines]


def _folded(rows: list[dict], day) -> dict:
    first = rows[0]
    kind = kind_of(first)
    return {'fold': kind, 'day': day(first['at']), 'count': len(rows),
            **{k: first[k] for k in ('at', 'state', 'group', 'outcome', 'readable')},
            'needs_you': bool(first.get('needs_you')),
            **({'rows': rows} if kind == 'blind' else {'keys': [r['key'] for r in rows]})}


def _each(rows):
    """Every action of the rows: a request that did several things holds them one by one."""
    for row in rows:
        if row.get('readable'):
            yield from (a for a in row.get('actions') or [row] if a.get('readable'))


def _ids(rows, src: str) -> list[str]:
    return [r['id'].partition(':')[2] for r in _each(rows) if str(r.get('id') or '').startswith(src + ':')]


def _facts(client, ws: str, rows, for_model: bool) -> dict:
    events = _ids(rows, 'event')
    out = {}
    for start in range(0, len(events), 200):
        out.update(client.rpc('kalmex_action_facts', {'p_user': ws, 'p_events': events[start:start + 200],
                                                      'p_for_model': for_model}).execute().data or {})
    if not for_model:
        for event, fact in out.items():      # an earlier value of a fact that was forgotten since: forgotten with it, its name too
            if fact['state'] in ('changed', 'undone') and not fact.get('value'):
                out[event] = {**{k: fact[k] for k in ('fact_id', 'request_id', 'can') if k in fact}, 'state': 'forgotten'}
    return out


def name_facts(client, ws: str, rows) -> None:
    """The model's title of a fact's row: which fact, and what became of it since. Its value is told
    by the facts themselves, where an amount has its reference."""
    from services.brain.words import words
    from services.agent.figures import cut
    # A changed fact's old message is kept from the model, and with it its own read (True) lost which fact that was. The
    # person's read knows it, and what became of it.
    facts, own = _facts(client, ws, rows, True), _facts(client, ws, rows, False)
    for row in _each(rows):
        event = str(row.get('id') or '').partition(':')[2]
        fact = facts.get(event)
        if fact is None:
            continue
        if (own.get(event) or fact)['state'] in ('changed', 'undone', 'forgotten'):
            fact = own.get(event) or fact
        title = words('work.event.' + row['kind'])
        if fact.get('label'):
            title = words('work.event.named', event=title, label=fact['label'])
        if row['kind'] in ('kept', 'rule', 'confirmed', 'restored') and fact['state'] in ('changed', 'undone', 'forgotten', 'gone'):
            title = words('work.event.since', event=title, since=words('work.event.since.' + fact['state']))
        row['title'] = cut(title, TITLE_MAX)


def words_of_rows(client, ws: str, rows) -> None:
    """The titles and mail results of the rows as they may stand in a log now (services/words_shown.py)."""
    from services.words_shown import shown
    every = [r for row in rows if row.get('readable') for r in (row, *(row.get('actions') or ())) if r.get('readable')]
    said = shown(client, ws, [(r.get('request'), r.get('title')) for r in every])
    for row, title in zip(every, said):
        row['title'] = title or ''
        if row.get('mail_results'):
            row['mail_results'] = [t or '' for t in shown(client, ws, [(row.get('request'), t) for t in row['mail_results']])]


class Shown:
    """The actions the looks of one answer showed, as the answer keeps them (note `actions.shown`): which rows, never
    their words. The screen reads them again whenever it draws the answer, so what was forgotten or changed since is never
    told from the answer. `more`: counted by the look and not among the rows."""

    def __init__(self):
        self.keys: dict = {}
        self.more = 0

    def add(self, looked) -> None:
        self.keys.update(dict.fromkeys(looked.keys))
        if looked.record.get('item') == 'actions.done':
            self.more = max(self.more, looked.unkept)

    def note(self, looked_at) -> dict | None:
        if 'look:actions.done' not in looked_at or not self.keys:
            return None
        keys = list(self.keys)
        return {'key': 'actions.shown', 'rows': keys[:KEYS_MAX], 'more': self.more + max(0, len(keys) - KEYS_MAX)}


def messages_of(client, ws: str, requests) -> dict[str, dict]:
    """{request id: its place in its chat}, of the messages the person may read."""
    return {str(q['id']): {'chat': str(q['conversation_id']), 'request': str(q['id'])}
            for q in _in(client, ws, 'kalmex_requests', 'id,conversation_id', 'id', requests)}


def retry_id(request: str) -> str:
    """The id of the one request that tries a failed one again from its row: two presses are one request."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f'kalmex:retry:{request}'))


def _in(client, ws: str, table: str, columns: str, column: str, ids) -> list[dict]:
    ids = sorted({str(i) for i in ids if i})
    return (client.table(table).select(columns).eq('user_id', ws).in_(column, ids).execute().data or []) if ids else []


def open_doors(client, ws: str, rows: list[dict], person: str | None) -> None:
    from services.agent.figures import cut
    from services.stated_facts.store import fact_text
    from services.words_shown import shown
    facts = _facts(client, ws, rows, False)
    actions = list(_each(rows))
    for row in actions:
        fact = facts.get(row['id'].partition(':')[2])
        if fact is None:
            continue
        name = fact_text(fact.get('label'), fact.get('value'))
        can = fact.get('can') or []
        if 'undo' in can and not fact.get('old'):
            can = [c for c in can if c != 'forget']      # taking a new fact back is the same press
        row.update({'title': cut(name, TITLE_MAX), 'can': can, 'request': fact.get('request_id') or row.get('request') or '',
                    'fact': {'id': fact.get('fact_id'), 'state': fact['state'],
                             **{k: fact[k] for k in ('label', 'value', 'old', 'now') if fact.get(k)}}})
    every = [*rows, *(a for r in rows for a in r.get('actions') or ())]
    asked = {str(r['id']): r for r in _in(client, ws, 'kalmex_requests',
                                          'id,conversation_id,author_id,message,state,origin,removed_at', 'id',
                                          [r.get('request') for r in every if r.get('readable')])}
    words = dict(zip(asked, shown(client, ws, [(i, q.get('message')) for i, q in asked.items()])))
    done = _done(client, ws, actions, asked)
    results = results_of(client, ws, [r.get('request') for r in rows if r.get('readable')])
    failed = [i for i, q in asked.items() if q.get('state') == 'failed']
    again = {str(q['origin_ref']): str(q['id']) for q in _in(client, ws, 'kalmex_requests', 'id,origin_ref', 'origin_ref', failed)}
    whole = {id(r) for r in rows}
    for row in every:
        if not row.get('readable'):
            continue
        row['what'] = kind_of(row)
        request = asked.get(str(row.get('request') or ''))
        if request and id(row) in whole:
            quiet = request.get('removed_at') or not words[str(request['id'])]
            text = ' '.join(str(words[str(request['id'])] or '').split())
            row['message'] = {'chat': str(request['conversation_id']), 'request': str(request['id']),
                              **({} if quiet else {'words': text[:WORDS_SHOWN] + ('...' if len(text) > WORDS_SHOWN else '')})}
        can = list(row.get('can') or [])
        if row.get('mine') and row['state'] in ('pending', 'waiting_approval', 'waiting_info') and request:
            can.append('card')
        thing = done.get(row['id'])
        if thing:
            row.update({k: thing[k] for k in ('task', 'mail', 'undo', 'undone') if k in thing})
            can += thing['can']
        if id(row) in whole:
            # what belongs to the whole request stands on its row, not on each of its actions
            if (result := results.get(str(row.get('request') or ''))) and row['group'] == 'done':
                row['result'] = result
                can.append('result')
            if str(row['id']).startswith('work:') and row['state'] in ('stopped', 'failed') and request:
                can.append('found')
            if (request and row['group'] == 'failed' and request['state'] == 'failed' and row.get('mine')
                    and request['origin'] != 'form' and words[str(request['id'])] == request.get('message')):
                if again.get(request['id']):
                    row['tried'] = again[request['id']]
                else:
                    row['retry'] = retry_id(request['id'])
                    can.append('retry')
        row['can'] = can


def results_of(client, ws: str, requests) -> dict[str, str]:
    """{request id: the saved result it made}, of the requests whose chat the person may read."""
    return {str(o['request_id']): str(o['result_id']) for o in _in(client, ws, 'kalmex_request_outputs', 'request_id,result_id',
                                                                  'request_id', requests) if o.get('result_id')}


def _undo(client, ws: str, actions) -> dict[str, dict]:
    """{row id: Undo, or that it was taken back} of the person's own actions of the one loop (services/mind/actions.py)."""
    from services.mind.actions import BACK, undoable
    mine = {r['id']: r['id'].partition(':')[2] for r in actions if r['id'].startswith('receipt:') and r.get('mine')
            and r['group'] == 'done' and r.get('tool') in BACK}
    named = {str(r['id']): str(r['approval_id']) for r in _in(client, ws, 'kalmex_agent_receipts', 'id,approval_id', 'id', mine.values())
             if r.get('approval_id')}
    rows = {str(a['id']): a for a in _in(client, ws, 'kalmex_chat_approvals', 'id,status,payload,result', 'id', named.values())}
    out = {}
    for row_id, receipt in mine.items():
        action = rows.get(named.get(receipt, ''))
        if action and undoable(action):
            out[row_id] = {'undo': str(action['id']), 'can': ['undo']}
        elif action and (action.get('result') or {}).get('undone_at'):
            out[row_id] = {'undone': True, 'can': []}
    return out


def _done(client, ws: str, actions, asked: dict) -> dict[str, dict]:
    """{row id: what a confirmed action left behind}: the task it made, while it is there, or the mail it sent, both
    named by the receipt's own event in its chat; and Undo of the changed task or the calendar block."""
    back = _undo(client, ws, actions)
    kinds = {r['id']: r for r in actions if r['id'].startswith('receipt:') and r['group'] == 'done'
             and (r.get('tool') == 'create_task' or r.get('kind') == 'send')}
    requests = {str(r.get('request')) for r in kinds.values()} & set(asked)
    if not requests:
        return back
    events = (client.table('kalmex_request_events').select('request_id,data').eq('user_id', ws)
              .in_('conversation_id', sorted({str(asked[i]['conversation_id']) for i in requests}))
              .in_('request_id', sorted(requests)).eq('type', 'receipt.recorded').order('seq').execute().data or [])
    told = {'receipt:' + str(e['data'].get('receipt_id')): e['data'].get('told') or {} for e in events}
    tasks = {str(t['id']): t for t in _in(client, ws, 'tasks', 'id,title,status,due_date', 'id',
                                          [told.get(i, {}).get('task_id') for i in kinds])}
    out = back
    for row_id, row in kinds.items():
        said = told.get(row_id) or {}
        if row.get('tool') == 'create_task' and said.get('task_id'):
            task = tasks.get(str(said['task_id']))
            out[row_id] = {'task': {'id': str(said['task_id']), **({'status': task['status']} if task else {})},
                           'can': [] if not task else ['task', *(['done'] if task['status'] != 'done' else []), 'delete']}
        elif said.get('outcome') == 'sent' and said.get('mailbox') and said.get('gmail_id'):
            out[row_id] = {'mail': {k: said[k] for k in ('mailbox', 'gmail_id', 'state', 'outcome') if k in said}, 'can': ['mail']}
    return out
