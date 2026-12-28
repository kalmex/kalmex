"""Persisted answers, large tool results and the access rules of stored work."""
import uuid

import psycopg
import pytest

from db.tests.test_b5_conversation_acceptance import db, new_chat, plain, world as readable  # noqa: F401
from db.tests.test_mind_db import chat, say, state, world  # noqa: F401

SCRIPTS = {'latin': 'The alarm panel in the storage room reports a low battery and asks for a visit. ',
           'hebrew': 'לוח האזעקה במחסן מדווח על סוללה חלשה ומבקש ביקור של טכנאי בשבוע הבא. ',
           'chinese': '仓库的报警面板报告电池电量不足，并请求技术人员下周来访检查设备。',
           'emoji': '🔋🔔 📦🛠️ 👷‍♀️🚪 🔋🔔 '}


def mark() -> str:
    """A word of its own for each message, with no digit (a number in a message may reach the model as a reference)."""
    return uuid.uuid4().hex.translate(str.maketrans('0123456789', 'ghijklmnop'))[:8]


def long_text(script: str, chars: int = 11000) -> str:
    line = SCRIPTS[script]
    return ''.join(f'{i}. {line}' for i in range(chars // len(line) + 1))[:chars]


def sizes(w, rid) -> dict:
    with db(w) as c:
        return {r['type']: r['n'] for r in c.execute(
            'select type, max(pg_column_size(data)) as n from public.kalmex_request_events where request_id = %s '
            'group by type', (rid,)).fetchall()}


def shown(w, cid, rid, type_, person=None) -> list[dict]:
    """The events as the chat's screen gets them."""
    from services.brain import stream
    from services.brain.record import DbRecord
    from services.supabase_client import RequestAccess, get_supabase, request_access
    person = person or w['owner']
    with request_access(RequestAccess(person.token, w['ws'], '/brain/v2/chats')):
        record = DbRecord(get_supabase(), w['ws'], cid)
        batch = stream._filled(record, record.events_after(0))
    return [e['data'] for e in batch if e['type'] == type_ and e['request_id'] == rid]


def test_an_answer_keeps_every_note_whatever_its_length(readable):
    from psycopg.types.json import Jsonb
    from db.tests.test_request_record import as_person, call
    from services.brain.record import DbRecord
    from services.supabase_client import RequestAccess, get_supabase, request_access
    w = readable
    cid, rid = new_chat(w), str(uuid.uuid4())
    fact = {'id': str(uuid.uuid4()), 'what': 'Alarm', 'value': long_text('hebrew', 2000), 'old': {'value': long_text('hebrew', 2000)}}
    notes = [{'key': 'chat.action', 'target': 'usage'},
             {'origins': {'lines': [[long_text('hebrew', 400), ['r1.1']]] * 60, 'reads': {'r1.1': long_text('emoji', 300)}}},
             {'plain_lines': ['k' * 16] * 200}, {'own_lines': [[0, 5]]}, {'key': 'fact.saved', 'facts': [fact] * 5},
             {'forget_confirm': [{'ids': [str(uuid.uuid4())], 'shown': long_text('chinese', 200)} for _ in range(25)]},
             *({'draft': {'for': f'Customers of month {n}', 'start': n, 'end': n + 1, 'offer_line': long_text('hebrew', 300)}} for n in range(24))]
    form = {'form_id': rid, 'title': 'Which one?', 'fields': [{'key': 'choice', 'kind': 'choice',
                                                               'options': [f'{n} ' + long_text('hebrew', 90) for n in range(60)]}]}
    with plain(w) as c, as_person(c, w['owner'], w['ws']):
        call(c, 'kalmex_request_begin', w['ws'], cid, rid, 'What did they write?', None, None)
        call(c, 'kalmex_request_outcome', w['ws'], rid, Jsonb({'outcome': 'ask', 'answer': {
            'text': long_text('hebrew', 7900), 'form': form, 'notes': notes, 'links': [
                {'url': f'https://example.org/{n}/' + 'a' * 400, 'source': 'page', 'ref': 'https://example.org/'} for n in range(200)]}}))
    assert max(sizes(w, rid).values()) <= 24576
    got = shown(w, cid, rid, 'answer.committed')[0]
    assert got['notes'] == notes and got['form'] == form and got['text'] == long_text('hebrew', 7900) and 'in_row' not in got
    with request_access(RequestAccess(w['owner'].token, w['ws'], '/brain/v2/chats')):
        record = DbRecord(get_supabase(), w['ws'], cid)
        assert record.answer_of(rid)['notes'] == notes
        history = next(r for r in record.chat_rows() if r['id'] == rid)['answer']
        assert len(history['links']) == 200 and history['notes'][0] == notes[1]


# ------------------------------------------------------------------ the rights and the forgetting of the content


@pytest.mark.parametrize('script', list(SCRIPTS))
def test_large_reads_survive_reopening_the_answer(world, script, monkeypatch):
    from services.mind import tools
    w, cid = world, chat(world)
    original = tools.run
    marker = mark()

    async def read(name, *args, **kwargs):
        if name == 'get_tasks':
            return {'text': marker + long_text(script)}
        return await original(name, *args, **kwargs)

    monkeypatch.setattr(tools, 'run', read)
    rid = say(w, cid, 'Read tasks', [('get_tasks', {})], 'Tasks read.')
    assert marker in str(w['ai'].asked[-1].messages)
    assert state(w, cid)['requests'][rid]['answer']['text'] == 'Tasks read.'
    assert max(sizes(w, rid).values()) <= 24576


@pytest.mark.parametrize('table,condition', [
    ('kalmex_request_answers', 'true'),
    ('kalmex_request_events', "type = 'answer.committed'"),
    ('kalmex_request_reads', "part = 'mind'"),
])
def test_refused_write_keeps_the_answer_or_records_failure(world, table, condition):
    w, cid, rid = world, chat(world), str(uuid.uuid4())
    name = 'refuse_' + uuid.uuid4().hex
    with db(w) as c:
        c.execute(f"alter table public.{table} add constraint {name} "
                  f"check (not (request_id = '{rid}' and ({condition}))) not valid")
    try:
        say(w, cid, 'Which tasks?', [('get_tasks', {})], 'No tasks.', rid=rid)
        row = state(w, cid)['requests'][rid]
        with db(w) as c:
            answers = c.execute('select text from public.kalmex_request_answers where request_id = %s', (rid,)).fetchall()
            if table == 'kalmex_request_reads':
                assert row['answer']['text'] == 'No tasks.' and len(answers) == 1
                assert not c.execute("select 1 from kalmex_request_reads where request_id=%s and part='mind'", (rid,)).fetchall()
            else:
                assert row['state'] == 'failed' and row['failure'] and not answers
    finally:
        with db(w) as c:
            c.execute(f'alter table public.{table} drop constraint {name}')
