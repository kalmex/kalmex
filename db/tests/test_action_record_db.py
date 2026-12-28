"""Transaction, caller and privacy evidence for the action registry."""
import json

import pytest
import psycopg

from db.tests.test_actions_registry_db import asked, card, receipt, window
from db.tests.test_request_record import as_person, begin, call, db, team  # noqa: F401
from db.tests.test_rule_identity import draft, save

pytestmark = pytest.mark.isolation


def test_member_personal_events_are_invisible_even_to_admins(team):
    t = team
    s, ws, member = t['s'], t['ws'], t['member']
    before = {role: asked(t, t[role], 'total')['count'] for role in ('member', 'admin', 'owner')}
    fid = save(s, ws, member, draft('action', value='One private sentence'))
    with db(s) as c:
        c.execute("update public.kalmex_stated_facts set status='forgotten',forgotten_at=now(),"
                  "forgotten_by=%s where id=%s", (member.user_id, fid))
        c.execute('delete from public.kalmex_stated_facts where id=%s', (fid,))
    mine = asked(t, member, 'list')
    assert mine['count'] == before['member'] + 3
    assert {r['kind'] for r in mine['rows']} >= {'rule', 'forgotten', 'erased'}
    assert 'private sentence' not in str(mine)
    for role in ('owner', 'admin'):
        assert asked(t, t[role], 'total')['count'] == before[role]
        assert window(s, t[role], ws)['count'] == before[role]
    assert s.call('GET', '/background/actions', t['other'].token, ws).status_code in (403, 404)


def test_business_across_chats_and_failed_transaction(team):
    t = team
    s, ws, owner = t['s'], t['ws'], t['owner']
    member_before = asked(t, t['member'], 'total')['count']
    fid = save(s, ws, owner, draft('business', customer=True))
    before = asked(t, owner, 'total')['count']
    with db(s) as c:
        with pytest.raises(psycopg.errors.DivisionByZero):
            with c.transaction():
                c.execute('delete from public.kalmex_stated_facts where id=%s', (fid,))
                c.execute('select 1/0')
        assert c.execute('select count(*) from public.kalmex_stated_facts where id=%s', (fid,)).fetchone()[0] == 1
    assert asked(t, owner, 'total')['count'] == before
    assert 'Rule kept' in str(asked(t, owner, 'list'))
    assert asked(t, t['member'], 'total')['count'] == member_before
    # a member's rule for the business waits for a yes: nothing was kept until it is confirmed
    waiting = save(s, ws, t['member'], draft('pending', customer=True))
    with db(s) as c:
        assert c.execute('select status from public.kalmex_stated_facts where id=%s', (waiting,)).fetchone()[0] == 'unconfirmed'
        assert asked(t, owner, 'total')['count'] == before
        c.execute("update public.kalmex_stated_facts set status='active', unconfirmed_reason=null, "
                  'confirmed_by=%s, confirmed_at=now() where id=%s', (owner.user_id, waiting))
    assert asked(t, owner, 'total')['count'] == before + 1


def test_stale_refusal_and_same_title_different_outcomes(team):
    from services.stated_facts.provider import _conflict

    t = team
    s, ws, owner, cid = t['s'], t['ws'], t['owner'], t['owner_chat']
    fact = save(s, ws, owner, draft('review', value='At most four sentences'))
    assert _conflict()['conflict'] and not _conflict()['saved']
    with db(s) as c:
        c.execute("update public.kalmex_stated_facts set status='forgotten',forgotten_at=now(),"
                  "forgotten_by=%s where id=%s", (owner.user_id, fact))
        rid, _ = begin(c, owner, ws, cid)
        with as_person(c, owner, ws):
            call(c, 'kalmex_request_outcome', ws, rid, {'outcome': 'answer', 'answer': {
                'text': 'Unchanged.', 'notes': [{'key': 'tool.refused', 'refusals': [
                    {'tool': 'remember', 'field': 'fact', 'rule': 'stale'}]}]}})
        receipt(c, ws, cid, owner, 'order', 'record', 'done', 'Order', 'Order', {'outcome': 'done'})
        card(c, ws, cid, owner, 'rejected', 'Order')
        card(c, ws, cid, owner, 'pending', 'Approval')
    from services.agent.evidence import actions, ladder
    lookup = asked(t, owner, 'list', period='today')
    rows = lookup['rows']
    scope = ladder.Scope(action_rows=actions.read(json.dumps(lookup)), business=True)
    result = ladder.check_reply('\n'.join(row['citation'] for row in rows), scope)
    assert result.step.lines == []
    assert set(result.said) >= {'Completed - "Order".', 'Rejected - "Order".', 'Waiting - "Approval".',
                                'Rule kept (forgotten since).', 'Fact forgotten.', 'Fact change refused.'}
    assert {r['group'] for r in rows if r.get('title') == 'Order'} == {'rejected', 'done'}
    assert any(r.get('kind') == 'refused' and r['citation'].endswith(':refused]]') for r in rows)
    assert any(r.get('title') == 'Approval' and r['group'] == 'waiting' for r in rows)
    assert 'Fact change refused' not in str(asked(t, t['admin'], 'list'))


@pytest.mark.parametrize('tool', ('create_task', 'save_customer'))
def test_local_receipt_exists_before_publish_and_rolls_back_with_write(team, tool):
    from db.tests.test_registry_work_db import quick_item

    t = team
    ws, owner, cid = t['ws'], t['owner'], t['owner_chat']
    with db(t['s']) as c:
        wid, rid = quick_item(c, owner, ws, cid, tool)
        key = 'test:' + wid
        c.execute("insert into kalmex_private.work_actions(action_key,user_id,work_item_id,tool,generation)"
                  " values (%s,%s,%s,%s,1)", (key, ws, wid, tool))
        with pytest.raises(psycopg.errors.DivisionByZero):
            with c.transaction():
                c.execute('set local role service_role')
                if tool == 'create_task':
                    c.execute("insert into public.tasks(user_id,title,created_by,agent,write_claim)"
                              " values (%s,'Steel',%s,'kalmex',%s)", (ws, owner.user_id, key))
                else:
                    c.execute("insert into public.kalmex_customers(user_id,name,created_by,write_claim)"
                              " values (%s,'Steel',%s,%s)", (ws, owner.user_id, key))
                c.execute('reset role')
                assert c.execute("select status,summary from public.kalmex_agent_receipts where user_id=%s "
                                 "and request_id=%s and outcome_key=%s", (ws, rid, key)).fetchall() == [('done', 'Steel')]
                c.execute('select 1/0')
        assert not c.execute('select from public.kalmex_agent_receipts where outcome_key=%s', (key,)).fetchall()


def test_pending_mailbox_attempt_cannot_be_claimed_again(team):
    t = team
    ws, owner, cid = t['ws'], t['owner'], t['owner_chat']
    with db(t['s']) as c:
        rid, _ = begin(c, owner, ws, cid)

        def start(attempt):
            return call(c, 'kalmex_request_receipt_record', ws, cid, rid, None, None, None, None,
                        'draft:' + rid, {'action': 'Save draft', 'status': 'running', 'kind': 'draft',
                                         'detail': {'attempt': attempt, 'outcome': 'unknown', 'saved_to': 'gmail'}})

        assert start('first')['detail']['attempt'] == 'first'
        assert start('second')['detail']['attempt'] == 'first'
    assert any(r['group'] == 'not_confirmed' and r.get('title') == 'Save draft'
               for r in asked(t, owner, 'list')['rows'])


def test_a_kept_fact_is_named_until_it_is_forgotten_and_its_acts_are_the_callers_own(team):
    t = team
    s, ws, member = t['s'], t['ws'], t['member']
    fact = dict(subject='hours.friday', scope='personal', category='other', label='Friday closing time', value='15:00',
                quote='I close at 15:00 on Fridays')
    fid = save(s, ws, member, fact)
    assert 'Fact kept: Friday closing time' in str(asked(t, member, 'list'))
    row = next(r for r in window(s, member, ws)['rows'] if r['title'] == 'Friday closing time: 15:00')
    assert 'forget' in row['can'] and 'change' in row['can']
    read = lambda who, workspace=ws: window(s, who, workspace, rows=row['key'])['rows']  # noqa: E731
    assert read(member)[0]['title'] == row['title']
    assert read(t['owner']) == read(t['admin']) == read(t['other'], t['other_ws']) == [], 'a key opens nothing for anyone else'
    for role in ('owner', 'admin'):
        assert 'Friday closing' not in str(asked(t, t[role], 'list')) + str(window(s, t[role], ws))
    with db(s) as c:
        c.execute("update public.kalmex_stated_facts set status='forgotten',forgotten_at=now(),"
                  "forgotten_by=%s where id=%s", (member.user_id, fid))
    assert 'Friday closing' not in str(asked(t, member, 'list')) + str(window(s, member, ws))
    assert read(member)[0]['can'] == ['restore'] and read(member)[0]['fact']['state'] == 'forgotten'


def test_who_may_undo_change_or_restore_is_the_acts_own_rule(team):
    """One business fact said in the owner's chat: what each person is offered, and that the offer follows the role, the
    chat and what became of the fact."""
    from db.tests.test_registry_costs_rights import client_of
    t = team
    s, ws, owner, member, cid = t['s'], t['ws'], t['owner'], t['member'], t['owner_chat']
    with db(s) as c:
        rid, _ = begin(c, owner, ws, cid, 'The oven supplier is North')
        c.execute("insert into public.kalmex_stated_facts (user_id, scope, subject, label, value, authority, source_kind, "
                  "source_quote, stated_at, stated_by, stated_by_role, source_thread_id, source_turn_id) values "
                  "(%s, 'business', 'oven.supplier', 'Oven supplier', 'North', 3, 'chat', 'The oven supplier is North', now(), "
                  "%s, 'owner', %s, %s)", (ws, owner.user_id, cid, rid))
        fid, key = c.execute('select f.id::text, e.id::text from public.kalmex_stated_facts f join kalmex_private.action_events e '
                             'on e.fact_id = f.id where f.source_turn_id = %s', (rid,)).fetchone()
        shared = lambda on: c.execute('update public.kalmex_chat_directory set shared_at = %s where id = %s',  # noqa: E731
                                      ('now' if on else None, cid))
        role = lambda r: c.execute('update public.workspace_members set role = %s where workspace_id = %s and user_id = %s',  # noqa: E731
                                   (r, ws, member.user_id))

        def can(who):
            rows = window(s, who, ws, rows=key)['rows']
            return rows and (rows[0].get('can') if rows[0]['readable'] else 'blind')
        assert can(owner) == ['undo', 'change'] and can(t['admin']) == 'blind' and can(member) == []
        shared(True)
        assert can(t['admin']) == ['change', 'forget'], 'Undo belongs to the chat of the person who said it'
        assert can(member) == [], 'read, nothing to press'
        assert window(s, member, ws, rows=key)['rows'][0]['title'] == 'Oven supplier: North'
        role('admin')
        assert can(member) == ['change', 'forget']
        role('member')
        assert can(member) == []
        path = f'/brain/v2/chats/{cid}/requests/{rid}/facts/{fid}/undo'
        assert s.call('POST', path, member.token, ws).status_code == 403
        new = client_of(t, owner).rpc('kalmex_fact_correct', {'p_user': ws, 'p_fact': fid, 'p_value': 'South', 'p_valid_from': None,
                                                              'p_valid_until': None}).execute().data
        row = window(s, owner, ws, rows=key)['rows'][0]
        assert (row['can'], row['fact']['state'], row['fact']['now']) == ([], 'changed', 'South')
        assert s.call('POST', path, owner.token, ws).json() == {'state': 'changed', 'undone': False, 'reason': 'changed'}
        c.execute('delete from public.kalmex_stated_facts where id = any(%s::uuid[])', ([fid, new],))
        row = window(s, owner, ws, rows=key)['rows'][0]
        assert row['can'] == [] and row['fact']['state'] == 'gone' and 'North' not in str(row)
        shared(False)
