"""S114: real local authorization and worker liveness; no external credentials."""
import httpx
import psycopg
import pytest

pytestmark = pytest.mark.isolation


def test_s114_worker_and_cross_business_refusal(app_stack):
    s = app_stack
    a, wa = s.owner_with_workspace('Check A')
    b, wb = s.owner_with_workspace('Check B')
    def rpc(token, active, target, function='kalmex_check_worker'):
        return httpx.post(s.stack.url + '/rest/v1/rpc/' + function, timeout=15,
                          headers={'apikey': s.stack.anon_key, 'Authorization': 'Bearer ' + token,
                                   'X-Kalmex-Workspace': active}, json={'p_user': target})
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('delete from kalmex_private.worker_heartbeats')
        assert rpc(a.token, wa, wa).json() is False
        c.execute("insert into kalmex_private.worker_heartbeats(worker_id) values ('s114-test')")
        assert rpc(a.token, wa, wa).json() is True
        assert rpc(b.token, wb, wb).json() is True
        assert rpc(b.token, wb, wa, 'kalmex_worker_settings').status_code in (401, 403)
        c.execute("select public.kalmex_report_worker_settings('s114-test', array['ONE','TWO'])")
        assert rpc(a.token, wa, wa, 'kalmex_worker_settings').json() == ['ONE', 'TWO']
        c.execute("insert into kalmex_private.worker_heartbeats(worker_id,configured_names) values ('other',array['TWO'])")
        assert rpc(a.token, wa, wa, 'kalmex_worker_settings').json() == ['TWO']
        assert rpc(b.token, wb, wa).status_code in (401, 403), 'S114 worker cross-business access'
        assert rpc(b.token, wa, wa).status_code in (401, 403), 'S114 worker header forgery'
        c.execute("update kalmex_private.worker_heartbeats set seen_at=now()-interval '121 seconds'")
        assert rpc(a.token, wa, wa).json() is False
        c.execute('set role authenticated')
        c.execute("select set_config('request.jwt.claims', %s, false)",
                  ('{"sub":"' + b.user_id + '","role":"authenticated"}',))
        with pytest.raises(psycopg.Error):
            c.execute('select public.kalmex_check_worker(%s)', (wa,))
        c.execute('reset role')
    refused = s.call('POST', '/system-check/run', b.token, wa)
    assert refused.status_code == 403, 'S114 explicit check cross-business access'
    response = s.call('POST', '/system-check/run', b.token, wb)
    assert response.status_code == 200
    assert {r['key'] for r in response.json()} >= {'worker', 'database', 'ai_keys'}
    assert next(r for r in response.json() if r['key'] == 'database')['state'] == 'ok'
    assert any(r['state'] == 'failed' for r in response.json())
