"""S26 acceptance on the real API, migrations and PostgREST, with no provider calls."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier
import json
from pathlib import Path

import psycopg
import pytest
from db.migrate import with_review
from db.tests import deck_helpers as h
from db.tests.test_function_row_ids import rpc

ROOT = Path(__file__).resolve().parents[2]
@pytest.fixture
def deck(app_stack):
    if h.needs_home_review():
        pytest.skip("deck home migration awaits review")
    s = app_stack
    a, wa = s.owner_with_workspace('Deck acceptance')
    r = s.call('POST', '/decks/main', a.token, wa)
    assert r.status_code == 200, r.text
    return s,a,wa,r.json()


def write(d, operation, **kw):
    s,a,wa,row=d
    return s.call('POST',f"/decks/{row['id']}/changes",a.token,wa,
                  json={'expected_revision':row['revision'],'operation':operation,**kw})


def test_twenty_edits_twenty_undos_and_restore(deck):
    s,a,wa,row=deck
    r=write(deck,'save',layout=h.layout());assert r.status_code==200,r.text
    start=r.json();row=start;versions=[]
    for i in range(20):
        doc=deepcopy(row['layout']);doc['widgets'][i]['tone']='gold'
        r=write((s,a,wa,row),'save',layout=doc);assert r.status_code==200,r.text
        row=r.json();versions.append(row)
    for _ in range(20):
        r=write((s,a,wa,row),'undo');assert r.status_code==200,r.text;row=r.json()
    assert row['layout']==start['layout'] and row['revision']==42
    history=s.call('GET',f"/decks/{row['id']}/versions",a.token,wa).json()
    assert len(history['versions'])==23
    target=versions[7]
    r=write((s,a,wa,row),'restore',version=target['head']);assert r.status_code==200,r.text
    assert r.json()['layout']==target['layout'] and r.json()['head']==43
    h.evidence('versions.json',{'edits':20,'undos':20,'equals_start':True,'restore_equal':True,'versions':23})


def test_thirty_broken_decks_and_direct_rpc(deck):
    s,a,wa,row=deck;results=[]
    for name,doc in h.broken():
        r=write(deck,'save',layout=doc)
        assert r.status_code in (413,422),(name,r.status_code,r.text[:150])
        assert r.json()['code'] in ('request_invalid', 'deck_limit')
        direct=rpc(s,'kalmex_deck_change',dict(p_user=wa,p_deck=row['id'],p_expected=row['revision'],
                   p_operation='save',p_layout=doc),token=a.token,workspace=wa)
        assert direct.status_code==422,(name,direct.text[:150])
        assert s.call('POST', '/decks/main',a.token,wa).json()==row
        results.append({'case':name,'api':r.status_code,'database':direct.status_code,'unchanged':True,'reason':r.json()['detail']})
    h.evidence('broken-input.json',{'rejected':len(results),'cases':results})


def test_stale_writes_and_undo_never_reuse_revision(deck):
    first=write(deck,'save',layout=h.layout(1));assert first.status_code==200,first.text
    stale=write(deck,'save',layout=h.layout(2));assert stale.status_code==409
    s,a,wa,row=deck;current=first.json()
    undo=write((s,a,wa,current),'undo');assert undo.status_code==200
    again=write(deck,'save',layout=h.layout(3));assert again.status_code==409
    assert s.call('POST', '/decks/main',a.token,wa).json()['layout']==row['layout']
    h.evidence('conflicts.json',{'stale_save':409,'stale_after_undo':409,'silent_overwrites':0})


def test_history_is_bounded_and_retained_versions_remain_usable(deck):
    s,a,wa,row=deck
    for i in range(140):
        doc=h.layout(1);doc['widgets'][0]['tone']='gold' if i%2 else 'default'
        r=write((s,a,wa,row),'save',layout=doc);assert r.status_code==200,r.text
        row=r.json()
    reopened=s.call('POST','/decks/main',a.token,wa)
    assert reopened.status_code==200 and reopened.json()==row
    history=[]
    for offset in (0,50,100):
        history += s.call('GET',f"/decks/{row['id']}/versions?offset={offset}",a.token,wa).json()['versions']
    assert len(history)==100 and history[-1]['number']==42
    for _ in range(99):
        assert row['can_undo']
        r=write((s,a,wa,row),'undo');assert r.status_code==200,r.text;row=r.json()
    assert row['head']==42 and row['can_undo'] is False
    r=write((s,a,wa,row),'restore',version=0)
    assert r.status_code==404
    r=write((s,a,wa,row),'save',layout=h.layout(2));assert r.status_code==200
    row=r.json()
    r=write((s,a,wa,row),'undo');assert r.status_code==200 and r.json()['head']==42
    import psycopg
    with psycopg.connect(s.stack.dsn()) as c:
        assert c.execute('select count(*) from kalmex_deck_versions where deck_id=%s',(row['id'],)).fetchone()[0]==100
        assert c.execute('select count(*) from kalmex_deck_versions v where deck_id=%s and parent is not null '
                         'and not exists(select 1 from kalmex_deck_versions p where p.deck_id=v.deck_id and p.number=v.parent)',
                         (row['id'],)).fetchone()[0]==0
    h.evidence('retention.json',{'saves':142,'max_versions':100,'undos':99,'dangling_parents':0,'pruned_restore':404})


@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
def test_saved_deck_guard_generation(new_db):
    from db import migrate
    from db.tools import function_guards
    _, dsn = new_db
    part = next(p for p in function_guards.PARTS if p.out.name.startswith('20261028002700'))
    migrate.apply_release(dsn, shim=True, until=part.until, log=lambda *_: None)
    assert function_guards.build(dsn, part) == part.out.read_text(encoding='utf-8')


@pytest.mark.parametrize('kind,minimum', [('number',1),('chart',2),('list',2),('table',2),('action',1)])
def test_kind_height_limits_in_api_and_direct_rpc(deck, kind, minimum):
    s,a,wa,row=deck
    doc=h.layout(1)
    doc['widgets'][0].update(kind=kind, metric='sample.'+kind, h=minimum-1)
    assert write(deck,'save',layout=doc).status_code==422
    direct=rpc(s,'kalmex_deck_change',dict(p_user=wa,p_deck=row['id'],p_expected=row['revision'],
               p_operation='save',p_layout=doc),token=a.token,workspace=wa)
    assert direct.status_code==422
    doc['widgets'][0]['h']=minimum
    assert write(deck,'save',layout=doc).status_code==200


@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
def test_later_guard_parts_keep_their_numbers(new_db):
    """S14 round 6: a migration never changes, so the deck part stays part 8 and S10b's part 9; S14's chat approvals
    part (between them in time) is part 10, and its file is what the generator writes."""
    from db import migrate
    from db.tools import function_guards
    _, dsn = new_db
    numbers = {p.out.name[:14]: p.number for p in function_guards.PARTS}
    assert (numbers['20261028002700'], numbers['20261029120100'], numbers['20261027100100']) == (8, 9, 10)
    part = function_guards.part_numbered(10)
    migrate.apply_release(dsn, shim=True, until=part.until, log=lambda *_: None)
    assert function_guards.build(dsn, part) == part.out.read_text(encoding='utf-8')


@pytest.mark.parametrize('operation', ['restore', 'undo'])
def test_restore_and_undo_refuse_versions_below_the_kind_height(deck, operation):
    """S26 fix 4: a version saved before the minimum heights (a one-row chart) never comes back through
    restore or undo, through the API or the direct database call; the deck stays as it was."""
    import psycopg
    s,a,wa,row=deck
    doc=h.layout(1);doc['widgets'][0].update(kind='chart',metric='sample.chart',h=2)
    old=write(deck,'save',layout=doc);assert old.status_code==200,old.text;old=old.json()
    doc['widgets'][0]['tone']='gold'
    cur=write((s,a,wa,old),'save',layout=doc);assert cur.status_code==200,cur.text;cur=cur.json()
    with psycopg.connect(s.stack.dsn()) as c:
        c.execute("update public.kalmex_deck_versions set layout=jsonb_set(layout,'{widgets,0,h}','1') "
                  "where deck_id=%s and number=%s",(row['id'],old['head']))
    kw={'version':old['head']} if operation=='restore' else {}
    r=write((s,a,wa,cur),operation,**kw)
    # the route refuses it first, with the size table's own code (HOME-SCREEN M3); the database holds its own rule below
    assert r.status_code==422 and r.json()['code']=='deck_version_size',r.text
    args=dict(p_user=wa,p_deck=row['id'],p_expected=cur['revision'],p_operation=operation)
    if operation=='restore': args['p_version']=old['head']
    direct=rpc(s,'kalmex_deck_change',args,token=a.token,workspace=wa)
    expected = 'deck_version_size'
    assert direct.status_code == 422 and direct.json()['message'] == expected, direct.text
    assert s.call('POST', '/decks/main',a.token,wa).json()['layout']==cur['layout']


def test_start_layout_race_undo_restore_and_saved_empty(app_stack):
    if h.needs_home_review():
        pytest.skip("deck home migration awaits review")
    from services.metrics_catalog import catalog
    from services.saved_decks import start, validate

    layout = validate(start())
    assert {widget['metric'] for widget in layout['widgets']} <= {metric['id'] for metric in catalog()}
    s = app_stack
    with ThreadPoolExecutor(max_workers=2) as pool:
        for i in range(10):
            owner, workspace = s.owner_with_workspace(f'Starter deck {i}')
            ready = Barrier(2, timeout=10)

            def open_main():
                ready.wait()
                return s.call('POST', '/decks/main', owner.token, workspace)

            requests = [pool.submit(open_main) for _ in range(2)]
            a, b = [request.result() for request in requests]
            assert a.status_code == b.status_code == 200
            row = a.json()
            assert row == b.json()
            assert row['revision'] == row['head'] == 1 and row['layout'] == layout
            versions = s.call('GET', f"/decks/{row['id']}/versions", owner.token, workspace).json()
            assert [(v['number'], v['parent']) for v in versions['versions']] == [(1, 0), (0, None)]

    empty = {'schema': 1, 'widgets': []}
    undone = write((s, owner, workspace, row), 'undo').json()
    assert undone['head'] == 0 and undone['layout'] == empty
    restored = write((s, owner, workspace, undone), 'restore', version=1).json()
    assert restored['layout'] == layout
    saved = write((s, owner, workspace, restored), 'save', layout=empty).json()
    assert s.call('POST', '/decks/main', owner.token, workspace).json() == saved


def test_sizes_the_table_does_not_offer_are_refused_and_every_answer_carries_the_table(deck):
    """Fix round 2: a card size where the actions row cannot fit is refused by the route (the size picker never offers
    it), the narrowest offered size is saved, and every deck answer carries the one table the editor reads."""
    from services.saved_decks import KINDS, narrowest, sizes
    s,a,wa,row=deck
    assert row['sizes']==sizes()
    cases=[(kind,h,narrowest(kind,h)) for kind in KINDS for h in range(1,13) if (narrowest(kind,h) or 1)>1]
    assert cases, 'the table offers every width at every height: nothing to refuse'
    current=row
    for kind,h,least in cases[:6]:
        doc={'schema':1,'widgets':[dict(id='card',kind=kind,metric='jobs.waiting',x=0,y=0,w=least-1,h=h,tone='default')]}
        r=write((s,a,wa,current),'save',layout=doc)
        assert r.status_code==422 and r.json()['code']=='request_invalid',(kind,h,r.text[:200])
        doc['widgets'][0]['w']=least
        r=write((s,a,wa,current),'save',layout=doc);assert r.status_code==200,r.text
        current=r.json();assert current['sizes']==sizes() and current['layout']==doc
    assert s.call('POST', '/decks/main',a.token,wa).json()['sizes']==sizes()


def test_restore_and_undo_never_bring_back_a_version_the_table_refuses(deck):
    """HOME-SCREEN M3 on the real API and database: a version saved before the size table (written here as such a version
    was, straight through the database function, whose own rule holds only the least heights) never comes back by a
    restore or an undo: the route refuses it plainly (deck_version_size) and the deck stays as it was; a version the
    table offers is restored as before."""
    s,a,wa,row=deck
    fine = h.layout(1)
    fine['widgets'][0].update(w=4, h=1)
    saved = write(deck, 'save', layout=fine)
    assert saved.status_code == 200, saved.text
    old = saved.json()
    fine['widgets'][0]['tone'] = 'gold'
    r = write((s, a, wa, old), 'save', layout=fine)
    assert r.status_code == 200, r.text
    current = r.json()
    with psycopg.connect(s.stack.dsn()) as c:
        c.execute("update public.kalmex_deck_versions set layout=jsonb_set(layout,'{widgets,0,w}','2') "
                  "where deck_id=%s and user_id=%s and number=%s", (row['id'], wa, old['head']))
    for operation,extra in (('undo',{}),('restore',{'version':old['head']})):
        r=write((s,a,wa,current),operation,**extra)
        assert r.status_code==422 and r.json()['code']=='deck_version_size',(operation,r.text[:200])
        direct = change_rpc((s, a, wa, current), operation, p_version=extra.get('version'))
        assert (direct.status_code, direct.json()['message']) == (422, 'deck_version_size')
        assert s.call('POST', '/decks/main',a.token,wa).json()==current
    r=write((s,a,wa,current),'restore',version=row['head'])
    assert r.status_code==200 and r.json()['layout']==row['layout'],r.text[:200]


def change_rpc(deck, operation, **args):
    s, owner, workspace, row = deck
    return rpc(s, 'kalmex_deck_change', {
        'p_user': workspace, 'p_deck': row['id'], 'p_expected': row['revision'],
        'p_operation': operation, **args,
    }, token=owner.token, workspace=workspace)


def test_database_deck_size_table_matches_backend(app_stack):
    from services.saved_decks import narrowest

    sizes = json.loads((ROOT / 'backend/services/deck_sizes.json').read_text(encoding='utf-8'))['kinds']
    cases = json.loads((ROOT / 'backend/tests/fixtures/deck_size_cases.json').read_text(encoding='utf-8'))['cases']
    with psycopg.connect(app_stack.stack.dsn()) as c:
        assert c.execute('select kalmex_private.deck_size_table()').fetchone()[0] == sizes
        assert c.execute('''
            select kind, w, h, kalmex_private.deck_size_offered(kind, w, h)
            from unnest(%s::text[]) kind, generate_series(1, 12) w, generate_series(1, 12) h
            order by kind, w, h
        ''', (list(sizes),)).fetchall() == [
            (kind, w, h, least is not None and w >= least)
            for kind in sorted(sizes) for w in range(1, 13) for h in range(1, 13)
            for least in [narrowest(kind, h)]
        ]
        for kind, w, h, offered in cases:
            assert c.execute('select kalmex_private.deck_size_offered(%s,%s,%s)', (kind, w, h)).fetchone()[0] is offered
        for kind in ('unknown', None):
            assert c.execute('select kalmex_private.deck_size_offered(%s,12,12)', (kind,)).fetchone()[0] is False


def test_database_save_requires_offered_sizes(deck):
    from services.saved_decks import KINDS, narrowest

    s, owner, workspace, row = deck
    for kind in KINDS:
        for height in range(1, 13):
            least = narrowest(kind, height)
            for width in range(1, (least or 13)):
                layout = h.layout(1)
                layout['widgets'][0].update(kind=kind, metric='sample.' + kind, w=width, h=height)
                d = (s, owner, workspace, row)
                r = change_rpc(d, 'save', p_layout=layout)
                assert (r.status_code, r.json().get('message')) == (422, 'deck_size'), (kind, width, height)
                assert s.call('POST', '/decks/main', owner.token, workspace).json() == row
            if least is not None:
                layout = h.layout(1)
                layout['widgets'][0].update(kind=kind, metric='sample.' + kind, w=least, h=height)
                r = change_rpc((s, owner, workspace, row), 'save', p_layout=layout)
                assert r.status_code == 200, (kind, least, height, r.text)
                row = s.call('POST', '/decks/main', owner.token, workspace).json()
                assert row['layout'] == layout
