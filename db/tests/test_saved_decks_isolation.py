"""S26: real cross-business API and database attacks; immutable history stays closed."""
import psycopg
import pytest
from db.tests import deck_helpers as h
from db.tests.test_function_row_ids import rpc
from db.tests.test_workspace_row_rules import rest

pytestmark = [
    pytest.mark.isolation,
    pytest.mark.skipif(h.needs_home_review(), reason="deck home migration awaits review"),
]


def test_deck_business_boundary(app_stack):
    s=app_stack;a,wa=s.owner_with_workspace('Deck A');b,wb=s.owner_with_workspace('Deck B')
    row=s.call('POST','/decks/main',a.token,wa).json();deck_id=row['id'];codes=[]
    for ws in (wa,wb):
        for table, key in (('kalmex_decks', 'id'), ('kalmex_deck_versions', 'deck_id')):
            response = rest(s, 'GET', table, b.token, ws, params={key: 'eq.' + deck_id})
            assert response.status_code == 403 or response.json() == [], response.text
            codes.append(response.status_code)
        for method,path,body in [('GET',f'/decks/{deck_id}/versions',None),
                                ('POST',f'/decks/{deck_id}/changes',{'operation':'save','expected_revision':row['revision'],'layout':h.layout(1)})]:
            r=s.call(method,path,b.token,ws,**({'json':body} if body else {}))
            assert r.status_code in (403,404),f'kalmex_decks route {path}: {r.status_code}'
            codes.append(r.status_code)
        r=rpc(s,'kalmex_deck_change',{'p_user':ws,'p_deck':deck_id,'p_expected':row['revision'],'p_operation':'save','p_layout':h.layout(1)},token=b.token,workspace=wb)
        assert r.status_code in (403,404),f'kalmex_deck_change: {r.status_code}'
        codes.append(r.status_code)
    r=rpc(s,'kalmex_deck_open',{'p_user':wa},token=b.token,workspace=wb)
    assert r.status_code in (403,404),f'kalmex_deck_open: {r.status_code}'
    codes.append(r.status_code)
    for table in ('kalmex_decks','kalmex_deck_versions'):
        r=rest(s,'GET',table,b.token,wb,params={'user_id':'eq.'+wa})
        assert r.json()==[],f'{table}: another business read rows'
        for method in ('PATCH','DELETE','POST'):
            r=rest(s,method,table,b.token,wb,params={'user_id':'eq.'+wa},
                   **({'json':{'user_id':wa,'layout':h.layout(1)}} if method!='DELETE' else {}))
            assert r.status_code==403,f'{table}: direct write {r.status_code}'
            codes.append(r.status_code)
    assert s.call('POST','/decks/main',a.token,wa).json()==row
    # Even a privileged writer cannot reassign a deck or its history to another business.
    with psycopg.connect(s.stack.dsn(),autocommit=True) as c:
        for table in ('kalmex_decks','kalmex_deck_versions'):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(f'update public.{table} set user_id=%s where user_id=%s',(wb,wa))
    h.evidence('isolation.json',{'forbidden_requests':len(codes),'statuses':codes,'row_reads_empty':2,'cross_business_successes':0})


def test_deck_workspace_rpc_refusals(app_stack):
    s = app_stack
    owner, workspace = s.owner_with_workspace('Deck owner')
    outsider, other_workspace = s.owner_with_workspace('Deck outsider')
    opened = s.call('POST', '/decks/main', owner.token, workspace)
    assert opened.status_code == 200, opened.text
    row = opened.json()

    requests = [
        ('kalmex_deck_open', {'p_user': workspace}),
        ('kalmex_deck_change', {
            'p_user': workspace, 'p_deck': row['id'], 'p_expected': row['revision'],
            'p_operation': 'save', 'p_layout': h.layout(1),
        }),
        ('kalmex_deck_change', {
            'p_user': other_workspace, 'p_deck': row['id'], 'p_expected': row['revision'],
            'p_operation': 'save', 'p_layout': h.layout(1),
        }),
    ]
    for name, args in requests:
        response = rpc(s, name, args, token=outsider.token, workspace=other_workspace)
        assert response.status_code in (403, 404) and response.json().get('message') != 'deck_disabled', response.text
    assert s.call('POST', '/decks/main', owner.token, workspace).json() == row
