"""S87 security A: plain system errors, the admin audit, the operator identity. The bounded storage tests moved to
test_security_storage_contract.py (expand then contract, S87 - SECURITY-LAND)."""
import json
import uuid
import psycopg
import pytest



def test_system_error_is_plain(app_stack,monkeypatch):
    s=app_stack
    person,ws=s.owner_with_workspace('Error privacy')
    async def broken(*args, **kwargs):
        raise RuntimeError('private diagnostic detail')
    from services import system_check
    monkeypatch.setattr(system_check.checks,'run',broken)
    response=s.call('POST','/system-check/run',person.token,ws)
    assert response.status_code==500
    assert 'private diagnostic detail' not in response.text

def test_admin_action_has_audit_before_execution(app_stack,monkeypatch):
    s=app_stack
    observed=[]
    def check():
        with psycopg.connect(s.stack.dsn()) as c:
            observed.extend(c.execute("select actor,action from kalmex_private.operator_audit where action='POST /admin/vault/check'").fetchall())
        return {'ok':True}
    monkeypatch.setattr(s.main.workspace_settings_router.vault,'check_all',check)
    response=s.call('POST','/admin/vault/check',headers={'X-Admin-Token':s.admin_token})
    assert response.status_code==200, response.text
    assert ('local-test-operator','POST /admin/vault/check') in observed


def test_local_backend_refuses_start_without_operator_identity(app_stack, monkeypatch):
    import asyncio

    monkeypatch.delenv('KALMEX_OPERATOR_ID')

    async def start():
        async with app_stack.main.lifespan(app_stack.main.app):
            pytest.fail('Backend startup accepted a missing operator identity')

    with pytest.raises(RuntimeError, match='KALMEX_OPERATOR_ID'):
        asyncio.run(start())





def test_get_admin_route_is_audited(app_stack):
    response = app_stack.call('GET', '/admin/flags', headers={'X-Admin-Token': app_stack.admin_token})
    assert response.status_code == 200
    with psycopg.connect(app_stack.stack.dsn()) as conn:
        assert conn.execute(
            "select 1 from kalmex_private.operator_audit where action = 'GET /admin/flags'"
        ).fetchone()
