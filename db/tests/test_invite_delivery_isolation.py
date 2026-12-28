"""Persistent invite states and negative SQL authorization checks."""
import hashlib
import uuid
import psycopg
import pytest
from db import migrate
from db.tests.test_account_security_review import As, person

@pytest.fixture(scope='module')
def delivery_db(cluster):
    name = 'invite_' + uuid.uuid4().hex[:8]
    cluster.create_db(name)
    dsn = cluster.dsn(name)
    migrate.apply_release(dsn, shim=True, log=lambda *_: None)
    yield dsn
    cluster.drop_db(name)

def test_delivery_roles_and_states(delivery_db):
    dsn = delivery_db
    owner, admin, member, outsider = [person(dsn, label) for label in ['owner','admin','member','outsider']]
    with As(dsn, owner) as c:
        ws = str(c.execute("select public.kalmex_create_workspace('Invites')").fetchone()[0])
    with psycopg.connect(dsn, autocommit=True) as c:
        for who, role in [(admin,'admin'),(member,'member')]:
            c.execute('insert into public.workspace_members(workspace_id,user_id,role) values (%s,%s,%s)', (ws,who['id'],role))
    token = 'fake-invite-token-for-isolation'
    digest = hashlib.sha256(token.encode()).hexdigest()
    with As(dsn, owner, workspace=ws) as c:
        iid = c.execute("select public.kalmex_create_invite(%s,'friend@example.com','member',%s)",(ws,digest)).fetchone()[0]
        c.execute('select public.kalmex_invite_delivery_save(%s,%s,%s,false,%s)',(ws,iid,token,'mail_not_configured'))
        row = c.execute('select public.kalmex_invite_delivery_list(%s)',(ws,)).fetchone()[0][0]
        assert row['state'] == 'not_sent' and row['token'] == token
        c.execute('select public.kalmex_invite_delivery_save(%s,%s,%s,true,null)',(ws,iid,token))
        assert c.execute('select public.kalmex_invite_delivery_list(%s)',(ws,)).fetchone()[0][0]['state'] == 'sent'
    with As(dsn, admin, workspace=ws) as c:
        assert c.execute('select public.kalmex_invite_delivery_list(%s)',(ws,)).fetchone()[0][0]['token'] is None, 'admin invite token leaked'
    for who in [member, outsider]:
        with pytest.raises(psycopg.Error), As(dsn, who, workspace=ws) as c:
            c.execute('select public.kalmex_invite_delivery_list(%s)',(ws,))
        with pytest.raises(psycopg.Error), As(dsn, who, workspace=ws) as c:
            c.execute('select public.kalmex_invite_delivery_save(%s,%s,%s,true,null)',(ws,iid,token))
    for who in [owner,admin,member,outsider]:
        with pytest.raises(psycopg.Error), As(dsn, who, workspace=ws) as c:
            c.execute('select token from kalmex_private.invite_delivery')
    with As(dsn, outsider) as c:
        other = str(c.execute("select public.kalmex_create_workspace('Other')").fetchone()[0])
    with pytest.raises(psycopg.Error), As(dsn, outsider, workspace=other) as c:
        c.execute('select public.kalmex_invite_delivery_save(%s,%s,%s,true,null)',(other,iid,token))
    for column, state in [('expires_at','expired'),('accepted_at','accepted')]:
        with psycopg.connect(dsn, autocommit=True) as c:
            c.execute(f"update public.workspace_invites set {column}=now() - interval '1 day' where id=%s",(iid,))
        with As(dsn, owner, workspace=ws) as c:
            assert c.execute('select public.kalmex_invite_delivery_list(%s)',(ws,)).fetchone()[0][0]['state'] == state
