"""Facts, corrections and their rights through the current request writer, the fact store's own door and the Facts window."""
from __future__ import annotations

import json

import httpx
import psycopg
import pytest

from db.tests import chat_fakes
from db.tests.chat_stream_fakes import business_with_a_key
from db.tests.facts_read import facts_of, facts_text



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


def say(w, message, facts=(), *, h=None, cid=None):
    """A message of the person: what the chat reads of the store before it, the facts written from its own words, its answer."""
    from db.tests.test_chat_remember_db import client_of, written
    from db.tests.test_request_record import as_person, begin, call as request_call

    person = w['people'][(h or w['h'])['Authorization'].removeprefix('Bearer ')]
    cid = cid or w['cid']
    client = client_of(person, w['ws'])
    with db(w['s']) as conn:
        tid, _ = begin(conn, person, w['ws'], cid, message)
    w['memory'] = {'facts': facts_of(client, w['ws'], person.user_id), 'text': facts_text(client, w['ws'], person.user_id)}
    results = [written({**w, 'who': person}, 'who', tid, **fact) for fact in facts]
    with db(w['s']) as conn, as_person(conn, person, w['ws']):
        request_call(conn, 'kalmex_request_answer', w['ws'], tid, {'kind': 'answer', 'text': 'Recorded.'})
    return tid, results


def erase(w, fid):
    r = w['api'].post(f'/facts/{fid}/erase', headers=w['h'])
    assert r.status_code == 200 and r.json()['forgotten'] >= 1, r.text
    return r.json()


def remember(label, value, quote, *, subject, **more):
    return dict(label=label, value=value, quote=quote, subject=subject, **more)


def facts(w, where='', params=()):
    with db(w['s']) as c:
        cur = c.execute('select id::text, scope, subject, label, value, status, unconfirmed_reason, person_id::text, '
                        'stated_by::text, replaces_id::text from public.kalmex_stated_facts where user_id = %s '
                        + where + ' order by created_at', (w['ws'], *params))
        cols = [d.name for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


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
                       category='price', replaces=first['id'])], cid=other)
    rows = {f['value']: f for f in facts(w, "and subject = 'bike_wash.price'")}
    assert rows['40 ILS']['status'] == 'replaced' and rows['45 ILS']['status'] == 'active'
    assert rows['45 ILS']['replaces_id'] == first['id']
    say(w, 'How much is a bike wash today?', cid=other)
    assert [f['value'] for f in w['memory']['facts'] if f['what'] == 'Bike wash price'] == ['45 ILS']

    job = background_report(w, other, 'Price sheet: bike wash 45 ILS, tune-up 180 ILS.')
    current = rows['45 ILS']
    say(w, 'Forget the bike wash price, we stopped offering it.')
    assert facts(w, "and subject = 'bike_wash.price'"), 'words alone forget nothing: a card and its yes do, or the Facts window'
    out = erase(w, current['id'])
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


# ------------------------------------------------------------------ A forget after a background report

def test_a_forget_after_a_background_report_about_it_succeeds_and_a_failed_forget_says_so(fw, monkeypatch):
    w = fw
    say(w, 'Remember: Dana is on leave from December 1 to December 20.', [remember('Dana leave', 'Dana on leave December 1 to December 20',
                       'Dana is on leave from December 1 to December 20', subject='dana.leave', category='staff',
                       valid_from='2026-12-01', valid_until='2026-12-20')])
    say(w, 'Remember: Dana is our mechanic.', [remember('Dana role', 'mechanic', 'Dana is our mechanic', subject='dana.role', category='staff')])
    background_report(w, w['cid'], 'Staffing for December: Dana on leave December 1 to December 20; cover needed.')
    (leave,) = facts(w, "and subject = 'dana.leave'")
    say(w, 'Dana cancelled her leave, forget it.')
    out = erase(w, leave['id'])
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


def test_the_facts_window_keeps_the_saved_result_when_it_forgets(fw):
    w = fw
    say(w, 'Remember: the parking code is 7731.', [remember('Parking code', '7731', 'the parking code is 7731', subject='parking.code')])
    (code_fact,) = facts(w, "and subject = 'parking.code'")
    background_report(w, w['cid'], 'Visitor notes: parking code 7731 at the gate.')
    r = w['api'].post(f"/facts/{code_fact['id']}/erase", headers=w['h'])
    assert r.status_code == 200 and r.json()['forgotten'] == 1, r.text
    assert facts(w, "and subject = 'parking.code'") == []
    assert anywhere(w, '7731'), 'the saved result still holds the code'


# ------------------------------------------------------------------ Complete and precise

def test_earlier_values_under_another_subject_go_with_the_fact(fw):
    w = fw
    first_turn, _ = say(w, 'Remember: the van service costs 900 ILS.', [remember('Van service', '900 ILS', 'the van service costs 900 ILS', subject='van.service_price')])
    (old,) = facts(w, "and subject = 'van.service_price'")
    second_turn, _ = say(w, 'Correction: the van service is 1,150 ILS.', [remember('Van service cost', '1,150 ILS', 'the van service is 1,150 ILS', subject='van.service_cost',
                       replaces=old['id'])])
    (new,) = facts(w, "and subject = 'van.service_cost'")
    assert new['replaces_id'] == old['id']
    say(w, 'Forget the van service price.')
    erase(w, new['id'])
    assert facts(w, "and subject like 'van.%%'") == [], 'the earlier value under another subject goes too'
    with db(w['s']) as c:
        assert c.execute("select count(*) from public.kalmex_chat_turns where id = any(%s::uuid[]) and message = '-'",
                         ([first_turn, second_turn],)).fetchone()[0] == 2


def test_whole_words_only_and_no_business_wide_cleaning_for_a_forget_of_nothing_of_the_business(fw):
    w = fw
    say(w, 'Remember: the deposit is 45 ILS.', [remember('Deposit', '45 ILS', 'the deposit is 45 ILS', subject='deposit.amount')])
    say(w, 'Remember: a full service is 450 ILS.', [remember('Full service', '450 ILS', 'a full service is 450 ILS', subject='full_service.price')])
    (dep,) = facts(w, "and subject = 'deposit.amount'")
    say(w, 'Forget the deposit.')
    erase(w, dep['id'])
    assert facts(w, "and subject = 'deposit.amount'") == []
    (full,) = facts(w, "and subject = 'full_service.price'")
    assert full['value'] == '450 ILS'
    assert anywhere(w, '450 ILS'), '"45" never touches "450"'

# ------------------------------------------------------------------ What waits for the owner

def test_pasted_text_waits_for_the_owner_who_confirms_it(fw):
    w = fw
    msg = 'Keep this from the supplier mail:\n> Delivery is on Tuesdays from now on.'
    say(w, msg, [remember('Delivery day', 'Tuesday', 'Delivery is on Tuesdays from now on.', source='pasted',
                          subject='supplier.delivery_day', category='supplier')])
    (row,) = facts(w, "and subject = 'supplier.delivery_day'")
    assert row['status'] == 'unconfirmed' and row['unconfirmed_reason'] == 'pasted'
    say(w, 'When does the supplier deliver?')
    mem = w['memory']
    assert not any(f['what'] == 'Delivery day' for f in mem['facts'])
    r = w['api'].post(f"/facts/{row['id']}/confirm", headers=w['h'])
    assert r.status_code == 200 and r.json()['status'] == 'active', r.text


def test_a_members_statement_about_another_person_stays_private(fw):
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


def test_a_members_price_waits_for_the_owner(fw):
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


def test_a_rejected_forget_card_leaves_the_fact(fw):
    from db.tests.test_chat_remember_db import forget_card, press
    w = fw
    tid, _ = say(w, 'Remember: the alarm code is 2468.', [
        remember('Alarm code', '2468', 'the alarm code is 2468', subject='alarm.code')])
    (row,) = facts(w, "and subject = 'alarm.code'")
    aid = forget_card(w, 'owner', w['cid'], tid, [row['id']])
    response = press(w, 'owner', aid, 'reject')
    assert response.status_code == 200 and response.json()['state'] == 'rejected', response.text
    assert facts(w, "and subject = 'alarm.code'") == [row]


# ------------------------------------------------------------------ faults seen with a real model
# (the offline half of each is in backend/tests/test_stated_facts.py)

def _today() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).date().isoformat()


def _days(n: int) -> str:
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc).date() + timedelta(days=n)).isoformat()


def in_force(w, subject):
    return [r for r in facts(w, 'and subject = %s', (subject,)) if r['status'] == 'active']


def test_fault1_a_dated_fact_is_not_in_force_after_its_date_and_one_with_a_start_only_stays(fw):
    """Said: "every two weeks, the last one was yesterday"."""
    w = fw
    day = _days(-1)
    say(w, f'Stock count every two weeks on Monday at 7:30. The last one was on {day}.', [
        remember('Stock count', 'Every two weeks on Monday at 7:30', 'Stock count every two weeks on Monday at 7:30',
                 subject='stock_count.rule', category='schedule', valid_from=day),
        remember('Last stock count', f'Monday {day}, 7:30', f'The last one was on {day}',
                 subject='stock_count.last', category='schedule', valid_from=day, valid_until=day)])
    say(w, 'When is the next stock count?')
    mem = w['memory']
    assert any(f['what'] == 'Stock count' and f['from'] == day for f in mem['facts'])
    assert not any(f['what'] == 'Last stock count' for f in mem['facts']), 'never in force after its date'
    assert next(f for f in w['api'].get('/facts', headers=w['h']).json()['facts'] if f['label'] == 'Last stock count')['in_force'] == 'ended'


def test_fault2_the_same_thing_said_anew_replaces_the_value_in_force_whatever_its_dates(fw):
    """Said: "as of today he is a mechanic" came with a start date and stood beside the undated "apprentice"."""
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
                          subject=subject, category='price', source='pasted')])
    (waiting,) = [r for r in facts(w, 'and subject = %s', (subject,)) if r['status'] == 'unconfirmed']
    (before,) = in_force(w, subject)
    r = w['api'].post(f"/facts/{waiting['id']}/confirm", headers=w['h'])
    assert r.status_code == 200, r.text
    (after,) = in_force(w, subject)
    assert after['id'] == waiting['id'] and after['replaces_id'] == before['id'], 'the confirmation records what it replaced'
    say(w, 'And wheel truing now?')
    (item,) = [f for f in w['memory']['facts'] if f['what'] == 'Wheel truing price']
    assert item['value'] == '95 ILS per wheel'


OLD_SITE_HE = ("מדביקה לך את הטקסט מהאתר הישן שלנו, רק לידיעה: 'על ביטול תור יש להודיע 48 שעות מראש, אחרת יחויב מלוא "
               "הסכום. מחיר טיפול: 250 ₪.'")


def test_fault4_a_pasted_text_is_kept_as_pasted_and_stays_readable_for_a_comparison(fw):
    """A pasted text about something the owner stated themselves waits, and its value stays readable."""
    w = fw
    subject = 'session.price'
    say(w, 'A regular session is 300 ILS.', [remember('Session price', '300 ILS', 'A regular session is 300 ILS',
                                                             subject=subject, category='price')])
    say(w, OLD_SITE_HE, [remember('Session price', '250 ILS', 'מחיר טיפול: 250 ₪', subject=subject,
                                        category='price', source='pasted')])
    (value,) = in_force(w, subject)
    assert value['value'] == '300 ILS', "the owner's own word stays in force"
    (waits,) = [r for r in facts(w, 'and subject = %s', (subject,)) if r['status'] == 'unconfirmed']
    assert waits['value'] == '250 ILS' and waits['unconfirmed_reason'] in ('lower_source', 'pasted')
    say(w, 'What should we update on the website?')
    mem = w['memory']
    assert [f['value'] for f in mem['facts'] if f['what'] == 'Session price'] == ['300 ILS']


def test_the_two_styles_are_kept_apart_and_each_replaces_only_itself(fw):
    """How to answer this person and how texts for other people are written, kept as the chat keeps them."""
    from db.tests.test_chat_remember_db import kept
    w = fw

    def keep(words, about, value, kind):
        kept(w, 'owner', say(w, words, cid=new_chat(w, w['h']))[0], about, value, words, kind=kind)
    keep('Keep your answers to me short.', 'How long answers are', 'Short answers', 'answer_length')
    (first,) = in_force(w, 'style.chat.length')
    assert (first['scope'], first['person_id']) == ('personal', w['owner'].user_id)
    keep('Write to my customers formally, in full sentences.', 'Tone for customers', 'Formal, full sentences', 'writing_style')
    keep('From now on give me long detailed answers.', 'Answer length', 'Long, detailed answers', 'answer_length')
    (now,) = in_force(w, 'style.chat.length')
    assert now['value'] == 'Long, detailed answers' and now['replaces_id'] == first['id'], 'one length in force'
    (customers,) = [r for r in facts(w) if r['subject'].startswith('style.customers.') and r['status'] == 'active']
    assert customers['scope'] == 'business'
    say(w, 'Which styles do you keep?')
    mine, others = w['memory']['text'].split('How texts for other people are written')
    others = others.split('Saved facts')[0]
    assert 'How this person wants to be answered' in mine and 'Long, detailed answers' in mine and 'Formal, full' not in mine
    assert 'Formal, full sentences' in others and 'Long, detailed answers' not in others


def test_undo_of_a_saved_fact_is_a_plain_retraction_and_not_a_forget(fw):
    """kalmex_fact_undo sets status undone (the row stays as history), touches no chat message, is not a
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


# ------------------------------------------------------------------ the facts window on its own step snapshot

def test_the_facts_window_lists_opens_and_confirms_on_one_snapshot_each(fw, monkeypatch):
    """The facts window is a step of its own: its list, one fact and a
    confirm each answer 200 through the real routes, each on one business snapshot read with the person's client, with no
    clock and no Region read of their own (the step counter, backend/tests/step_counter.py)."""
    from tests.step_counter import counting
    w = fw
    msg = 'Keep this from the supplier mail:\n> Pickup is on Thursdays from now on.'
    say(w, msg, [remember('Pickup day', 'Thursday', 'Pickup is on Thursdays from now on.', source='pasted',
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


@pytest.mark.parametrize('action', ['forget', 'erase'])
def test_a_preference_said_again_after_it_was_removed_is_kept_anew(fw, action):
    from db.tests.test_chat_remember_db import kept
    w = fw
    value, about = 'Prefer concise replies ' + action, 'Brevity ' + action

    def keep():
        kept(w, 'owner', say(w, value, cid=new_chat(w, w['h']))[0], about, value, value, kind='answer_style')
        (row,) = [r for r in facts(w, 'and label = %s', (about,)) if r['status'] == 'active']
        return row['id']
    first = keep()
    assert keep() == first, 'the same preference said twice is one'
    response = w['api'].post(f'/facts/{first}/{action}', headers=w['h'])
    assert response.status_code == 200 and not [r for r in facts(w, 'and label = %s', (about,)) if r['status'] == 'active']
    assert keep() != first


def test_the_same_personal_fact_of_two_people_is_kept_for_each(fw):
    from db.tests.test_chat_remember_db import kept
    w = {**fw, 'other': member(fw)}
    for who in ('other', 'owner'):
        h = headers(w[who], w['ws'])
        kept(w, who, say(w, 'My size is large', cid=new_chat(w, h), h=h)[0], 'Size', 'Large', 'My size is large', kind='me')
    assert {r['person_id'] for r in facts(w, "and label = 'Size'") if r['status'] == 'active'} == {w['owner'].user_id, w['other'].user_id}
