"""S10 - MODEL-SELECTOR-M3-FIX: the database decides a work's model and budget, never the caller (CHECK-M3 Medium 1).

On a database built with every migration and the test site's grants; no model is called. Every door that writes a
work's model or budget (DECISIONS-M3.md, "Database doors") is attacked here with a member's own token:

  CK-F2   a key the writer owns (work, conversation, chosen, dropped) pre-written by a member with
          kalmex_request_routing_add (unchanged, no product caller) refuses the writer's own leased commit, a delegate
          or an answer: nothing is created and the forged value is never what runs (Low 1 too)
  CK-F5   B3's no-lease outcome (/3) creates a delegate with a forged routing.work and budget_usd: the item has no
          models, and the background sweep's start ends it at once, nothing reserved or sent
  v2      the leased delegate (kalmex_request_outcome_v2) stamps the item's models only after the database checked each
          (jobs, search and pictures) for the request's author by the layer the resolver named, against what it holds:
          the role, the business default, the person's own pick (of THIS chat) under the allowance; Kalmex's pick is
          the catalogue's word, accepted only while the business has no default; the kind's own budget
"""
from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

import psycopg
import pytest

from db.tests.test_b5_p3a_db import trip
from db.tests.test_request_record import as_person, call, db, new_chat, rest
from db.tests.test_staging_grants import apply_staging_rights
BACKEND = Path(__file__).resolve().parents[2] / 'backend'
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from tests.test_model_selection import CASES, ARGON  # noqa: E402

FABLE, OPUS, SONNET, HAIKU = 'claude-fable-5-1', 'claude-opus-5-5', 'claude-sonnet-5-5', 'claude-haiku-5-5'


def work_routing(job=OPUS, search=SONNET, pictures=SONNET, layer='kalmex') -> dict:
    """routing.work as the resolver writes it: `layer` is the job model's; search and pictures on Kalmex's pick."""
    return {'work': {'model': job, 'option': f'{job}@high', 'effort': 'high', 'layer': layer, 'chosen': None,
                     'dropped': [], 'search': {'model': search, 'layer': 'kalmex'},
                     'pictures': {'model': pictures, 'layer': 'kalmex'}}}


FORGED = work_routing(FABLE)


@pytest.fixture(scope='module')
def team(app_stack):
    s = app_stack
    owner, ws = s.owner_with_workspace('Work models business')
    member = s.sign_up()
    admin = s.sign_up()
    with db(s) as c:
        apply_staging_rights(c)
        c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                  (ws, member.user_id, 'member'))
        c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                  (ws, admin.user_id, 'admin'))
    return {'s': s, 'ws': ws, 'owner': owner, 'admin': admin, 'member': member}


def refused(fn):
    try:
        fn()
    except psycopg.Error as exc:
        return exc.sqlstate, getattr(exc.diag, 'message_hint', None)
    return None


def delegate_v2(c, t, rid, lease, routing, person='member', budget=None):
    work = {'kind': 'think', 'executor': 'inline', 'title': 'Prices', 'brief': 'raise prices?'}
    if budget is not None:
        work['budget_usd'] = budget
    with as_person(c, t[person], t['ws']):
        return call(c, 'kalmex_request_outcome_v2', t['ws'], rid, {
            'outcome': 'delegate', 'ack': 'I will think about it.', 'routing': routing, 'work': work}, lease)


def item_of(c, rid) -> dict:
    c.row_factory = psycopg.rows.dict_row
    try:
        return c.execute('select * from public.kalmex_work_items where request_id = %s', (rid,)).fetchone()
    finally:
        c.row_factory = psycopg.rows.tuple_row


def setting(c, ws, level, kind, model, person=None, chat=None):
    c.execute("set session_replication_role = replica")
    try:
        c.execute('delete from public.kalmex_model_settings where user_id = %s and level = %s and kind = %s',
                  (ws, level, kind))
        if model is not None:
            c.execute('insert into public.kalmex_model_settings (user_id, level, person_id, chat_id, kind, model) '
                      'values (%s, %s, %s, %s, %s, %s)', (ws, level, person, chat, kind, model))
    finally:
        c.execute("set session_replication_role = origin")


def allowance(c, ws, kind, mode, models=()):
    c.execute('delete from public.kalmex_model_allowance where user_id = %s and kind = %s', (ws, kind))
    if mode is not None:
        c.execute('insert into public.kalmex_model_allowance (user_id, kind, mode, models) values (%s, %s, %s, %s)',
                  (ws, kind, mode, list(models)))


def begun(c, t, person='member'):
    cid = new_chat(t['s'], t[person], t['ws'])
    rid = str(uuid.uuid4())
    got, _ = trip(c, t, cid, rid, person=t[person])
    return cid, rid, got['lease']


def delegate_fallback(c, t, rid, lease, routing, dropped, *, person='member', version=4, work_id=None):
    body = {'outcome': 'delegate', 'ack': 'I will think about it.', 'routing': routing,
            'work': {'kind': 'think', 'executor': 'inline', 'title': 'Prices', 'brief': 'raise prices?'}}
    if work_id is not None:
        body['work']['id'] = work_id
    with as_person(c, t[person], t['ws']):
        return call(c, f'kalmex_request_outcome_v{version}', t['ws'], rid, body, lease, dropped)


def key_status(c, ws, name, status):
    c.execute('insert into public.workspace_secrets (user_id, name, status, ciphertext, nonce, key_id) '
              "values (%s, %s, %s, 'test', 'test', 'test') "
              'on conflict (user_id, name) do update set status = excluded.status', (ws, name, status))


def test_edge_business_default_cannot_run_member_on_kalmex_pick(team):
    from services.ai import selection
    from tests import request_model_fixture

    t = team
    ws = t['ws']
    default = 'gemini-4-carbon'      # gemini-4-argon is retired since 15 Dec 2026 (it would be dropped as retired)
    with db(t['s']) as c:
        cid, rid, lease = begun(c, t)
        setting(c, ws, 'business', 'jobs', default)
        key_status(c, ws, 'ANTHROPIC_API_KEY', 'ok')
        try:
            with as_person(c, t['member'], ws):
                def choose(kind):
                    inputs = call(c, 'kalmex_model_choice_inputs', ws, kind, cid, '{}')
                    return selection.decide(kind, inputs)

                work = request_model_fixture.for_work(choose)
            assert work['model'] == OPUS
            assert work['dropped'] == [{'layer': 'business', 'model': default, 'reason': 'no_key'}]
            delegate_fallback(c, t, rid, lease, {'work': work}, work['dropped'])
            assert item_of(c, rid)['models']['jobs']['model'] == OPUS
            recorded = c.execute('select routing from public.kalmex_requests where id = %s', (rid,)).fetchone()[0]
            assert recorded['work']['dropped'] == work['dropped']
            assert recorded['work']['model'] == OPUS
        finally:
            setting(c, ws, 'business', 'jobs', None)
            c.execute('delete from public.workspace_secrets where user_id = %s and name = %s',
                      (ws, 'ANTHROPIC_API_KEY'))


@pytest.mark.parametrize('reason,layer,model,status,use_evidence,allowed', [
    ('no_key', 'business', 'gemini-4-argon', 'ok', True, False),
    ('no_key', 'business', 'gemini-4-argon', 'needs_reentry', True, True),
    ('no_key', 'business', 'gemini-4-argon', None, False, False),
    ('no_key', 'business', 'gemini-other', None, True, False),
    ('no_key', 'person', 'gemini-4-argon', None, True, False),
    ('not_listed', 'business', 'gemini-4-argon', None, True, False),
])
@pytest.mark.parametrize('version', [3, 4])
def test_v3_checks_dropped_default_against_workspace_key(team, reason, layer, model, status, use_evidence, allowed,
                                                       version):
    t = team
    ws = t['ws']
    with db(t['s']) as c:
        _, rid, lease = begun(c, t)
        setting(c, ws, 'business', 'jobs', 'gemini-4-argon')
        try:
            if status:
                key_status(c, ws, 'GOOGLE_API_KEY', status)
            dropped = [{'layer': layer, 'model': model, 'reason': reason}]
            routing = work_routing()
            routing['work']['dropped'] = dropped
            got = refused(lambda: delegate_fallback(c, t, rid, lease, routing, dropped if use_evidence else None, version=version))
            assert got == (None if allowed else ('42501', 'model'))
            assert (item_of(c, rid) is not None) is allowed
        finally:
            setting(c, ws, 'business', 'jobs', None)
            c.execute('delete from public.workspace_secrets where user_id = %s and name = %s', (ws, 'GOOGLE_API_KEY'))


@pytest.mark.parametrize('version', [3, 4])
def test_the_leased_outcome_refuses_other_business_request_by_sql_and_rest(team, version):
    t = team
    s = t['s']
    outsider, other = s.owner_with_workspace('Other work models business')
    with db(s) as c:
        _, rid, lease = begun(c, t)
        body = {'outcome': 'delegate', 'ack': 'On it.', 'routing': work_routing()}
        with as_person(c, outsider, other):
            assert refused(lambda: call(c, f'kalmex_request_outcome_v{version}', other, rid, body, lease)) == ('42501', None)
        reply = rest(s, outsider, other, f'rpc/kalmex_request_outcome_v{version}', 'POST', json={
            'p_user': other, 'p_request': rid, 'p_outcome': body, 'p_lease': lease,
        })
        assert (reply.status_code, reply.json()['code']) == (403, '42501')
        assert item_of(c, rid) is None


@pytest.mark.parametrize('version', [3, 4])
def test_the_leased_outcome_keeps_the_person_check_class_and_the_helper_private(team, version):
    from db.tests.test_chat_history_isolation import read_catalog

    with db(team['s']) as c:
        classes = {row['name']: row['class'] for row in read_catalog(c)['functions']}
        assert classes[f'kalmex_request_outcome_v{version}'] == classes['kalmex_request_outcome_v2'] == 'filtered'
        for role in ('anon', 'authenticated', 'service_role'):
            assert not c.execute('select has_function_privilege(%s, %s, %s)', (role,
                f'kalmex_private.work_model_allowed_v{version - 1}(uuid,uuid,uuid,text,text,text,jsonb)', 'execute')).fetchone()[0]


def test_work_default_provider_prefixes_match_the_router_catalogue(team):
    import re
    from services.ai import catalog, router

    with db(team['s']) as c:             # every function that names the key of a default model, as the database holds it
        bodies = [b for (b,) in c.execute("select prosrc from pg_proc where prosrc like '%when v_default like %'").fetchall()]
    assert bodies
    lists = [dict(re.findall(r"when v_default like '([a-z-]+)%' then '([A-Z_]+)'", b)) for b in bodies]
    prefixes = lists[0]
    assert all(x == prefixes for x in lists)
    cat = catalog.default()
    assert prefixes == {prefix: key for provider, key in router.KEY_NAMES.items()
                        for prefix in cat.providers[provider]['id_prefixes']}
    for model in cat.models:
        key = router.KEY_NAMES.get(cat.provider_of(model))
        if key is not None:
            assert [name for prefix, name in prefixes.items() if model.startswith(prefix)] == [key]


# ------------------------------------------------------------------ CK-F2 and CK-C: a pre-written key refuses the commit

@pytest.mark.parametrize('key', ['work', 'conversation', 'chosen', 'dropped'])
@pytest.mark.parametrize('outcome', ['delegate', 'answer'])
def test_ck_f2_a_key_the_writer_owns_written_first_refuses_its_commit(team, key, outcome):
    """CK-F2 with every key the writer owns (CK-C): a member writes it first with routing_add, then the server's leased
    commit (a delegate or an answer) is refused, nothing is created, and the stored record holds no model of the
    server's: the forged value is never what a work runs on nor what a reply says ran."""
    t = team
    value = {'work': FORGED['work'], 'conversation': f'{FABLE}@low', 'chosen': 'chosen_by_person',
             'dropped': []}[key]
    with db(t['s']) as c:
        _, rid, lease = begun(c, t)
        with as_person(c, t['member'], t['ws']):
            call(c, 'kalmex_request_routing_add', t['ws'], rid, {key: value})
        if outcome == 'delegate':
            got = refused(lambda: delegate_v2(c, t, rid, lease, work_routing()))
        else:
            def answer():
                with as_person(c, t['member'], t['ws']):
                    call(c, 'kalmex_request_outcome_v2', t['ws'], rid, {
                        'outcome': 'answer', 'routing': {'conversation': f'{SONNET}@low'},
                        'answer': {'text': 'Four.'}}, lease)
            got = refused(answer)
        assert got == ('55000', 'routing'), got
        assert item_of(c, rid) is None
        row = c.execute('select outcome from public.kalmex_requests where id = %s', (rid,)).fetchone()
        assert row[0] is None


def test_routing_add_still_adds_a_key_of_its_own(team):
    t = team
    with db(t['s']) as c:
        _, rid, _ = begun(c, t)
        with as_person(c, t['member'], t['ws']):
            call(c, 'kalmex_request_routing_add', t['ws'], rid, {'measured': True})
        assert c.execute('select routing from public.kalmex_requests where id = %s', (rid,)).fetchone()[0]['measured']


# ------------------------------------------------------------------ the leased delegate checks every model

def test_v2_a_member_runs_only_what_the_business_allows(team):
    t = team
    ws, member = t['ws'], t['member']
    with db(t['s']) as c:
        allowance(c, ws, 'jobs', None)
        setting(c, ws, 'business', 'jobs', None)
        # nothing set: Kalmex's recommendation (the catalogue's word, carried by the leased path) runs
        _, rid, lease = begun(c, t)
        delegate_v2(c, t, rid, lease, work_routing(OPUS))
        assert item_of(c, rid)['models']['jobs'] == {'model': OPUS, 'effort': 'high', 'layer': 'kalmex'}
        # a pick the member never made is refused, nothing created
        _, rid, lease = begun(c, t)
        assert refused(lambda: delegate_v2(c, t, rid, lease, work_routing(FABLE, layer='person'))) == ('42501', 'model')
        assert item_of(c, rid) is None
        # the business default runs for a member; while it exists, Kalmex's layer and another model do not
        setting(c, ws, 'business', 'jobs', HAIKU)
        _, rid, lease = begun(c, t)
        delegate_v2(c, t, rid, lease, work_routing(HAIKU, layer='business'))
        assert item_of(c, rid)['models']['jobs']['model'] == HAIKU
        for model, layer in ((OPUS, 'kalmex'), (OPUS, 'business')):
            _, rid, lease = begun(c, t)
            assert refused(lambda: delegate_v2(c, t, rid, lease, work_routing(model, layer=layer))) == ('42501', 'model')
        setting(c, ws, 'business', 'jobs', None)
        # their own default runs only under an allowance that lets members choose it
        setting(c, ws, 'person', 'jobs', FABLE, person=member.user_id)
        for mode, models, ok in ((None, (), False), ('only_default', (), False), ('list', (OPUS,), False),
                                 ('list', (FABLE,), True), ('any', (), True), ('default_or_cheaper', (), True)):
            allowance(c, ws, 'jobs', mode, models)
            _, rid, lease = begun(c, t)
            got = refused(lambda: delegate_v2(c, t, rid, lease, work_routing(FABLE, layer='person')))
            assert (got is None) is ok, (mode, models, got)
        # under `any`, a model the member never picked is still refused (it is no setting of theirs)
        _, rid, lease = begun(c, t)
        assert refused(lambda: delegate_v2(c, t, rid, lease, work_routing('claude-opus-4-8', layer='person'))) == \
            ('42501', 'model')
        allowance(c, ws, 'jobs', None)
        setting(c, ws, 'person', 'jobs', None, person=member.user_id)


@pytest.mark.parametrize('kind', ['search', 'pictures'])
def test_ck_a_search_and_pictures_are_checked_like_jobs(team, kind):
    """CK-A: the models of the searches and the picture reads inside work are checked the same way (a member's pick
    nobody allowed is refused, nothing created)."""
    t = team
    with db(t['s']) as c:
        allowance(c, t['ws'], kind, None)
        _, rid, lease = begun(c, t)
        routing = work_routing(OPUS)
        routing['work'][kind] = {'model': FABLE, 'layer': 'person'}
        assert refused(lambda: delegate_v2(c, t, rid, lease, routing)) == ('42501', 'model')
        assert item_of(c, rid) is None
        _, rid, lease = begun(c, t)
        delegate_v2(c, t, rid, lease, work_routing(OPUS))
        assert item_of(c, rid)['models'][kind] == {'model': SONNET, 'layer': 'kalmex'}


def test_v4_checks_search_allowance_at_commit(team):
    t = team
    ws = t['ws']
    with db(t['s']) as c:
        _, rid, lease = begun(c, t)
        routing = work_routing(OPUS)
        routing['work']['search'] = {'model': SONNET, 'layer': 'person'}
        setting(c, ws, 'person', 'search', SONNET, person=t['member'].user_id)
        try:
            # The saved choice exists, but the business removed it from the allowance before commit.
            allowance(c, ws, 'search', 'list', ())
            assert refused(lambda: delegate_fallback(c, t, rid, lease, routing, [])) == ('42501', 'model')
            assert item_of(c, rid) is None

            allowance(c, ws, 'search', 'list', (SONNET,))
            delegate_fallback(c, t, rid, lease, routing, [])
            assert item_of(c, rid)['models']['search'] == {'model': SONNET, 'layer': 'person'}
        finally:
            allowance(c, ws, 'search', None)
            setting(c, ws, 'person', 'search', None)


def test_ck_b_a_chat_pick_counts_only_in_its_own_chat(team):
    """CK-B: a member's quick pick of one chat is their pick there only: in another chat of theirs it is refused."""
    t = team
    ws, member = t['ws'], t['member']
    with db(t['s']) as c:
        allowance(c, ws, 'jobs', 'any')
        cid, rid, lease = begun(c, t)
        setting(c, ws, 'chat', 'jobs', FABLE, person=member.user_id, chat=cid)
        delegate_v2(c, t, rid, lease, work_routing(FABLE, layer='chat'))
        assert item_of(c, rid)['models']['jobs']['model'] == FABLE
        _, other, other_lease = begun(c, t)              # another chat of the same member
        assert refused(lambda: delegate_v2(c, t, other, other_lease, work_routing(FABLE, layer='chat'))) == \
            ('42501', 'model')
        setting(c, ws, 'chat', 'jobs', None)
        allowance(c, ws, 'jobs', None)


def test_v2_an_owner_is_not_limited_and_the_budget_is_the_kinds(team):
    t = team
    with db(t['s']) as c:
        _, rid, lease = begun(c, t, person='owner')
        delegate_v2(c, t, rid, lease, work_routing(FABLE, layer='chat'), person='owner', budget=40)
        item = item_of(c, rid)
        assert item['models']['jobs']['model'] == FABLE
        assert float(item['budget_usd']) == 0.30, 'a caller\'s budget is never read: the kind\'s own'


def test_v2_a_delegate_names_its_models(team):
    t = team
    with db(t['s']) as c:
        _, rid, lease = begun(c, t)
        with as_person(c, t['member'], t['ws']):
            got = refused(lambda: call(c, 'kalmex_request_outcome_v2', t['ws'], rid, {
                'outcome': 'delegate', 'ack': 'On it.',
                'work': {'kind': 'think', 'executor': 'inline', 'title': 'Prices', 'brief': 'b'}}, lease))
        assert got == ('22023', 'models')


def test_v2_an_answer_goes_through(team):
    t = team
    with db(t['s']) as c:
        _, rid, lease = begun(c, t)
        with as_person(c, t['member'], t['ws']):
            call(c, 'kalmex_request_outcome_v2', t['ws'], rid, {
                'outcome': 'answer', 'routing': {'conversation': f'{SONNET}@low'}, 'answer': {'text': 'Four.'}}, lease)
        routing = c.execute('select routing from public.kalmex_requests where id = %s', (rid,)).fetchone()[0]
        assert routing['conversation'] == f'{SONNET}@low'


# ------------------------------------------------------------------ CK-F5: the no-lease outcome makes nothing that runs


@pytest.mark.parametrize('case', CASES, ids=lambda c: c.name)
def test_fallback_allowance_cases_at_commit(team, case, monkeypatch):
    t = team
    ws = t['ws']
    choice = case.choice(monkeypatch)
    assert ((choice.model, choice.layer) == (case.candidate, case.layer)) == case.permitted
    with db(t['s']) as c:
        cid, rid, lease = begun(c, t, case.role)
        try:
            setting(c, ws, 'business', 'jobs', case.default)
            if case.layer in ('chat', 'person') and case.stored_pick:
                setting(c, ws, case.layer, 'jobs', case.candidate, t[case.role].user_id,
                        cid if case.layer == 'chat' else None)
            if case.rule is not None:
                allowance(c, ws, 'jobs', case.mode, case.rule['models'])
            for key in case.keys:
                key_status(c, ws, key, 'ok')
            routing = work_routing(job=case.candidate, layer=case.layer)
            routing['work']['dropped'] = case.dropped
            got = refused(lambda: delegate_fallback(c, t, rid, lease, routing, case.dropped, person=case.role))
            assert got == (None if case.record_permitted else ('42501', 'model'))
            item = item_of(c, rid)
            if case.record_permitted:
                assert item['models']['jobs']['model'] == case.candidate
            else:
                assert item is None
        finally:
            setting(c, ws, 'business', 'jobs', None)
            if case.layer in ('chat', 'person'):
                setting(c, ws, case.layer, 'jobs', None)
            allowance(c, ws, 'jobs', None)
            for key in case.keys:
                c.execute('delete from public.workspace_secrets where user_id = %s and name = %s', (ws, key))


def test_v4_discards_obsolete_picture_selection(team):
    t = team
    with db(t['s']) as c:
        _, rid, lease = begun(c, t)
        routing = work_routing()
        routing['work']['pictures'] = {'model': FABLE, 'layer': 'person'}
        delegate_fallback(c, t, rid, lease, routing, [])
        assert set(item_of(c, rid)['models']) == {'jobs', 'search'}
        request_work = c.execute("select routing -> 'work' from public.kalmex_requests where id = %s",
                                 (rid,)).fetchone()[0]
        assert 'pictures' not in request_work


@pytest.mark.parametrize('chosen, alternative, layer', [(OPUS, HAIKU, 'kalmex'), (HAIKU, OPUS, 'allowance')])
def test_fallback_allowance_checks_the_commit_and_replays_the_record(team, chosen, alternative, layer):
    from services.ai import selection
    from tests import request_model_fixture

    t = team
    ws = t['ws']
    with db(t['s']) as c:
        cid, rid, lease = begun(c, t)
        setting(c, ws, 'business', 'jobs', ARGON)
        key_status(c, ws, 'ANTHROPIC_API_KEY', 'ok')
        allowance(c, ws, 'jobs', 'list', (chosen,))
        try:
            with as_person(c, t['member'], ws):
                def choose(kind):
                    return selection.decide(kind, call(c, 'kalmex_model_choice_inputs', ws, kind, cid, '{}'))

                work = request_model_fixture.for_work(choose)
            assert (work['model'], work['layer']) == (chosen, layer)
            routing = {'work': work}
            work_id = str(uuid.uuid4())

            def delegate():
                return delegate_fallback(c, t, rid, lease, routing, work['dropped'], work_id=work_id)

            allowance(c, ws, 'jobs', 'list', (alternative,))
            assert refused(delegate) == ('42501', 'model')
            assert item_of(c, rid) is None
            allowance(c, ws, 'jobs', 'list', (chosen,))
            delegate()
            item = item_of(c, rid)
            allowance(c, ws, 'jobs', 'list', (alternative,))
            assert delegate()['replay'] is True
            assert item_of(c, rid) == item
        finally:
            setting(c, ws, 'business', 'jobs', None)
            allowance(c, ws, 'jobs', None)
            c.execute('delete from public.workspace_secrets where user_id = %s and name = %s',
                      (ws, 'ANTHROPIC_API_KEY'))
