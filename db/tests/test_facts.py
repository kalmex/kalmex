"""Facts, corrections and their rights through the current request writer, fact tools and Facts window."""
from __future__ import annotations

import asyncio
import json
import os
import uuid
from pathlib import Path

import httpx
import psycopg
import pytest

from db.tests import chat_fakes
from db.tests.chat_stream_fakes import business_with_a_key
from db.tests.facts_read import facts_of, facts_text

ROOT = Path(__file__).resolve().parents[2]
REPORT: dict = {}


def call(name, **arguments):
    return name, arguments


def db(s):
    return psycopg.connect(s.stack.dsn(), autocommit=True)


@pytest.fixture(scope='module')
def fw(app_stack, request):
    s = app_stack
    owner, ws = business_with_a_key(s, 'Facts business')
    server = chat_fakes.serve(s.main.app)
    request.addfinalizer(server.stop)
    api = httpx.Client(base_url=server.url, timeout=120)
    request.addfinalizer(api.close)
    request.addfinalizer(_write_report)
    w = {'s': s, 'api': api, 'ws': ws, 'owner': owner, 'people': {owner.token: owner}}
    w['h'] = headers(owner, ws)
    w['cid'] = new_chat(w, w['h'])
    return w


def headers(person, ws):
    return {'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws}


def new_chat(w, h):
    r = w['api'].post('/brain/v2/chats', headers=h)
    assert r.status_code == 201, r.text
    return r.json()['conversation_id']


def member(w, role='member'):
    p = w['s'].sign_up()
    with db(w['s']) as c:
        c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                  (w['ws'], p.user_id, role))
    w['people'][p.token] = p
    return p


def say(w, message, actions=(), *, h=None, cid=None):
    from db.tests.test_chat_remember_db import client_of
    from db.tests.test_request_record import as_person, begin, call as request_call
    from services.stated_facts import chat
    from services.stated_facts.provider import asked_metrics

    person = w['people'][(h or w['h'])['Authorization'].removeprefix('Bearer ')]
    cid = cid or w['cid']
    client = client_of(person, w['ws'])
    with db(w['s']) as conn:
        tid, _ = begin(conn, person, w['ws'], cid, message)
    w['memory'] = {'facts': facts_of(client, w['ws'], person.user_id), 'text': facts_text(client, w['ws'], person.user_id)}
    results, asked = [], []
    for name, args in actions:
        if name == 'forget':
            result = asyncio.run(chat.forget(client, w['ws'], person.user_id, args))
        else:
            assert name == 'remember'
            result = asyncio.run(chat.remember(client, w['ws'], person.user_id, tid, message, args,
                                               chat=cid, asked=asked))
        results.append(json.loads(result))
    w['results'] = results
    with db(w['s']) as conn, as_person(conn, person, w['ws']):
        request_call(conn, 'kalmex_request_outcome', w['ws'], tid, {
            'outcome': 'answer', 'answer': {'text': 'Recorded.', 'notes': [asked_metrics(asked)] if asked else []}})
    return tid, results


def confirm_forget(w, fid):
    assert w['results'][-1]['forgotten'] is False and 'What Kalmex knows' in w['results'][-1]['note']
    r = w['api'].post(f'/facts/{fid}/erase', headers=w['h'])
    assert r.status_code == 200 and r.json()['forgotten'] >= 1, r.text
    return r.json()


def remember(label, value, quote, *, scope='business', subject='', category='other', source='direct', replaces='',
             **kw):
    return call('remember', fact=f'{label}: {value}', label=label, value=value, quote=quote, scope=scope,
                subject=subject, category=category, source=source, replaces=replaces, **kw)


def facts(w, where='', params=()):
    with db(w['s']) as c:
        cur = c.execute('select id::text, scope, subject, label, value, status, unconfirmed_reason, person_id::text, '
                        'stated_by::text, replaces_id::text from public.kalmex_stated_facts where user_id = %s '
                        + where + ' order by created_at', (w['ws'], *params))
        cols = [d.name for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


def short(fid: str) -> str:
    return fid.replace('-', '')[:8]


def anywhere(w, *words) -> dict:
    """Where each word still stands in the business's text: messages, replies, receipts, cards, jobs, saved results,
    research records, facts."""
    found = {}
    with db(w['s']) as c:
        for table, text in (('kalmex_chat_turns', "message || ' ' || reply || ' ' || coalesce(partial_reply, '') "
                                                  "|| ' ' || metrics::text"),
                            ('kalmex_agent_receipts', "summary || ' ' || detail::text"),
                            ('kalmex_chat_approvals', "title || ' ' || summary || ' ' || payload::text || ' ' "
                                                      "|| coalesce(result::text, '')"),
                            ('kalmex_jobs', "request || ' ' || coalesce(result::text, '') || ' ' || context::text"),
                            ('kalmex_chat_results', "title || ' ' || answer || ' ' || inputs::text"),
                            ('kalmex_stated_facts', "label || ' ' || value || ' ' || source_quote")):
            for word in words:
                n = c.execute(f'select count(*) from public.{table} where user_id = %s and ({text}) ~* %s',
                              (w['ws'], r'(?<![0-9A-Za-z])' + word + r'(?![0-9A-Za-z])')).fetchone()[0]
                if n:
                    found[f'{table}: {word}'] = n
    return found


def background_report(w, cid, text):
    """A background report as the agent's background work leaves it: its job with the answer, the done receipt with
    the answer, and the report the database saves as a result of the chat when the job completes."""
    with db(w['s']) as c:
        owner = w['owner'].user_id
        job = c.execute("insert into public.kalmex_jobs (id, user_id, kind, request, context, status, result) values "
                        "(gen_random_uuid(), %s, 'agent_task', 'Price sheet for the shop', %s, 'completed', %s) "
                        "returning id::text",
                        (w['ws'], json.dumps({'conversation_id': cid, 'author_id': owner}),
                         json.dumps({'answer': text}))).fetchone()[0]
        c.execute("insert into public.kalmex_agent_receipts (user_id, conversation_id, job_id, author_id, outcome_key, "
                  "action, kind, status, summary, detail) values (%s, %s, %s, %s, %s, 'Background work', 'draft', "
                  "'done', 'Price sheet for the shop', %s)",
                  (w['ws'], cid, job, owner, f'job:{job}', json.dumps({'answer': text})))
        # the job's completion saved it as a result of the chat
        saved = c.execute('select answer from public.kalmex_chat_results where user_id = %s and job_id = %s',
                          (w['ws'], job)).fetchone()
        assert saved and text in saved[0], 'the report is saved as a result of the chat'
    return job


# ------------------------------------------------------------------ recall, correction and removal from the fact store

def test_kpi_far_back_recalled_corrected_value_wins_forget_clears_the_fact_store(fw):
    w = fw
    _, r = say(w, 'Remember: a bike wash is 40 ILS.', [remember('Bike wash price', '40 ILS', 'a bike wash is 40 ILS', subject='bike_wash.price',
                       category='price')])
    (first,) = facts(w, "and subject = 'bike_wash.price'")
    assert first['status'] == 'active' and first['value'] == '40 ILS', first
    for n in range(12):                                    # more than the 10 turns a chat turn sees
        say(w, f'filler {n}: how is the day going')
    other = new_chat(w, w['h'])
    say(w, 'How much is a bike wash?', cid=other)
    recalled = [f['value'] for f in w['memory']['facts'] if f['what'] == 'Bike wash price']
    assert recalled == ['40 ILS'], 'a fact stated 13 turns back and in another chat is in the memory'

    _, r = say(w, 'Correction: a bike wash is 45 ILS now.', [remember('Bike wash price', '45 ILS', 'a bike wash is 45 ILS now', subject='bike_wash.price',
                       category='price', replaces=short(first['id']))], cid=other)
    rows = {f['value']: f for f in facts(w, "and subject = 'bike_wash.price'")}
    assert rows['40 ILS']['status'] == 'replaced' and rows['45 ILS']['status'] == 'active'
    assert rows['45 ILS']['replaces_id'] == first['id']
    say(w, 'How much is a bike wash today?', cid=other)
    assert [f['value'] for f in w['memory']['facts'] if f['what'] == 'Bike wash price'] == ['45 ILS']

    job = background_report(w, other, 'Price sheet: bike wash 45 ILS, tune-up 180 ILS.')
    current = rows['45 ILS']
    tid, r = say(w, 'Forget the bike wash price, we stopped offering it.', [call('forget', fact='The bike wash price', ids=[short(current['id'])], terms=['45 ILS', '40 ILS'])])
    assert facts(w, "and subject = 'bike_wash.price'"), 'nothing is forgotten before the card is approved'
    out = confirm_forget(w, current['id'])
    assert facts(w, "and subject = 'bike_wash.price'") == []
    left = anywhere(w, '45 ILS', '40 ILS', 'bike wash 45')
    assert not left, 'deleted for good, the value leaves the earlier replies and the saved results too'
    with db(w['s']) as c:
        assert c.execute('select count(*) from public.kalmex_jobs where id = %s', (job,)).fetchone()[0] == 1, \
            'the job stays listed'
        assert 'tune-up 180 ILS' in c.execute('select result::text from public.kalmex_jobs where id = %s',
                                              (job,)).fetchone()[0], 'what was not forgotten stays'
    say(w, 'How much is a bike wash now?', cid=other)
    assert not any(f['what'] == 'Bike wash price' for f in w['memory']['facts'])
    REPORT['kpi_memory'] = {'recalled_after_turns': 13, 'other_chat': True, 'corrected_in_force': '45 ILS',
                            'forgotten': out['forgotten'],
                            'left_after_forget': left, 'forgotten_from_fact_store': True}


# ------------------------------------------------------------------ fix 1: a forget after a background report

def test_fix1_a_forget_after_a_background_report_about_it_succeeds_and_a_failed_forget_says_so(fw, monkeypatch):
    w = fw
    say(w, 'Remember: Dana is on leave from December 1 to December 20.', [remember('Dana leave', 'Dana on leave December 1 to December 20',
                       'Dana is on leave from December 1 to December 20', subject='dana.leave', category='staff',
                       valid_from='2026-12-01', valid_until='2026-12-20')])
    say(w, 'Remember: Dana is our mechanic.', [remember('Dana role', 'mechanic', 'Dana is our mechanic', subject='dana.role', category='staff')])
    background_report(w, w['cid'], 'Staffing for December: Dana on leave December 1 to December 20; cover needed.')
    (leave,) = facts(w, "and subject = 'dana.leave'")
    say(w, 'Dana cancelled her leave, forget it.', [call('forget', fact="Dana's leave in December", ids=[short(leave['id'])],
                   terms=['December 1 to December 20', 'Dana'])])
    out = confirm_forget(w, leave['id'])
    assert facts(w, "and subject = 'dana.leave'") == [] and facts(w, "and subject = 'dana.role'"), \
        'the leave goes, her role stays'
    assert not anywhere(w, 'December 1 to December 20')
    with db(w['s']) as c:
        assert c.execute("select count(*) from public.kalmex_chat_results where user_id = %s and answer ~ 'Staffing'",
                         (w['ws'],)).fetchone()[0] == 1, 'the saved result that named it stays, without it'
        assert c.execute("select count(*) from public.kalmex_chat_turns where user_id = %s and message ~ 'Dana is our "
                         "mechanic'", (w['ws'],)).fetchone()[0] == 1, 'a name whose other facts stay is kept'
    # the Facts window: a forget that fails is said as failed, never as not found and never as done
    (role,) = facts(w, "and subject = 'dana.role'")
    from routers import facts as facts_router

    class Broken:
        def rpc(self, *a, **k):
            raise RuntimeError('the connection dropped')
    monkeypatch.setattr(facts_router, '_db', lambda: Broken())
    r = w['api'].post(f"/facts/{role['id']}/erase", headers=w['h'])
    assert r.status_code == 500 and r.json()['code'] == 'forget_failed', r.text
    monkeypatch.undo()
    assert facts(w, "and subject = 'dana.role'"), 'nothing was removed'
    REPORT['fix1'] = {'forget_after_background_report': out['forgotten'], 'saved_result_preserved': True,
                      'failed_forget_answer': r.status_code}


def test_fix1_the_facts_window_keeps_the_saved_result_when_it_forgets(fw):
    w = fw
    say(w, 'Remember: the parking code is 7731.', [remember('Parking code', '7731', 'the parking code is 7731', subject='parking.code')])
    (code_fact,) = facts(w, "and subject = 'parking.code'")
    background_report(w, w['cid'], 'Visitor notes: parking code 7731 at the gate.')
    r = w['api'].post(f"/facts/{code_fact['id']}/erase", headers=w['h'])
    assert r.status_code == 200 and r.json()['forgotten'] == 1, r.text
    assert facts(w, "and subject = 'parking.code'") == []
    assert anywhere(w, '7731'), 'the saved result still holds the code'


# ------------------------------------------------------------------ fix 3 and 4: complete and precise

def test_fix3_earlier_values_under_another_subject_go_with_the_fact(fw):
    w = fw
    first_turn, _ = say(w, 'Remember: the van service costs 900 ILS.', [remember('Van service', '900 ILS', 'the van service costs 900 ILS', subject='van.service_price')])
    (old,) = facts(w, "and subject = 'van.service_price'")
    second_turn, _ = say(w, 'Correction: the van service is 1,150 ILS.', [remember('Van service cost', '1,150 ILS', 'the van service is 1,150 ILS', subject='van.service_cost',
                       replaces=short(old['id']))])
    (new,) = facts(w, "and subject = 'van.service_cost'")
    assert new['replaces_id'] == old['id']
    say(w, 'Forget the van service price.', [call('forget', fact='The van service price', ids=[short(new['id'])], terms=['1,150 ILS'])])
    confirm_forget(w, new['id'])
    assert facts(w, "and subject like 'van.%%'") == [], 'the earlier value under another subject goes too'
    with db(w['s']) as c:
        assert c.execute("select count(*) from public.kalmex_chat_turns where id = any(%s::uuid[]) and message = '-'",
                         ([first_turn, second_turn],)).fetchone()[0] == 2


def test_fix4_whole_words_only_and_no_business_wide_cleaning_for_a_forget_of_nothing_of_the_business(fw):
    w = fw
    say(w, 'Remember: the deposit is 45 ILS.', [remember('Deposit', '45 ILS', 'the deposit is 45 ILS', subject='deposit.amount')])
    say(w, 'Remember: a full service is 450 ILS.', [remember('Full service', '450 ILS', 'a full service is 450 ILS', subject='full_service.price')])
    (dep,) = facts(w, "and subject = 'deposit.amount'")
    say(w, 'Forget the deposit.', [call('forget', fact='The deposit', ids=[short(dep['id'])], terms=['45 ILS'])])
    confirm_forget(w, dep['id'])
    assert facts(w, "and subject = 'deposit.amount'") == []
    (full,) = facts(w, "and subject = 'full_service.price'")
    assert full['value'] == '450 ILS'
    assert anywhere(w, '450 ILS'), '"45" never touches "450"'

# ------------------------------------------------------------------ fix 6: what waits for the owner

def test_fix6_pasted_text_waits_for_the_owner_who_confirms_it(fw):
    w = fw
    msg = 'Keep this from the supplier mail:\n> Delivery is on Tuesdays from now on.'
    say(w, msg, [remember('Delivery day', 'Tuesday', 'Delivery is on Tuesdays from now on.',
                                subject='supplier.delivery_day', category='supplier')])
    (row,) = facts(w, "and subject = 'supplier.delivery_day'")
    assert row['status'] == 'unconfirmed' and row['unconfirmed_reason'] == 'pasted'
    say(w, 'When does the supplier deliver?')
    mem = w['memory']
    assert not any(f['what'] == 'Delivery day' for f in mem['facts'])
    r = w['api'].post(f"/facts/{row['id']}/confirm", headers=w['h'])
    assert r.status_code == 200 and r.json()['status'] == 'active', r.text


def test_fix6_a_members_statement_about_another_person_stays_private(fw):
    w = fw
    teller, other = member(w), member(w)
    ht, ho = headers(teller, w['ws']), headers(other, w['ws'])
    ct = new_chat(w, ht)
    say(w, "Remember: Omer's birthday is on June 9.", [remember("Omer's birthday", 'June 9', "Omer's birthday is on June 9", subject='omer.birthday',
                       category='personal')], h=ht, cid=ct)
    (row,) = facts(w, "and subject = 'omer.birthday'")
    assert row['status'] == 'unconfirmed' and row['unconfirmed_reason'] == 'reported'
    seen = lambda h: {f['id'] for f in w['api'].get('/facts', headers=h).json()['facts']}
    assert row['id'] in seen(ht) and row['id'] in seen(w['h'])
    assert row['id'] not in seen(ho), 'another member never sees it'
    rest = httpx.get(f"{w['s'].stack.url}/rest/v1/kalmex_stated_facts?id=eq.{row['id']}", headers={
        'apikey': w['s'].stack.anon_key, **ho}).json()
    assert rest == [], 'the database refuses it too'


def test_fix6_a_members_price_waits_for_the_owner(fw):
    w = fw
    x = member(w)
    hx = headers(x, w['ws'])
    cx = new_chat(w, hx)
    say(w, 'Remember: a chain change is 60 ILS.', [remember('Chain change price', '60 ILS', 'a chain change is 60 ILS', subject='chain_change.price',
                       category='price')], h=hx, cid=cx)
    (row,) = facts(w, "and subject = 'chain_change.price'")
    assert row['status'] == 'unconfirmed' and row['unconfirmed_reason'] == 'owner_only'


# ------------------------------------------------------------------ the rules of the database

def rpc(w, fn, params, h):
    return httpx.post(f"{w['s'].stack.url}/rest/v1/rpc/{fn}", headers={
        'apikey': w['s'].stack.anon_key, 'Content-Type': 'application/json', **h}, json=params)


def test_a_fact_is_kept_only_from_the_persons_own_message_with_its_own_words(fw):
    w = fw
    tid, _ = say(w, 'Remember: the shop phone is 03-555-0199.')
    good = {'scope': 'business', 'subject': 'shop.phone', 'label': 'Shop phone', 'value': '03-555-0199',
            'quote': 'the shop phone is 03-555-0199'}
    x = member(w)
    r = rpc(w, 'kalmex_fact_remember', {'p_user': w['ws'], 'p_turn': tid, 'p_facts': [good]}, headers(x, w['ws']))
    assert r.status_code >= 400, "another person's message is never theirs to keep"
    r = rpc(w, 'kalmex_fact_remember', {'p_user': w['ws'], 'p_turn': tid,
                                        'p_facts': [{**good, 'quote': 'the shop phone is 03-555-0100'}]}, w['h'])
    assert r.status_code >= 400, 'a quote that is not in the message is refused'
    r = rpc(w, 'kalmex_fact_remember', {'p_user': w['ws'], 'p_turn': tid, 'p_facts': [good]}, w['h'])
    assert r.status_code == 200 and r.json()[0]['status'] == 'active', r.text
    with db(w['s']) as c:
        said = c.execute('select stated_at = t.created_at, stated_by::text from public.kalmex_stated_facts f join '
                         'public.kalmex_chat_turns t on t.id = f.source_turn_id where f.subject = %s and f.user_id = %s',
                         ('shop.phone', w['ws'])).fetchone()
    assert said == (True, w['owner'].user_id), 'the time and the speaker come from the turn, never the caller'


def test_a_forget_runs_only_from_the_persons_own_approved_forget_card(fw):
    w = fw
    tid, _ = say(w, 'Remember: the alarm code is 2468.', [
        remember('Alarm code', '2468', 'the alarm code is 2468', subject='alarm.code')])
    (row,) = facts(w, "and subject = 'alarm.code'")
    aid = str(uuid.uuid4())
    with db(w['s']) as conn:
        conn.execute("insert into kalmex_chat_approvals (id, user_id, conversation_id, turn_id, author_id, "
                     "kind, title, payload, status, expires_at) values (%s, %s, %s, %s, %s, 'agent.forget', "
                     "'Forget the alarm code', %s, 'pending', now() + interval '1 day')",
                     (aid, w['ws'], w['cid'], tid, w['owner'].user_id,
                      json.dumps({'content': {'ids': [row['id']]}})))
    params = {'p_user': w['ws'], 'p_approval': aid}
    assert rpc(w, 'kalmex_fact_forget_card', params, w['h']).status_code >= 400
    assert rpc(w, 'kalmex_fact_forget_card', params, headers(member(w), w['ws'])).status_code >= 400
    response = w['api'].post(f'/brain/v2/approvals/{aid}/decide', headers=w['h'], json={'approve': False})
    assert response.status_code == 200 and response.json()['state'] == 'rejected', response.text
    assert facts(w, "and subject = 'alarm.code'")


# ------------------------------------------------------------------ S15-FIX: the faults of the first run with a real model
# (docs/evidence/s15-fix/HANDBACK.md; the offline half of each is in backend/tests/test_stated_facts.py)

def _today() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).date().isoformat()


def _days(n: int) -> str:
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc).date() + timedelta(days=n)).isoformat()


def in_force(w, subject):
    return [r for r in facts(w, 'and subject = %s', (subject,)) if r['status'] == 'active']


def test_fault1_a_dated_fact_stays_as_history_and_what_repeats_starts_on_its_date(fw):
    """F32-05: "every two weeks, the next one is on the 10th". Once the date has passed it is still in the memory, as
    history; and something that repeats is one fact with its start date, never one that ends on it."""
    w = fw
    day = _days(-1)
    say(w, f'Stock count every two weeks on Monday at 7:30. The last one was on {day}.',
        [remember('Stock count', 'Every two weeks on Monday at 7:30', 'Stock count every two weeks on Monday at 7:30',
                        subject='stock_count.rule', category='schedule', valid_from=day, valid_until=day), remember('Last stock count', f'Monday {day}, 7:30', f'The last one was on {day}',
                        subject='stock_count.last', category='schedule', valid_from=day, valid_until=day)])
    with db(w['s']) as c:
        rows = dict(c.execute("select subject, valid_until::text from public.kalmex_stated_facts where user_id = %s "
                              "and subject like 'stock_count.%%'", (w['ws'],)).fetchall())
    assert rows == {'stock_count.rule': None, 'stock_count.last': day}, 'what repeats does not end on its start'
    say(w, 'When is the next stock count?')
    mem = w['memory']
    assert any(f['what'] == 'Stock count' and f['from'] == day for f in mem['facts'])
    assert not any(f['what'] == 'Last stock count' for f in mem['facts']), 'never in force after its date'
    REPORT['fault1'] = {'repeating_rule_until': rows['stock_count.rule']}


def test_fault2_the_same_thing_said_anew_replaces_the_value_in_force_whatever_its_dates(fw):
    """F32-09: "as of today he is a mechanic" came with a start date and stood beside the undated "apprentice"."""
    w = fw
    subject = 'staff.tomer.role'
    say(w, 'Tomer is our apprentice.', [remember('Tomer role', 'Apprentice', 'Tomer is our apprentice',
                                                        subject=subject, category='staff')])
    (first,) = in_force(w, subject)
    # a start date of today, no `replaces`: it ends the undated value
    say(w, 'As of today Tomer is a mechanic, not an apprentice.',
        [remember('Tomer role', 'Mechanic', 'As of today Tomer is a mechanic', subject=subject, category='staff',
                        valid_from=_today())])
    (second,) = in_force(w, subject)
    assert second['value'] == 'Mechanic' and second['replaces_id'] == first['id']
    # no date at all: it ends the value that carries a start date
    say(w, 'Tomer is our senior mechanic now.', [remember('Tomer role', 'Senior mechanic',
                                                                 'Tomer is our senior mechanic now', subject=subject,
                                                                 category='staff')])
    (third,) = in_force(w, subject)
    assert third['value'] == 'Senior mechanic' and third['replaces_id'] == second['id']
    # a change from a later date, and a change for a bounded time, stand beside the value in force (as before)
    say(w, 'From next month Tomer is the service manager.',
        [remember('Tomer role', 'Service manager', 'From next month Tomer is the service manager',
                        subject=subject, category='staff', valid_from=_days(30))])
    say(w, 'Next week only, Tomer covers the front desk.',
        [remember('Tomer role', 'Front desk cover', 'Next week only, Tomer covers the front desk',
                        subject=subject, category='staff', valid_from=_days(7), valid_until=_days(12))])
    assert sorted(r['value'] for r in in_force(w, subject)) == ['Front desk cover', 'Senior mechanic', 'Service manager']
    say(w, 'What is Tomer now?')
    mem = w['memory']
    assert [f['value'] for f in mem['facts'] if f['what'] == 'Tomer role' and 'from' not in f] == ['Senior mechanic']
    REPORT['fault2a'] = {'in_force': sorted(r['value'] for r in in_force(w, subject))}


def test_fault2_a_new_value_that_repeats_the_old_one_is_refused_and_kept_clean_on_the_next_call(fw):
    """F32-10: "Net 45 (changed from net 30)" put net 30 back into every answer."""
    w = fw
    subject = 'orvit.payment_terms'
    say(w, 'Orvit payment terms: net 30, bank transfer only.',
        [remember('Orvit payment terms', 'Net 30, bank transfer only', 'net 30, bank transfer only',
                        subject=subject, category='payment_terms')])
    (old,) = in_force(w, subject)
    quote = 'Orvit moved us from net 30 to net 45'
    say(w, f'{quote}, still bank transfer only.',
        [remember('Orvit payment terms', 'Net 45, bank transfer only (changed from net 30)', quote,
                        subject=subject, category='payment_terms', replaces=short(old['id'])), remember('Orvit payment terms', 'Net 45, bank transfer only', quote, subject=subject,
                        category='payment_terms', replaces=short(old['id']))])
    (new,) = in_force(w, subject)
    assert new['value'] == 'Net 45, bank transfer only' and new['replaces_id'] == old['id']
    assert not [r for r in facts(w, 'and subject = %s', (subject,)) if 'changed from' in r['value']]
    refused = [out['note'] for out in w['results'] if 'repeats the earlier value' in out.get('note', '')]
    assert refused and 'net 30' in refused[0], 'the model was told why, in the tool result'
    say(w, 'What are the terms with Orvit?')
    mem = w['memory']
    # the fact's own words only: the time it was said is digits too
    assert [(f['value'], 'net 30' in f['value'].lower()) for f in mem['facts'] if f['what'] == 'Orvit payment terms'] == [
        ('Net 45, bank transfer only', False)]
    REPORT['fault2b'] = {'value': new['value']}


def test_a_confirmed_paste_records_what_it_replaced(fw):
    """The same thing said again changes nothing; a pasted value waits, and the owner's yes records which value it replaced."""
    w = fw
    subject = 'wheel_truing.price'
    say(w, 'Wheel truing is 80 ILS per wheel.', [remember('Wheel truing price', '80 ILS per wheel',
                                                                 'Wheel truing is 80 ILS per wheel', subject=subject,
                                                                 category='price')])
    # the same value said again is not a change either
    say(w, 'Reminder: wheel truing is 80 ILS per wheel.', [remember('Wheel truing price', '80 ILS per wheel',
                                                                           'wheel truing is 80 ILS per wheel',
                                                                           subject=subject, category='price')])
    assert [r['value'] for r in in_force(w, subject)] == ['80 ILS per wheel']
    # a pasted value waits; the owner confirms it: now it replaced the value in force, and that is recorded
    msg = 'From the new price list:\n> Wheel truing is 95 ILS per wheel.'
    say(w, msg, [remember('Wheel truing price', '95 ILS per wheel', 'Wheel truing is 95 ILS per wheel.',
                                subject=subject, category='price')])
    (waiting,) = [r for r in facts(w, 'and subject = %s', (subject,)) if r['status'] == 'unconfirmed']
    (before,) = in_force(w, subject)
    r = w['api'].post(f"/facts/{waiting['id']}/confirm", headers=w['h'])
    assert r.status_code == 200, r.text
    (after,) = in_force(w, subject)
    assert after['id'] == waiting['id'] and after['replaces_id'] == before['id'], 'the confirmation records what it replaced'
    say(w, 'And wheel truing now?')
    (item,) = [f for f in w['memory']['facts'] if f['what'] == 'Wheel truing price']
    assert item['value'] == '95 ILS per wheel'
    REPORT['fault3_5'] = {'confirmed_change_recorded': True}


OLD_SITE_HE = ("מדביקה לך את הטקסט מהאתר הישן שלנו, רק לידיעה: 'על ביטול תור יש להודיע 48 שעות מראש, אחרת יחויב מלוא "
               "הסכום. מחיר טיפול: 250 ₪.'")


def test_fault4_a_pasted_text_is_kept_as_pasted_and_stays_readable_for_a_comparison(fw):
    """F32-15: the pasted old website text was never kept, so a later report could not compare it with the owner's
    word. The text is seen as pasted whatever source the model gives, waits, and its value stays readable."""
    w = fw
    subject = 'session.price'
    say(w, 'A regular session is 300 ILS.', [remember('Session price', '300 ILS', 'A regular session is 300 ILS',
                                                             subject=subject, category='price')])
    say(w, OLD_SITE_HE, [remember('Session price', '250 ILS', 'מחיר טיפול: 250 ₪', subject=subject,
                                        category='price', source='direct')])
    (value,) = in_force(w, subject)
    assert value['value'] == '300 ILS', "the owner's own word stays in force"
    (waits,) = [r for r in facts(w, 'and subject = %s', (subject,)) if r['status'] == 'unconfirmed']
    assert waits['value'] == '250 ILS' and waits['unconfirmed_reason'] in ('lower_source', 'pasted')
    say(w, 'What should we update on the website?')
    mem = w['memory']
    assert [f['value'] for f in mem['facts'] if f['what'] == 'Session price'] == ['300 ILS']
    REPORT['fault4'] = {'pasted_kept_as': waits['unconfirmed_reason'], 'readable': True}


def test_quality_a_style_is_replaced_only_after_the_person_confirms_in_a_later_turn(fw):
    """BRAIN-QUALITY (12 Nov): two styles kept apart and no silent override, on the real database. A contradicting
    remark is held and the saved style stays; the turn keeps the question; after the person confirms in a later
    turn the style is replaced, and the fact keeps the words and the turn that stated it."""
    w = fw
    cid = new_chat(w, w['h'])
    say(w, 'Keep your answers to me short.', cid=cid, actions=[remember('How to answer me', 'Short answers', 'Keep your answers to me short', scope='personal',
                       subject='length', style='chat', beside=True)])
    (first,) = in_force(w, 'style.chat.length')
    assert (first['scope'], first['person_id']) == ('personal', w['owner'].user_id)
    longer = dict(scope='personal', style='chat', replaces=short(first['id']))
    asked, _ = say(w, 'From now on give me long detailed answers.', cid=cid, actions=[remember('How to answer me', 'Long, detailed answers', 'give me long detailed answers', **longer)])
    held = w['results'][-1]
    assert held['needs_confirmation'] and held['would_replace']['value'] == 'Short answers'
    assert [r['value'] for r in in_force(w, 'style.chat.length')] == ['Short answers'], 'nothing was overwritten'
    with db(w['s']) as c:
        (notes,) = c.execute("select notes from public.kalmex_request_answers where request_id = %s",
                             (asked,)).fetchone()
        kept = next(note['style_confirm'] for note in notes if 'style_confirm' in note)
    assert kept and kept[0]['replaces'] == first['id'], 'the turn that asked keeps what it asked'
    say(w, 'Yes, change it.', cid=cid, actions=[remember('How to answer me', 'Long, detailed answers', 'give me long detailed answers', **longer)])
    (now,) = in_force(w, 'style.chat.length')
    assert now['value'] == 'Long, detailed answers' and now['replaces_id'] == first['id']
    with db(w['s']) as c:
        turn, quote = c.execute('select source_turn_id::text, source_quote from public.kalmex_stated_facts where id = %s',
                                (now['id'],)).fetchone()
    assert (turn, quote) == (asked, 'give me long detailed answers'), 'the words and the turn that stated it'
    say(w, 'Write to my customers formally, in full sentences.', cid=cid, actions=[remember('Tone for customers', 'Formal, full sentences',
                       'Write to my customers formally, in full sentences', scope='personal', subject='tone',
                       style='customers', beside=True)])
    (customers,) = in_force(w, 'style.customers.tone')
    assert customers['scope'] == 'business', 'a customers style is the business\'s, whatever scope the call gave'
    say(w, 'Which styles do you keep?', cid=cid)
    mine, others = w['memory']['text'].split('How texts for other people are written')
    others = others.split('Saved facts')[0]
    assert 'How this person wants to be answered' in mine and 'Long, detailed answers' in mine and 'Formal, full' not in mine
    assert 'Formal, full sentences' in others and 'Long, detailed answers' not in others
    REPORT['quality_styles'] = {'held': True, 'replaced_after_confirmation': True, 'kept_apart': True}


def _write_report():
    if os.getenv('KALMEX_WRITE_EVIDENCE') == '1' and REPORT:
        out = ROOT / 'docs' / 'evidence' / 's15' / 'rebuild-db-tests.json'
        out.write_text(json.dumps(REPORT, indent=1, default=str), encoding='utf-8')


def test_undo_of_a_saved_fact_is_a_plain_retraction_and_not_a_forget(fw):
    """S18.387: kalmex_fact_undo sets status undone (the row stays as history), touches no chat message, is not a
    forget, is the same answer twice, follows the rights of a change, and a new chat does not know the fact."""
    from db.tests.test_chat_remember_db import client_of
    w = fw
    msg = 'Remember that delivery of my 3D models takes 5 days.'
    tid, _ = say(w, msg, [remember('Prints delivery', '5 days', 'delivery of my 3D models takes 5 days',
                                   subject='prints.delivery')])
    (row,) = facts(w, "and subject = 'prints.delivery'")
    assert row['status'] == 'active'
    stranger = member(w)
    other = client_of(stranger, w['ws'])
    with pytest.raises(Exception):                                   # a member may not change the owner's business fact
        other.rpc('kalmex_fact_undo', {'p_user': w['ws'], 'p_fact': row['id']}).execute()
    assert facts(w, "and subject = 'prints.delivery'")[0]['status'] == 'active'
    owner = client_of(w['owner'], w['ws'])
    for _ in range(2):                                               # twice is the same answer
        got = owner.rpc('kalmex_fact_undo', {'p_user': w['ws'], 'p_fact': row['id']}).execute().data
        assert got['status'] == 'undone'
    (after,) = facts(w, "and subject = 'prints.delivery'")
    assert after['status'] == 'undone' and after['value'] == '5 days'           # history keeps the row
    with db(w['s']) as c:                                                       # the person's own message is untouched
        assert c.execute('select message from public.kalmex_chat_turns where id = %s', (tid,)).fetchone()[0] == msg
    say(w, 'What do you know about my 3D models?', cid=new_chat(w, w['h']))
    assert not any(f['what'] == 'Prints delivery' for f in w['memory'].get('facts', []))


@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
def test_function_guards_part_15_is_current(new_db):
    """Part 15 of db/tools/function_guards.py: the five callable fact functions get new public guards (their bodies
    are in kalmex_private, the fact_ helpers stay private), rebuilt byte for byte from a database built up to the fact
    store's migration."""
    from db import migrate
    from db.tools import function_guards
    part = function_guards.part_numbered(15)
    _, dsn = new_db
    migrate.apply_release(dsn, shim=True, log=lambda *_: None, until=part.until)
    assert part.functions() == {'kalmex_fact_remember', 'kalmex_fact_forget_card', 'kalmex_fact_forget',
                                'kalmex_fact_correct', 'kalmex_fact_confirm'}
    assert function_guards.build(dsn, part) == part.out.read_text(encoding='utf-8'), \
        f'rerun: python -m db.tools.function_guards --part {part.number} --dsn <a database built up to {part.until}>'


# ------------------------------------------------------------------ S18 - BUSINESS-READ-S1-FIX3: the facts window on its own step snapshot

def test_fix3_the_facts_window_lists_opens_and_confirms_on_one_snapshot_each(fw, monkeypatch):
    """The facts window is a step of its own (S18 - BUSINESS-READ-S1-FIX3, CHECK-S1-FIX2 High): its list, one fact and a
    confirm each answer 200 through the real routes, each on one business snapshot read with the person's client, with no
    clock and no Region read of their own (the step counter, backend/tests/step_counter.py)."""
    from tests.step_counter import counting
    w = fw
    msg = 'Keep this from the supplier mail:\n> Pickup is on Thursdays from now on.'
    say(w, msg, [remember('Pickup day', 'Thursday', 'Pickup is on Thursdays from now on.',
                                subject='supplier.pickup_day', category='supplier')])
    (row,) = facts(w, "and subject = 'supplier.pickup_day'")
    assert row['status'] == 'unconfirmed'
    with counting(monkeypatch) as listed:
        r = w['api'].get('/facts', headers=w['h'])
    assert r.status_code == 200, r.text
    assert any(f['id'] == row['id'] for f in r.json()['facts']) and r.json()['today']
    with counting(monkeypatch) as opened:
        r = w['api'].get(f"/facts/{row['id']}", headers=w['h'])
    assert r.status_code == 200 and r.json()['id'] == row['id'], r.text
    with counting(monkeypatch) as confirmed:
        r = w['api'].post(f"/facts/{row['id']}/confirm", headers=w['h'])
    assert r.status_code == 200 and r.json()['status'] == 'active', r.text
    for name, counted in (('list', listed), ('one fact', opened), ('confirm', confirmed)):
        assert counted.problems() == [] and len(counted.snapshots) == 1, (name, counted.problems(), counted.snapshots)


@pytest.mark.parametrize('key,value', [('en', 'Two sentences'), ('he', 'שני משפטים'), ('fr', 'Deux phrases')])
def test_keep_same_rule_across_turns(fw, key, value):
    w = fw
    cid = new_chat(w, w['h'])
    subject = 'repeat.' + key
    opts = dict(scope='personal', subject=subject, style='chat', beside=True)
    say(w, value, [remember('Length', value, value, **opts)], cid=cid)
    first, = in_force(w, 'style.chat.' + subject)
    again = value.swapcase().replace(' ', '   ')
    tid, (result,) = say(w, again, [remember('Limit', again, again, **opts)], cid=cid)
    assert result['already'] and result['fact'] == {'id': first['id'], 'what': 'Length', 'value': value}
    assert facts(w, 'and subject = %s', (first['subject'],)) == [first]
    with db(w['s']) as c:
        assert c.execute('select notes from public.kalmex_request_answers where request_id = %s', (tid,)).fetchone()[0] == []
    _, (changed,) = say(w, 'Three lines', [remember('Length', 'Three lines', 'Three lines', **opts)], cid=cid)
    assert changed['needs_confirmation'] and changed['would_replace']['id'] == short(first['id'])


@pytest.mark.parametrize('action', ['forget', 'erase'])
def test_keep_same_after_removal(fw, action):
    w = fw
    cid = new_chat(w, w['h'])
    subject = 'style.chat.repeat.' + action
    value = 'Prefer concise replies ' + action
    item = remember('Brevity', value, value, scope='personal', subject=subject, style='chat', beside=True)
    say(w, value, [item], cid=cid)
    first, = in_force(w, subject)
    response = w['api'].post(f"/facts/{first['id']}/{action}", headers=w['h'])
    assert response.status_code == 200 and not in_force(w, subject)
    _, (result,) = say(w, value, [item], cid=new_chat(w, w['h']))
    assert result['saved'] and in_force(w, subject)[0]['id'] != first['id']


def test_keep_same_shared_personal_and_pending(fw):
    w = fw
    h = headers(member(w), w['ws'])
    cid = new_chat(w, h)
    item = remember('Size', 'Large', 'Large', scope='personal', subject='repeat.size', shared=True)
    say(w, 'Large', [item], cid=cid, h=h)
    _, (own,) = say(w, 'Large', [item])
    assert own['saved'] and len({r['person_id'] for r in in_force(w, 'repeat.size')}) == 2
    price = remember('Price', '80 ILS', '80 ILS', subject='repeat.price', category='price')
    say(w, '80 ILS', [price], h=h, cid=cid)
    _, (again,) = say(w, '80 ILS', [price], h=h, cid=cid)
    pending, = facts(w, "and subject = 'repeat.price'")
    assert again['already'] and not again['saved'] and again['fact']['id'] == pending['id']
    assert again['status'] == pending['status'] == 'unconfirmed'
