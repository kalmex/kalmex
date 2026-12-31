"""Real request, work, forget and reader contracts, no provider calls."""
import json
import os
import statistics
import time
import uuid

import pytest
from psycopg import sql

from db.tests.test_two_releases_together_db import t5  # noqa: F401
from db.tests.test_chat_lock_order_db import roomy, stater_may_erase  # noqa: F401
from db.tests.test_forget_scan_db import forget_via_route, hidden_of, say, seed_fact
from db.tests.test_request_record import as_person, begin, call, db, delegate, new_chat, team  # noqa: F401


def answer(c, t, who, chat, text, facts=(), parents=(), notes=(), message="Please prepare the next item"):
    rid = begin(c, who, t['ws'], chat, message=message)[0]
    with as_person(c, who, t['ws']):
        call(c, 'kalmex_request_outcome', t['ws'], rid, {
            'outcome': 'answer', 'routing': {'model_sources': {'fact': list(facts), 'request': list(parents)}},
            'answer': {'text': text, 'notes': list(notes)}})
    return rid


def leaks(c, t, person, marker):
    # Include arrays, json and composite columns. Check all readable base tables under the real role.
    with as_person(c, person, t['ws']):
        tables = c.execute("""select n.nspname, r.relname from pg_class r join pg_namespace n on n.oid=r.relnamespace
            where n.nspname in ('public','kalmex_private') and r.relkind in ('r','p')
              and has_schema_privilege(n.oid,'USAGE') and has_table_privilege(r.oid,'SELECT')
            order by 1,2""").fetchall()
        assert len(tables) > 20
        return [name for schema, name in tables if c.execute(sql.SQL(
            "select 1 from {} x where strpos(to_jsonb(x)::text,%s)>0 limit 1"
        ).format(sql.Identifier(schema, name)), (marker,)).fetchone()]


@pytest.mark.usefixtures('stater_may_erase')
def test_twenty_links(roomy, monkeypatch):
    from services.stated_facts import forget
    from db.tests.test_chat_remember_db import client_of
    from services.brain.model_feed import chat_rows
    from db.tests.facts_read import facts_text

    t = roomy
    s, ws, owner, member = (t[k] for k in ('s', 'ws', 'owner', 'member'))
    monkeypatch.setattr(forget, 'LIMIT', forget._HourLimit(20))
    prefix = uuid.uuid4().hex
    with db(s) as c:
        for i in range(20):
            chat, other = (new_chat(s, who, ws) for who in (member, owner))
            word, paraphrase = f'violet{i}{prefix}', f'{prefix}twilight{i}'
            src = answer(c, t, member, chat, 'Noted.', message=f'Remember {word} and cedar')
            fid = seed_fact(c, t, member, src, word, 'Colour', word)
            sibling = seed_fact(c, t, member, src, f'{word} and cedar', 'Tree', 'cedar')
            first = answer(c, t, owner, other, paraphrase, [fid])
            draft = answer(c, t, owner, other, 'Writing', parents=[first], notes=[{'draft': {'text': paraphrase}}])
            with as_person(c, owner, ws):
                call(c, 'kalmex_request_output_put', ws, draft, {'kind': 'draft', 'title': paraphrase})
            work = begin(c, owner, ws, other, message='Prepare report')[0]
            delegate(c, owner, ws, work, paraphrase, kind='quick', executor='inline',
                     plan={'model_sources': {'request': [draft]}})
            c.execute("""update public.kalmex_chat_directory set summary=%s, summary_upto_seq=10,
                summary_request_ids=array[%s]::uuid[] where id=%s""", (paraphrase, first, other))
            seen = set(leaks(c, t, owner, paraphrase))
            assert {'kalmex_request_answers', 'kalmex_request_outputs', 'kalmex_chat_directory',
                    'kalmex_work_items'} <= seen
            result = forget_via_route(t, member, fid)
            assert result.status_code == 200 and result.json() == {'forgotten': 1, 'refused': 0, 'places': {}}
            assert hidden_of(c, t, [first, draft, work]) == {first, draft, work}
            assert c.execute('select value from public.kalmex_stated_facts where id=%s', (sibling,)).fetchone() == ('cedar',)
            for reader in (owner, member):
                assert not leaks(c, t, reader, word)
                assert not leaks(c, t, reader, paraphrase)
            client = client_of(owner, ws)
            assert paraphrase not in json.dumps(chat_rows(client, ws, other, 50))
        known = facts_text(client, ws, owner.user_id)
        assert prefix not in known and 'cedar' in known
        again = say(c, t, member, chat, f'Remember {word}', 'Okay.')
        fresh = seed_fact(c, t, member, again, word, 'Colour', word)
        assert not hidden_of(c, t, [answer(c, t, member, chat, word, [fresh])])


@pytest.mark.usefixtures('stater_may_erase')
def test_old_lowercase_and_confirmation(roomy):
    t = roomy
    s, ws, who = (t[k] for k in ('s', 'ws', 'member'))
    chat = new_chat(s, who, ws)
    with db(s) as c:
        src = say(c, t, who, chat, 'Remember Amber Rowan', 'Okay')
        fid = seed_fact(c, t, who, src, 'Amber Rowan', 'Manager', 'Amber Rowan')
        legacy = say(c, t, who, chat, 'Who?', 'amber rowan')
        clean = answer(c, t, who, chat, 'Amber Rowan')
        ask = answer(c, t, who, chat, 'Forget Amber Rowan?', message='Forget Amber Rowan', notes=[{'forget_confirm': [{'ids': [fid]}]}])
        assert forget_via_route(t, who, fid).status_code == 200
        assert hidden_of(c, t, [legacy, clean, ask]) == {legacy, ask}
        with as_person(c, who, ws):
            events = dict(c.execute('select type,data from public.kalmex_request_events where request_id=%s',
                                    (ask,)).fetchall())
            assert events['request.received']['message'] is None
            assert events['answer.committed']['text'] == 'A saved fact was forgotten'
            assert 'Amber Rowan' not in json.dumps(events)
        for table, col, key in [('kalmex_request_answers','text','request_id'), ('kalmex_chat_turns','reply','id'),
                                ('kalmex_request_events',"data->>'text'","request_id")]:
            where = " and type='answer.committed'" if table.endswith('events') else ''
            assert c.execute(f'select {col} from public.{table} where {key}=%s{where}', (ask,)).fetchone() == (
                'A saved fact was forgotten',)


@pytest.mark.skipif(os.getenv('KALMEX_FORGET_SPEED') != '1', reason='explicit benchmark')
@pytest.mark.usefixtures('stater_may_erase')
def test_link_speed(roomy):
    import random
    from db.tests.test_forget_speed import text

    t = roomy
    s, ws, owner, member = (t[k] for k in ('s', 'ws', 'owner', 'member'))
    rng = random.Random(7)
    chats = [new_chat(s, owner, ws) for _ in range(100)]
    elapsed = []
    with db(s) as c:
        for i in range(10000):
            message = text(rng)
            answer(c, t, owner, chats[i % 100], text(rng), message=message)
        for i in range(3):
            word = uuid.uuid4().hex
            src = say(c, t, member, new_chat(s, member, ws), f'Remember {word}', 'Okay')
            fid = seed_fact(c, t, member, src, word, 'Code', word)
            hits = [answer(c, t, owner, chat, text(rng), [fid]) for chat in chats[:3]]
            unrelated = [answer(c, t, owner, chat, text(rng)) for chat in chats[:3]]
            start = time.perf_counter()
            assert forget_via_route(t, member, fid).status_code == 200
            elapsed.append(time.perf_counter() - start)
            assert hidden_of(c, t, hits + unrelated) == set(hits)
    print('10000 linked', elapsed, 'median', statistics.median(elapsed))


@pytest.mark.usefixtures('stater_may_erase')
def test_preview_is_personal_and_correction_follows_only_the_old_id(roomy):
    from db.tests.test_forget_every_column import replica

    t = roomy
    s, ws, owner, member = (t[k] for k in ('s', 'ws', 'owner', 'member'))
    with db(s) as c:
        chat = new_chat(s, member, ws)
        source = say(c, t, member, chat, 'Remember mauve', 'Noted.')
        fid = seed_fact(c, t, member, source, 'mauve', 'Paint', 'mauve')
        for who, n in ((member, 1), (owner, 2)):
            cid = new_chat(s, who, ws)
            rid = answer(c, t, who, cid, 'A pale shade', [fid])
            for _ in range(n):
                for kind, detail in [('send', {}), ('draft', {'saved_to': 'file'})]:
                    replica(c, """insert into public.kalmex_agent_receipts
                        (user_id,conversation_id,request_id,author_id,outcome_key,action,kind,status,summary,detail)
                        values (%s,%s,%s,%s,%s,'Sent',%s,'done','Recorded',%s::jsonb)""",
                            (ws, cid, rid, who.user_id, uuid.uuid4().hex, kind, json.dumps(detail)))
        for who, n in ((member, 1), (owner, 2)):
            res = s.call('GET', f'/facts/{fid}?copies=true', who.token, ws)
            assert res.status_code == 200 and res.json() == {'sent': n, 'saved': n}, res.text
        corrected = s.call('POST', f'/facts/{fid}/correct', member.token, ws, json={'value': 'green'})
        assert corrected.status_code == 200, corrected.text
        assert hidden_of(c, t, [rid]) == {rid}
        # the model no longer reads what used the old value; the person keeps their messages, results and title
        from db.tests.test_chat_remember_db import client_of
        from services.brain.model_feed import chat_rows
        assert 'A pale shade' not in json.dumps(chat_rows(client_of(owner, ws), ws, cid, 50))
        assert 'kalmex_request_answers' in leaks(c, t, owner, 'A pale shade')
        with as_person(c, member, ws):
            assert c.execute('select 1 from public.kalmex_requests where id=%s', (source,)).fetchone(), 'the message stays'
        current = corrected.json()['id']
        assert current != fid and corrected.json()['value'] == 'green'
        later = answer(c, t, member, chat, 'The new shade', [current])
        assert not hidden_of(c, t, [later])
        assert forget_via_route(t, member, current).json()['forgotten'] == 2
        assert hidden_of(c, t, [later]) == {later}


def test_restore_never_restores_a_forgotten_derivative(roomy):
    from types import SimpleNamespace
    from db.tests.test_chat_lock_order_db import _trashed

    t = roomy
    s, ws, who = (t[k] for k in ('s', 'ws', 'owner'))
    source, chat = new_chat(s, who, ws), new_chat(s, who, ws)
    with db(s) as c:
        rid = say(c, t, who, source, 'Remember spruce', 'Okay.')
        fid = seed_fact(c, t, who, rid, 'spruce', 'Material', 'spruce')
        derived = answer(c, t, who, chat, 'An evergreen', [fid])
        _trashed(SimpleNamespace(c=c, t=t, cid=chat))
        assert forget_via_route(t, who, fid).status_code == 200
        with as_person(c, who, ws):
            assert call(c, 'kalmex_chat_restore', ws, chat)['outcome'] == 'restored'
        assert hidden_of(c, t, [derived]) == {derived}
        assert not leaks(c, t, who, 'An evergreen')
