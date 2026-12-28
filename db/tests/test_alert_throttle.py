"""Remark 98, on the real database: the sign-in alert throttle function and the removed-mail context function.

  kalmex_alert_throttle_take   true (and marks now) when the mark was never taken or was taken over 24 hours ago, else false;
                               the worker's alone: a person who could take a mark could silence the alert about themselves
  kalmex_notice_context        the signed-in person's role and the business owner's name; refused to anon"""
import hashlib
import uuid

import httpx
import psycopg
import pytest


HTTP = httpx.Client(timeout=30)


def mark(text):
    return hashlib.sha256(text.encode()).hexdigest()


def take(s, who_id, m):
    r = HTTP.post(f'{s.stack.url}/rest/v1/rpc/kalmex_alert_throttle_take', json={'p_person': who_id, 'p_mark': m},
                  headers={'apikey': s.stack.service_key, 'Authorization': f'Bearer {s.stack.service_key}'})
    assert r.status_code == 200, r.text
    return r.json()


def test_a_mark_is_free_once_per_24_hours(app_stack):
    s = app_stack
    owner, _ = s.owner_with_workspace('Throttle')
    m = mark('burst-' + uuid.uuid4().hex)
    assert take(s, owner.user_id, m) is True
    assert take(s, owner.user_id, m) is False and take(s, owner.user_id, m) is False
    assert take(s, owner.user_id, mark('another-network-' + uuid.uuid4().hex)) is True      # a different mark is free
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("update kalmex_private.account_alert_marks set last_alert = now() - interval '25 hours' where person_id = %s and mark = %s",
                  (owner.user_id, m))
    assert take(s, owner.user_id, m) is True and take(s, owner.user_id, m) is False


def test_the_job_names_the_account_it_works_for(app_stack):
    s = app_stack
    owner, _ = s.owner_with_workspace('Throttle job')
    m = mark('job-' + uuid.uuid4().hex)
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:       # the service role's way in: its claims name the role
        c.execute("select set_config('request.jwt.claims', '{\"role\":\"service_role\"}', false)")
        first = c.execute('select public.kalmex_alert_throttle_take(%s::uuid, %s)', (owner.user_id, m)).fetchone()[0]
        second = c.execute('select public.kalmex_alert_throttle_take(%s::uuid, %s)', (owner.user_id, m)).fetchone()[0]
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute('select public.kalmex_alert_throttle_take(null, %s)', (m,))
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            c.execute('select public.kalmex_alert_throttle_take(%s::uuid, %s)', (owner.user_id, 'not-a-hash'))
    assert (first, second) == (True, False)


def test_anon_cannot_call_either_function(app_stack):
    s = app_stack
    owner, ws = s.owner_with_workspace('Throttle anon')
    for name, body in (('kalmex_alert_throttle_take', {'p_person': owner.user_id, 'p_mark': mark('x')}),
                       ('kalmex_notice_context', {'p_workspace': ws})):
        r = HTTP.post(f'{s.stack.url}/rest/v1/rpc/{name}', json=body, headers={'apikey': s.stack.anon_key})
        assert r.status_code in (401, 403), (name, r.status_code, r.text)


def test_the_marks_table_is_closed_to_the_signed_in_role(app_stack):
    s = app_stack
    owner, _ = s.owner_with_workspace('Throttle table')
    r = HTTP.get(f'{s.stack.url}/rest/v1/account_alert_marks?select=*', headers={
        'apikey': s.stack.anon_key, 'Authorization': f'Bearer {owner.token}', 'Accept-Profile': 'kalmex_private'})
    assert r.status_code >= 400


def test_the_notice_context_names_the_role_and_the_owner(app_stack):
    s = app_stack
    owner, ws = s.owner_with_workspace('Context')
    r = s.rpc('kalmex_notice_context', owner, ws, p_workspace=ws)
    assert r.status_code == 200 and r.json()['role'] == 'owner' and r.json()['owner_name'], r.text
    other = s.sign_up()
    stranger = s.rpc('kalmex_notice_context', other, None, p_workspace=ws)
    assert stranger.status_code == 403 and 'workspace access denied' in stranger.text, stranger.text     # not a member: refused
    alone = s.rpc('kalmex_notice_context', other, None)
    assert alone.status_code == 200 and alone.json() == {}, alone.text                 # no business named, none of their own


def test_a_signed_in_person_cannot_take_a_mark_not_even_their_own(app_stack):
    s = app_stack
    owner, _ = s.owner_with_workspace('Throttle own mark')
    m = mark('suppress-' + uuid.uuid4().hex)
    r = s.rpc('kalmex_alert_throttle_take', owner, p_person=owner.user_id, p_mark=m)
    assert r.status_code in (401, 403), r.text
    assert take(s, owner.user_id, m) is True          # the mark is still free for the worker
