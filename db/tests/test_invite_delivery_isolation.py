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

def listed(c, ws):
    """The open invitations as the program reads them: {id: address}. The invite's token is never among them."""
    rows = c.execute('select to_jsonb(i) from public.kalmex_workspace_invites(%s) i', (ws,)).fetchall()
    assert all('token' not in row for (row,) in rows), 'invite token leaked'
    return {row['id']: row['email'] for (row,) in rows}

def delivery(dsn, iid):
    with psycopg.connect(dsn) as c:
        return c.execute('select sent, reason, token from kalmex_private.invite_delivery where invite_id=%s', (iid,)).fetchone()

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
    assert delivery(dsn, iid) == (False, 'mail_not_configured', token)
    with As(dsn, owner, workspace=ws) as c:
        c.execute('select public.kalmex_invite_delivery_save(%s,%s,%s,true,null)',(ws,iid,token))
    assert delivery(dsn, iid) == (True, None, token)
    for who in [owner, admin]:
        with As(dsn, who, workspace=ws) as c:
            assert listed(c, ws) == {str(iid): 'friend@example.com'}
    for who in [member, outsider]:
        with pytest.raises(psycopg.Error), As(dsn, who, workspace=ws) as c:
            listed(c, ws)
        with pytest.raises(psycopg.Error), As(dsn, who, workspace=ws) as c:
            c.execute('select public.kalmex_invite_delivery_save(%s,%s,%s,true,null)',(ws,iid,token))
    for who in [owner,admin,member,outsider]:
        with pytest.raises(psycopg.Error), As(dsn, who, workspace=ws) as c:
            c.execute('select token from kalmex_private.invite_delivery')
    with As(dsn, outsider) as c:
        other = str(c.execute("select public.kalmex_create_workspace('Other')").fetchone()[0])
    with pytest.raises(psycopg.Error), As(dsn, outsider, workspace=other) as c:
        c.execute('select public.kalmex_invite_delivery_save(%s,%s,%s,true,null)',(other,iid,token))
    # an invitation that ran out, or was accepted, is no longer open
    for column, past in [('expires_at', "now() - interval '1 day'"), ('accepted_at', 'now()')]:
        with psycopg.connect(dsn, autocommit=True) as c:
            c.execute("update public.workspace_invites set expires_at=now() + interval '1 day' where id=%s", (iid,))
            with As(dsn, owner, workspace=ws) as o:
                assert listed(o, ws)
            c.execute(f'update public.workspace_invites set {column}={past} where id=%s', (iid,))
        with As(dsn, owner, workspace=ws) as c:
            assert listed(c, ws) == {}, column
