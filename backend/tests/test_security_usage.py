import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from services import auth
from services.security_errors import UsageUnavailable
from services.tenancy import workspace_context
from services.usage import ledger, meter


@pytest.mark.parametrize('provider,model',[('elevenlabs','speech'),('openai','tts-1'),('openai','whisper-1')])
def test_meter_never_sends_unfunded_voice(monkeypatch,provider,model):
    import httpx
    from services.usage import meter,ledger
    monkeypatch.setattr(ledger,'reserve',lambda **kw: (_ for _ in ()).throw(OSError('down')))
    call=meter.Call(provider,httpx.Request('POST','https://example.test/audio',json={'text':'hello','model':model}))
    call.model=model
    with pytest.raises(UsageUnavailable):
        meter._reserve(call)

def test_spending_cap_is_a_paused_response():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from services.security_errors import install
    from services.usage.ledger import SpendingCapReached
    app=FastAPI(); install(app)
    @app.get('/paid')
    def paid():
        raise SpendingCapReached({'private':'detail'})
    response=TestClient(app).get('/paid')
    assert response.status_code==402
    from services.security_errors import SPENDING_CAP_MESSAGE
    assert response.json() == {'error': 'spending_cap', 'reason': 'budget', 'paused': True,
                               'code': 'spending_cap', 'detail': SPENDING_CAP_MESSAGE}


@pytest.mark.parametrize('who,workspace', [
    ('person', 'business'), (None, 'business'), ('person', None), (None, None),
])
@pytest.mark.parametrize('answer', [None, {}, {'outcome': 'unexpected'}, {'outcome': 'replay'}, OSError('tracker down')])
def test_paid_chat_is_refused_without_an_acknowledged_hold(monkeypatch, who, workspace, answer):
    def reserve_failed(*args):
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(auth, 'principal', lambda: SimpleNamespace(person_id=who) if who else None)
    monkeypatch.setattr(ledger, '_rpc', reserve_failed)
    monkeypatch.setattr(ledger, '_system_rpc', reserve_failed)
    send = Mock()
    monkeypatch.setattr(meter, '_original_sync', send, raising=False)
    request = httpx.Request('POST', 'https://api.anthropic.com/v1/messages',
                            json={'model': 'claude-haiku-4-5', 'messages': []})
    with workspace_context(workspace), pytest.raises(UsageUnavailable):
        meter._metered_sync(Mock(), request)
    send.assert_not_called()


def test_person_cap_does_not_drop_already_used_voice(monkeypatch):
    monkeypatch.setattr(auth, 'principal', lambda: SimpleNamespace(person_id='person'))
    calls = []

    def rpc(name, params):
        calls.append((name, params))
        if name == 'settle_kalmex_usage':
            return {'outcome': 'settled'}
        return {'outcome': 'paused' if params['p_optional'] else 'reserved'}

    monkeypatch.setattr(ledger, '_rpc', rpc)
    with workspace_context('business'):
        with pytest.raises(ledger.SpendingCapReached):
            ledger.reserve(provider='elevenlabs', model='speech', estimate=1, tags={'optional': False})
        assert ledger.record(provider='elevenlabs', model='speech', cost=1, basis='estimated') == {'outcome': 'settled'}
    assert calls[0][1]['p_voice_person'] == 'person'
    assert 'p_voice_person' not in calls[1][1]
    assert calls[0][1]['p_include_audio_models'] is True
    assert 'p_include_audio_models' not in calls[1][1]


def test_zero_cost_local_inference_still_reserves_at_the_paid_cap(monkeypatch):
    monkeypatch.setattr(auth, 'principal', lambda: SimpleNamespace(person_id='person'))

    def reserve(_name, params):
        return {'outcome': 'paused' if params['p_optional'] else 'reserved'}

    rpc = Mock(side_effect=reserve)
    monkeypatch.setattr(ledger, '_rpc', rpc)
    with workspace_context('business'):
        entry = ledger.reserve(provider='local', model='local-audio', estimate=0, tags={'optional': False})
    assert entry.workspace_id == 'business'
    rpc.assert_called_once()
    assert rpc.call_args.args[0] == 'reserve_kalmex_usage'
    params = rpc.call_args.args[1]
    assert float(params['p_estimate']) == 0.0
    assert 'p_voice_person' not in params
    assert 'p_include_audio_models' not in params


def test_local_inference_with_a_nonzero_estimate_respects_paid_cap(monkeypatch):
    monkeypatch.setattr(auth, 'principal', lambda: SimpleNamespace(person_id='person'))
    rpc = Mock(side_effect=lambda name, params: {
        'outcome': 'paused' if params['p_optional'] else 'reserved',
    })
    monkeypatch.setattr(ledger, '_rpc', rpc)
    with workspace_context('business'), pytest.raises(ledger.SpendingCapReached):
        ledger.reserve(provider='local', model='local-audio', estimate=.01, tags={'optional': False})
    rpc.assert_called_once()
    params = rpc.call_args.args[1]
    assert float(params['p_estimate']) == .01
    assert params['p_voice_person'] == 'person'
    assert params['p_include_audio_models'] is True


def test_worker_sends_uncertain_action_as_permanent_failure(monkeypatch):
    from services.background.actions import ActionUncertain
    from services.background.worker import Worker

    worker = Worker(worker_id='worker-a', dispatch=False, platform=False)
    rpc = Mock(return_value={'outcome': 'failed'})
    monkeypatch.setattr(worker, '_rpc', rpc)
    job = {'id': 'job-1', 'kind': 'agent_run', 'attempt_count': 1}

    asyncio.run(worker._failed(job, ActionUncertain('The earlier action could not be confirmed.')))

    rpc.assert_called_once()
    name, params = rpc.call_args.args
    assert name == 'retry_kalmex_job'
    assert params['p_job'] == job['id']
    assert params['p_permanent'] is True
    assert params['p_ledger_ceiling'] is None
    assert worker.stats['failed'] == 1
    assert worker.stats['retried'] == 0


def test_no_business_reserves_before_settlement(monkeypatch):
    rpc = Mock(side_effect=[{'outcome': 'reserved'}, {'outcome': 'settled'}])
    monkeypatch.setattr(ledger, '_system_rpc', rpc)
    entry = ledger.reserve(provider='anthropic', model='chat', estimate=.01)
    assert ledger.settle(entry, cost=.01, basis='estimated') == {'outcome': 'settled'}
    assert [args[0]['p_reserve'] for args, _ in rpc.call_args_list] == [True, False]
    assert rpc.call_args_list[0].args[0]['p_id'] == rpc.call_args_list[1].args[0]['p_id']


def test_refusal_body_is_safe_and_final():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from services.security_errors import install

    app = FastAPI()
    install(app)

    @app.post('/fake')
    def reply():
        raise UsageUnavailable() from OSError('private detail')

    response = TestClient(app).post('/fake')
    assert response.status_code == 503
    assert response.json() == {
        'code': 'usage_reservation_unavailable',
        'detail': 'Kalmex could not finish this reply. Try again in a moment.',
    }


def test_worker_defers_accounting_outage_without_consuming_an_attempt(monkeypatch):
    from services.background.worker import Worker

    owner = SimpleNamespace(worker_id='test', retry_base=1, stats={'failed': 0, 'retried': 0},
                            _rpc=Mock(return_value={'outcome': 'retry'}))
    job = {'id': 'test-job', 'kind': 'agent_run', 'attempt_count': 3, 'max_attempts': 3}
    asyncio.run(Worker._failed(owner, job, UsageUnavailable()))
    name, params = owner._rpc.call_args.args
    assert name == 'retry_kalmex_job'
    assert params['p_delay_seconds'] == 60
    assert params['p_keep_attempt'] is False
    assert params['p_ledger_ceiling'] == 1920
    assert owner.stats['retried'] == 1


def test_a_late_receipt_corrects_a_call_once(monkeypatch):
    call = meter.Call('anthropic', httpx.Request('POST', 'https://example.invalid/messages', json={}))
    call.entry = SimpleNamespace(id='one')
    writes = []
    monkeypatch.setattr(ledger, 'settle', lambda entry, **kw: writes.append((entry.id, kw['basis'])))
    for basis in ('estimated', 'estimated', 'measured', 'estimated', 'measured'):
        meter._settle(call, cost=0.004, basis=basis, units={}, reason='')
    assert writes == [('one', 'estimated'), ('one', 'measured')]


def test_spending_cap_reason_distinguishes_a_business_limit():
    from services.conversation_errors import failure_details, failure_message
    from services.security_errors import SPENDING_CAP_MESSAGE

    from services.usage.ledger import BusinessCapReached, CapReached

    for error in (ledger.SpendingCapReached({}), BusinessCapReached('cap')):
        assert failure_details(error)['failure_code'] == 'spending_cap'
        assert failure_message(error) == SPENDING_CAP_MESSAGE
    assert failure_details(CapReached('the limit of one turn'))['failure_code'] != 'spending_cap'
