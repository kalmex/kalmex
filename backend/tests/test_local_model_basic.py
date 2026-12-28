"""S118 LOCAL-MODEL-BASIC: a model on the owner's own computer in Core 0 (design <home>\\Kalmex\\checks\\
local-models-design\\DESIGN.md sections 1.2, 5.1, step 1 of section 8), against a fake OpenAI-compatible server
(tests/local_model_fake.py, a real HTTP server on 127.0.0.1; no model, no download, nothing leaves the machine).

Acceptance (the database and API parts, roles and the other business: db/tests/test_local_model_basic_db.py):
- Detect finds the server and lists its models; nothing running gives the plain state; Test shows the reply and
  its timings;
- a chat job on the local model streams; tool calls parse, streamed and not;
- one ledger row per call with provider 'local', cost 0, basis measured, also on the compatible
  compatible path; the ledger down means nothing is sent;
- without KALMEX_SELF_HOSTED_LOCAL_MODELS=1 every local address is refused; a public address is refused even
  with it; a model marked cloud is refused;
- the license table: by default only Apache 2.0 or MIT; a model no entry matches is listed under other models
  with its license not checked; every entry names its sources;
- local models take the person's own conversation only, never research or vision.
"""
from __future__ import annotations

from services.ai.sealed import open_for_test
import asyncio
import json
import re
import socket

import pytest

from services import ai
from services.ai import catalog, local_models, router
from services.ai.types import Message, Request, Tool
from services.tenancy import workspace_context
from tests.local_model_fake import FakeLedger, LocalModelFake, free_port

WS = 'ws-local-a'
TOOL = Tool('get_weather', 'The weather in a city.', {'type': 'object', 'properties': {'city': {'type': 'string'}},
                                                      'required': ['city']})


@pytest.fixture
def self_hosted(monkeypatch):
    monkeypatch.setenv('KALMEX_SELF_HOSTED_LOCAL_MODELS', '1')


@pytest.fixture
def ledger(monkeypatch):
    return FakeLedger().install(monkeypatch)


def avail(setup=None, keys=('anthropic',)):
    listed = {p: None for p in router.PROVIDER_ORDER}
    return router.Availability(WS, {p: p in keys for p in router.PROVIDER_ORDER}, listed, local=setup)


def given(monkeypatch, setup):
    """The person's own local model as router.run reads it (its row, owner rule 4)."""
    monkeypatch.setattr(router, '_read_local', lambda ws: setup)


def run(coro):
    return asyncio.run(coro)


# ------------------------------------------------------------------ detect and test

def test_detect_finds_the_server_and_lists_its_models(self_hosted):
    with LocalModelFake() as fake:
        found = run(local_models.detect(fake.base_url))
    assert found['state'] == 'found' and found['runtime'] == 'Ollama'
    offered = [m['name'] for m in found['models']]
    other = [m['name'] for m in found['other']]
    assert offered == ['mistral:latest', 'qwen3:8b'], offered          # Apache 2.0 by the table
    assert other == ['llama3.2:3b', 'my-own-model:1b'], other            # own terms; not in the table
    assert found['count'] == 4 and found['cloud_left_out'] == 1          # the cloud model is never listed
    mine = next(m for m in found['other'] if m['name'] == 'my-own-model:1b')
    assert mine['license_checked'] is False and mine['license'] == ''
    llama = next(m for m in found['other'] if m['name'] == 'llama3.2:3b')
    assert llama['license_checked'] is True and 'Llama' in llama['license'] and not llama['offered']
    assert all(m['id'] == 'local:' + m['name'] for m in found['models'] + found['other'])


def test_a_server_that_is_not_ollama_is_still_found(self_hosted):
    with LocalModelFake(models=['qwen3:8b'], ollama=False) as fake:
        found = run(local_models.detect(fake.base_url))
    assert found['state'] == 'found' and found['runtime'] == '' and found['count'] == 1


def test_nothing_running_gives_the_plain_state(self_hosted):
    found = run(local_models.detect(f'http://127.0.0.1:{free_port()}/v1'))
    assert found['state'] == 'nothing' and found['models'] == [] and found['count'] == 0


def test_the_test_button_shows_the_reply_and_its_timings(self_hosted, ledger):
    with LocalModelFake(delay=0.05) as fake, workspace_context(WS):
        result = run(local_models.test(fake.base_url, 'local:qwen3:8b', workspace_id=WS))
        sent = fake.chats[-1]
    assert result['reply'] == 'Two plus two is four.'
    assert result['first_word_seconds'] >= 0.05
    assert result['words_per_second'] is None or 0 < result['words_per_second'] < 200      # never a made-up speed
    assert result['output_tokens'] == 7
    fixed = json.loads(local_models.DATA_PATH.read_text(encoding='utf-8'))['test_request']
    assert sent['messages'][-1]['content'] == fixed['prompt'] and sent['max_tokens'] == fixed['max_output_tokens']
    assert sent['stream'] is True and sent['model'] == 'qwen3:8b'
    assert [r['provider'] for r in ledger.rows] == ['local'] and ledger.rows[0]['cost'] == 0


# ------------------------------------------------------------------ calls: streaming, tools, the ledger

def test_a_reply_request_on_the_local_model_streams(self_hosted, ledger, monkeypatch):
    """A call on the local model through the one local road is streamed, with one ledger row at 0 (the router no longer
    runs a local model: S118 LOCAL-MODEL-CHECK removed the chat and writing jobs)."""
    pieces = []

    async def on_text(piece):
        pieces.append(piece)
    with LocalModelFake() as fake, workspace_context(WS, environment_connections=True):
        setup = local_models.Setup(fake.base_url, 'local:qwen3:8b')
        request = Request(model='local:qwen3:8b', messages=[Message.user('Hello')], max_output_tokens=200)
        answer = run(local_models.complete(request, setup=setup, workspace_id=WS, feature='test', stream=True,
                                           on_text=on_text))
        sent = fake.chats[-1]
    assert len(pieces) > 1 and ''.join(open_for_test(p) for p in pieces) == open_for_test(answer.text) == 'Two plus two is four.'
    assert sent['stream'] is True and sent['model'] == 'qwen3:8b'
    rows = ledger.rows
    assert len(rows) == 1
    row = rows[0]
    assert (row['provider'], row['model'], row['cost'], row['basis'], row['status']) == (
        'local', 'qwen3:8b', 0, 'measured', 'settled')
    assert row['units']['input_tokens'] == 21 and row['units']['output_tokens'] == 7
    assert row['optional'] is False and row['workspace_id'] == WS


def test_tool_calls_parse_streamed_and_not(self_hosted, ledger):
    with LocalModelFake() as fake, workspace_context(WS):
        setup = local_models.Setup(fake.base_url, 'local:qwen3:8b')
        request = Request(model='local:qwen3:8b', messages=[Message.user('What is the weather in Paris?')],
                          tools=[TOOL], max_output_tokens=200)
        streamed = run(local_models.complete(request, setup=setup, workspace_id=WS, feature='test', stream=True))
        whole = run(local_models.complete(request, setup=setup, workspace_id=WS, feature='test', stream=False))
        sent = fake.chats[-1]
    for answer in (streamed, whole):
        assert answer.finish_reason == 'tool_calls'
        assert [(c.name, open_for_test(dict(c.arguments))) for c in answer.tool_calls] == [('get_weather', {'city': 'Paris'})]
    assert sent['tools'][0]['function']['name'] == 'get_weather'
    assert len(ledger.rows) == 2 and all(r['provider'] == 'local' and r['cost'] == 0 for r in ledger.rows)


def test_the_ledger_down_means_nothing_is_sent(self_hosted, monkeypatch):
    FakeLedger(down=True).install(monkeypatch)
    with LocalModelFake() as fake, workspace_context(WS, environment_connections=True):
        with pytest.raises(local_models.LedgerUnavailable):
            run(local_models.test(fake.base_url, 'local:qwen3:8b', workspace_id=WS))
        request = Request(model='local:qwen3:8b', messages=[Message.user('Hello')], max_output_tokens=50)
        with pytest.raises(local_models.LedgerUnavailable):
            run(local_models.complete(request, setup=local_models.Setup(fake.base_url, 'local:qwen3:8b'),
                                      workspace_id=WS, feature='test'))
        assert fake.chats == []


def test_a_local_model_is_never_sent_around_the_one_path(self_hosted, ledger):
    """services.ai.complete with a 'local:' model straight (no address check, no ledger row) is refused."""
    with LocalModelFake() as fake:
        request = Request(model='local:qwen3:8b', messages=[Message.user('Hello')], max_output_tokens=50)
        with pytest.raises(ai.ProviderError) as caught:
            run(ai.complete(request, key='', base_url=fake.base_url))
        assert caught.value.kind == 'not_configured'
        assert fake.chats == [] and ledger.rows == []


def test_no_business_no_local_call(self_hosted, ledger):
    with LocalModelFake() as fake:
        request = Request(model='local:qwen3:8b', messages=[Message.user('Hello')], max_output_tokens=50)
        with pytest.raises(local_models.LedgerUnavailable):
            run(local_models.complete(request, setup=local_models.Setup(fake.base_url, 'local:qwen3:8b'),
                                      workspace_id='', feature='test'))
        assert fake.chats == [] and ledger.rows == []


def test_the_compatible_path_writes_the_row_too(self_hosted, ledger, monkeypatch):
    from services.ai import compat
    from types import SimpleNamespace
    with LocalModelFake() as fake, workspace_context(WS):
        spec = {'region': 'local', 'prices': {}}
        spec.update({'id': 'local-qwen', 'provider': 'local', 'model': 'qwen3:8b', 'efforts': [],
                     'base_url': fake.base_url})
        card = SimpleNamespace(**spec)
        request = Request(model='qwen3:8b', messages=[Message.user('Hello')], max_output_tokens=50)
        answer = run(compat.complete(card, request, ''))
        assert open_for_test(answer.text) == 'Two plus two is four.'
        assert [(r['provider'], r['model'], r['cost'], r['basis']) for r in ledger.rows] == [
            ('local', 'qwen3:8b', 0, 'measured')]
        ledger.down = True
        sent = len(fake.chats)
        with pytest.raises(ai.ProviderError) as caught:
            run(compat.complete(card, request, ''))
        assert caught.value.kind == 'ledger_unavailable' and len(fake.chats) == sent


# ------------------------------------------------------------------ where a local model may be

LOCAL_ADDRESSES = ['http://127.0.0.1:11434/v1', 'http://localhost:11434/v1', 'http://10.0.0.5:11434/v1',
                   'http://192.168.1.20:8080/v1', 'http://172.16.3.4/v1', 'http://[::1]:11434/v1']


def _resolver(address):
    def resolve(host, port, type=None):
        return [(socket.AF_INET6 if ':' in address else socket.AF_INET, socket.SOCK_STREAM, 6, '', (address, port))]
    return resolve


@pytest.mark.parametrize('address', LOCAL_ADDRESSES)
def test_without_the_self_hosted_setting_every_local_address_is_refused(address, monkeypatch, ledger):
    monkeypatch.delenv('KALMEX_SELF_HOSTED_LOCAL_MODELS', raising=False)
    with pytest.raises(local_models.Refused) as caught:
        local_models.check_address(address, resolver=_resolver('127.0.0.1'))
    assert caught.value.code == 'not_self_hosted'
    found = run(local_models.detect(address))
    assert found['state'] == 'refused' and found['code'] == 'not_self_hosted'
    with workspace_context(WS):
        request = Request(model='local:qwen3:8b', messages=[Message.user('Hello')], max_output_tokens=50)
        with pytest.raises(local_models.Refused):
            run(local_models.complete(request, setup=local_models.Setup(address, 'local:qwen3:8b'),
                                      workspace_id=WS, feature='test'))
    assert ledger.rows == []
    a = avail(local_models.Setup(address, 'local:qwen3:8b'))
    assert a.can_run('local:qwen3:8b', 'conversation')[:2] == (False, 'not_self_hosted')


@pytest.mark.parametrize('address', LOCAL_ADDRESSES)
def test_with_the_setting_local_and_private_addresses_pass(address, self_hosted):
    target = local_models.check_address(address, resolver=_resolver('127.0.0.1'))
    assert target.address


@pytest.mark.parametrize('address,resolved', [('http://8.8.8.8/v1', None), ('https://models.example.com/v1', '93.184.216.34'),
                                              ('http://169.254.169.254/v1', None), ('http://0.0.0.0:11434/v1', None),
                                              ('http://metadata.google.internal/v1', None),
                                              ('ftp://127.0.0.1/v1', None), ('http://user:pw@127.0.0.1/v1', None)])
def test_a_public_or_unsafe_address_is_refused_even_self_hosted(address, resolved, self_hosted):
    with pytest.raises(local_models.Refused) as caught:
        local_models.check_address(address, resolver=_resolver(resolved or '8.8.8.8'))
    assert caught.value.code != 'not_self_hosted'
    if resolved:
        assert caught.value.code == 'public'


def test_a_model_marked_cloud_is_refused(self_hosted, ledger):
    for name in ('gpt-oss:120b-cloud', 'local:qwen3-coder:480b-cloud', 'glm-4.6:cloud'):
        assert local_models.is_cloud(name), name
    for name in ('qwen3:8b', 'mistral:latest', 'cloudy-model:7b'):
        assert not local_models.is_cloud(name), name
    with LocalModelFake() as fake, workspace_context(WS):
        request = Request(model='local:gpt-oss:120b-cloud', messages=[Message.user('Hello')], max_output_tokens=50)
        with pytest.raises(local_models.Refused) as caught:
            run(local_models.complete(request, setup=local_models.Setup(fake.base_url, 'local:gpt-oss:120b-cloud'),
                                      workspace_id=WS, feature='test'))
        assert caught.value.code == 'cloud' and fake.chats == [] and ledger.rows == []
    a = avail(local_models.Setup('http://127.0.0.1:11434/v1', 'local:gpt-oss:120b-cloud'))
    assert a.can_run('local:gpt-oss:120b-cloud', 'conversation')[:2] == (False, 'cloud')


# ------------------------------------------------------------------ the license table

def test_the_license_table_names_its_sources_and_offers_only_apache_or_mit():
    data = json.loads(local_models.DATA_PATH.read_text(encoding='utf-8'))
    assert data['allowed_licenses'] == ['Apache-2.0', 'MIT']
    assert data['default_address'] == 'http://127.0.0.1:11434/v1'
    for entry in data['licenses']:
        re.compile(entry['pattern'])
        assert entry['sources'] and all(s.startswith('https://') for s in entry['sources']), entry
        assert entry['license'] and entry['family'] and entry['verified'] is True, entry      # read by the independent check
    assert local_models.license_of('qwen3:8b')['offered'] is True
    assert local_models.license_of('phi4:latest')['license'] == 'MIT'
    assert local_models.license_of('qwen2.5:3b')['offered'] is False          # its own terms, not Apache 2.0
    assert local_models.license_of('qwen2.5:7b')['offered'] is True
    assert local_models.license_of('gemma3:4b')['offered'] is False
    unknown = local_models.license_of('something-new:9b')
    assert unknown == {**unknown, 'offered': False, 'license_checked': False, 'license': '', 'sources': []}


# ------------------------------------------------------------------ the jobs a local model takes

def test_a_local_model_takes_replies_only_and_is_never_chosen(self_hosted):
    """A person's own local model can take replies only (the kinds of work, S10 - MODEL-SELECTOR-M3); the one reader
    never resolves it (the catalogue has no entry for it: local models design step 2), so nothing chooses it; it is
    listed apart from the providers' models."""
    from services.ai import selection
    setup = local_models.Setup('http://127.0.0.1:11434/v1', 'local:qwen3:8b')
    a = avail(setup)
    assert a.can_run('local:qwen3:8b', 'conversation')[0] and a.can_run('local:qwen3:8b')[0]
    for kind in ('jobs', 'search', 'pictures'):
        assert a.can_run('local:qwen3:8b', kind)[:2] == (False, 'not_for_job'), kind
    assert a.can_run('local:mistral:latest', 'conversation')[:2] == (False, 'not_listed')   # not the chosen one
    assert avail(None).can_run('local:qwen3:8b', 'conversation')[:2] == (False, 'unknown')   # no hint
    assert catalog.cannot('local:qwen3:8b', 'conversation') == 'local_check'
    assert 'local:qwen3:8b' not in selection.candidates('conversation')
    view = router.picker(a)
    assert [m['id'] for m in view['local_models']] == ['local:qwen3:8b']
    assert view['local_models'][0]['prices'] == {'input': 0, 'output': 0}
    assert all(m['provider'] != 'local' for m in view['models'])     # the chat composer's lists never hold it
    assert 'local' not in view['providers'] and 'job_types' not in view
    assert catalog.prices('local:qwen3:8b') == {'input': 0.0, 'output': 0.0, 'cache_read': 0.0}


def test_the_local_routes_are_for_owners_and_admins():
    from services.auth import ROLE_RULES
    for route in ('PUT /ai/local', 'PUT /ai/local/key', 'POST /ai/local/detect', 'POST /ai/local/test'):
        assert ROLE_RULES.get(route) == 'admin', route


def test_a_local_call_is_free_in_the_catalog():
    from services.ai.types import Usage
    assert catalog.cost('local:qwen3:8b', Usage(input_tokens=1000, output_tokens=1000)) == 0
    assert catalog.model_info('local:qwen3:8b').provider == 'local'


# ------------------------------------------------------------------ round 2: Docker's host name, local cards

DOCKER = 'http://host.docker.internal:11434/v1'


def test_docker_host_name_resolving_private_is_accepted(self_hosted):
    target = local_models.check_address(DOCKER, resolver=_resolver('192.168.65.254'))
    assert target.address == '192.168.65.254' and target.host == 'host.docker.internal'
    assert target.connect_url() == 'http://192.168.65.254:11434/v1'      # the checked address, never resolved again


def test_docker_host_name_resolving_public_is_refused(self_hosted):
    with pytest.raises(local_models.Refused) as caught:
        local_models.check_address(DOCKER, resolver=_resolver('93.184.216.34'))
    assert caught.value.code == 'public'


def test_docker_host_name_that_does_not_resolve_gives_the_plain_state(self_hosted):
    def nowhere(host, port, type=None):
        raise socket.gaierror('no such name')
    with pytest.raises(local_models.Refused) as caught:
        local_models.check_address(DOCKER, resolver=nowhere)
    assert caught.value.code == 'unresolved'
    found = run(local_models.detect(DOCKER, resolver=nowhere))
    assert (found['state'], found['code']) == ('refused', 'unresolved')


def test_docker_host_name_on_a_hosted_server_is_refused(monkeypatch):
    monkeypatch.delenv('KALMEX_SELF_HOSTED_LOCAL_MODELS', raising=False)
    from services import urlguard
    with pytest.raises(local_models.Refused) as caught:
        local_models.check_address(DOCKER, resolver=_resolver('192.168.65.254'))
    assert caught.value.code == 'not_self_hosted'
    with pytest.raises(urlguard.UnsafeUrl) as hosted:            # an EU card, or a hosted server: never the name
        urlguard.check(DOCKER, resolver=_resolver('192.168.65.254'))
    assert hosted.value.code == 'metadata'
    monkeypatch.setenv('KALMEX_SELF_HOSTED_LOCAL_MODELS', '1')
    with pytest.raises(urlguard.UnsafeUrl):                       # only for a local model, even self-hosted
        urlguard.check(DOCKER, local_card=False, resolver=_resolver('192.168.65.254'))
    for other in ('http://metadata.google.internal/v1', 'http://gateway.docker.internal/v1'):
        with pytest.raises(local_models.Refused) as caught:
            local_models.check_address(other, resolver=_resolver('192.168.65.254'))
        assert caught.value.code == 'metadata'


def test_detect_tries_docker_second_at_the_default_address(self_hosted, monkeypatch):
    with LocalModelFake(models=['qwen3:8b']) as fake:
        nothing = f'http://127.0.0.1:{free_port()}/v1'
        monkeypatch.setattr(local_models, 'DEFAULT_ADDRESS', nothing)
        monkeypatch.setattr(local_models, 'DOCKER_ADDRESS', fake.base_url)
        found = run(local_models.detect_defaults(nothing))
        assert found['state'] == 'found' and found['address'] == fake.base_url
        other = f'http://127.0.0.1:{free_port()}/v1'          # any other address: no second try
        assert run(local_models.detect_defaults(other))['state'] == 'nothing'


def test_a_local_card_only_on_this_computer(monkeypatch):
    from services import urlguard
    monkeypatch.setenv('KALMEX_SELF_HOSTED_LOCAL_MODELS', '1')
    assert urlguard.check('http://10.0.0.5:11434/v1', local_card=True)
    with pytest.raises(urlguard.UnsafeUrl) as caught:
        urlguard.check('https://models.example.com/v1', local_card=True, resolver=_resolver('93.184.216.34'))
    assert caught.value.code == 'public' and 'public address is refused' in str(caught.value)
    with pytest.raises(urlguard.UnsafeUrl) as caught:
        urlguard.check('http://8.8.8.8/v1', local_card=True)
    assert caught.value.code == 'public'
    monkeypatch.delenv('KALMEX_SELF_HOSTED_LOCAL_MODELS')
    with pytest.raises(urlguard.UnsafeUrl) as caught:
        urlguard.check('http://10.0.0.5:11434/v1', local_card=True)
    assert caught.value.code == 'not_self_hosted'
    # an EU card keeps its own rule: a public address is fine
    assert urlguard.check('https://models.example.eu/v1', resolver=_resolver('93.184.216.34'))


def test_a_public_local_card_is_never_called(self_hosted, ledger):
    from services.ai import compat
    from types import SimpleNamespace
    spec = {'region': 'local', 'prices': {}}
    spec.update({'id': 'local-public', 'provider': 'local', 'model': 'qwen3:8b', 'efforts': [],
                 'base_url': 'http://8.8.8.8/v1'})
    card = SimpleNamespace(**spec)
    request = Request(model='qwen3:8b', messages=[Message.user('Hello')], max_output_tokens=50)
    with workspace_context(WS):
        with pytest.raises(ai.ProviderError) as caught:
            run(compat.complete(card, request, ''))
    assert caught.value.code == 'public'


def test_the_router_runs_no_local_model(self_hosted, monkeypatch):
    """S118 LOCAL-MODEL-CHECK (point 7): no kind of work runs on a local model through the router. The conversation's own
    call (services/ai/local_models.stream, the writer) is the one road; its usage row is the log of the call."""
    with LocalModelFake() as fake, workspace_context(WS, environment_connections=True):
        given(monkeypatch, local_models.Setup(fake.base_url, 'local:qwen3:8b'))
        with pytest.raises(router.ModelUnavailable) as caught:
            run(router.run('conversation', model='local:qwen3:8b', prompt='Hello', workspace_id=WS))
        assert caught.value.reason == 'not_for_job' and fake.chats == []
    assert not hasattr(local_models, 'JOBS') and not hasattr(local_models, 'set_job')
    assert 'jobs' not in local_models.Setup.__dataclass_fields__


# ------------------------------------------------------------------ fix round 3

def _resolver_many(*addresses):
    def resolve(host, port, type=None):
        return [(socket.AF_INET6 if ':' in a else socket.AF_INET, socket.SOCK_STREAM, 6, '', (a, port)) for a in addresses]
    return resolve


def test_rule4_another_persons_request_never_reaches_the_owners_model(self_hosted, monkeypatch):
    """Owner rule 4: for anyone else the owner's local model is a model Kalmex does not know: a request naming it is
    refused before anything is sent, with no hint of the address."""
    given(monkeypatch, None)                        # the asking person has no local model of their own
    with pytest.raises(router.ModelUnavailable) as caught:
        run(router.run('conversation', model='local:qwen3:8b', prompt='Hello', workspace_id=WS))
    assert caught.value.reason == 'not_for_job' and '127.0.0.1' not in caught.value.message
    assert router.picker(avail(None))['local_models'] == []


@pytest.mark.parametrize('address,inner', [
    ('2002:808:808::1', '8.8.8.8 in 6to4'),
    ('2001:0:4136:e378:8000:63bf:f7f7:f7f7', 'Teredo with public ends'),
    ('64:ff9b::808:808', '8.8.8.8 in NAT64'),
    ('64:ff9b:1::808:808', '8.8.8.8 in local-use NAT64'),
    ('::ffff:8.8.8.8', 'IPv4-mapped'),
    ('::8.8.8.8', 'IPv4-compatible')])
def test_an_ipv6_address_carrying_a_public_ipv4_is_refused(address, inner, self_hosted, monkeypatch):
    with pytest.raises(local_models.Refused):
        local_models.check_address(f'http://[{address}]:11434/v1')
    with pytest.raises(local_models.Refused):        # also behind a name
        local_models.check_address('http://models.lan:11434/v1', resolver=_resolver(address))
    monkeypatch.delenv('KALMEX_SELF_HOSTED_LOCAL_MODELS')
    from services import urlguard
    with pytest.raises(urlguard.UnsafeUrl):          # a hosted server: refused as well
        urlguard.check(f'http://[{address}]/v1', local_card=True)


def test_an_ipv6_address_carrying_a_private_ipv4_is_judged_by_it(self_hosted):
    assert local_models.check_address('http://[2002:c0a8:101::1]:11434/v1').address == '2002:c0a8:101::1'
    assert local_models.check_address('http://[::ffff:10.0.0.5]:11434/v1')
    from services import urlguard
    assert urlguard.is_local('2002:c0a8:101::1') and not urlguard.is_local('2002:808:808::1')
    assert not urlguard.is_local('2001:0:4136:e378:8000:63bf:3fff:fdfe')       # Teredo: its public server end


def test_the_license_rule_of_round_3():
    assert local_models.license_of('olmo2:7b')['offered'] is False
    assert 'Gemma Terms of Use' in local_models.license_of('olmo2:13b')['license']
    for name in ('gemma4:31b', 'gemma4:latest'):
        lic = local_models.license_of(name)
        assert lic['offered'] is True and lic['license'] == 'Apache-2.0' and lic['verified'] is True, name
        assert 'https://huggingface.co/google/gemma-4-31B-it' in lic['sources']
    for name in ('gemma3:4b', 'gemma3n:e4b', 'gemma2:9b', 'gemma:7b'):
        assert local_models.license_of(name)['offered'] is False, name
    assert local_models.license_of('qwen2.5:3b')['license'] == 'Qwen Research license (own terms)'
    assert local_models.license_of('qwen2.5:72b')['license'] == 'Qwen license (own terms)'
    assert 'https://huggingface.co/microsoft/Phi-4-mini-instruct' in local_models.license_of('phi4-mini:3.8b')['sources']
    assert local_models.license_of('phi4-mini:3.8b')['offered'] is True


def test_the_call_goes_to_the_checked_address_never_the_name(self_hosted, ledger):
    """C1: the guard resolves the name once; the call connects to that checked address (no second lookup that a
    name changing its answer could turn into a public or inside address)."""
    import httpx
    seen = []

    def answer(request):
        seen.append(request.url.host)
        body = ('data: {"choices":[{"index":0,"delta":{"content":"ok"},"finish_reason":"stop"}]}\n\n'
                'data: {"choices":[],"usage":{"prompt_tokens":1,"completion_tokens":1}}\n\ndata: [DONE]\n\n')
        return httpx.Response(200, headers={'content-type': 'text/event-stream'}, content=body.encode())

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as http:
            request = Request(model='local:qwen3:8b', messages=[Message.user('Hello')], max_output_tokens=20)
            return await local_models.complete(request, setup=local_models.Setup('http://models.lan:11434/v1', 'local:qwen3:8b'),
                                               workspace_id=WS, http=http, resolver=_resolver('10.1.2.3'))
    with workspace_context(WS):
        answer_ = run(go())
    assert open_for_test(answer_.text) == 'ok' and seen == ['10.1.2.3']


def test_every_resolved_address_is_checked_not_only_the_first(self_hosted):
    """C6: a name answering a private address first and a public one second is refused."""
    for name in ('http://models.lan:11434/v1', 'http://host.docker.internal:11434/v1'):
        with pytest.raises(local_models.Refused) as caught:
            local_models.check_address(name, resolver=_resolver_many('10.0.0.5', '8.8.8.8'))
        assert caught.value.code == 'public'
    assert local_models.check_address('http://models.lan/v1', resolver=_resolver_many('10.0.0.5', '192.168.1.2'))


def test_detect_never_follows_a_redirect(self_hosted):
    """C4: a server answering with a redirect is 'nothing found'; the place it points to is never asked."""
    with LocalModelFake() as second, LocalModelFake(redirect_to=f'http://127.0.0.1:{free_port()}') as first:
        first.redirect_to = second.base_url
        found = run(local_models.detect(first.base_url))
    assert found['state'] == 'nothing' and second.gets == [] and second.chats == []


def test_a_local_card_refuses_a_cloud_name(self_hosted, ledger):
    """C7: a card on the business's own machine whose model the runtime marks as cloud is never called."""
    from services.ai import compat
    from types import SimpleNamespace
    with LocalModelFake() as fake, workspace_context(WS):
        spec = {'region': 'local', 'prices': {}}
        spec.update({'id': 'local-cloud', 'provider': 'local', 'model': 'gpt-oss:120b-cloud', 'efforts': [],
                     'base_url': fake.base_url})
        card = SimpleNamespace(**spec)
        request = Request(model='gpt-oss:120b-cloud', messages=[Message.user('Hello')], max_output_tokens=20)
        with pytest.raises(ai.ProviderError) as caught:
            run(compat.complete(card, request, ''))
        assert caught.value.code == 'cloud' and fake.chats == [] and ledger.rows == []


@pytest.mark.parametrize('hosted', [True, False])
def test_loopback_is_never_allowed_for_a_public_card(hosted, monkeypatch):
    """C10: an EU (public) card may never point at this computer, hosted or self-hosted."""
    from services import urlguard
    if hosted:
        monkeypatch.delenv('KALMEX_SELF_HOSTED_LOCAL_MODELS', raising=False)
    else:
        monkeypatch.setenv('KALMEX_SELF_HOSTED_LOCAL_MODELS', '1')
    for url in ('http://127.0.0.1:11434/v1', 'http://[::1]/v1', 'http://localhost/v1', 'http://10.0.0.5/v1'):
        with pytest.raises(urlguard.UnsafeUrl):
            urlguard.check(url, local_card=False, resolver=_resolver('127.0.0.1'))


def test_the_routes_refuse_a_member_at_the_first_layer():
    """C11: the gate's role rule (ROLE_RULES) is the first layer; the route's own admin_only is the second."""
    from services.auth import ROLE_RULES, route_rule
    for route in ('PUT /ai/local', 'PUT /ai/local/key', 'POST /ai/local/detect', 'POST /ai/local/test'):
        method, path = route.split(' ')
        assert ROLE_RULES.get(route) == 'admin' and route_rule(method, path).get('role') == 'admin', route


# ------------------------------------------------------------------ round 4

def test_round4_a_demoted_persons_row_serves_nothing(self_hosted, monkeypatch):
    """The role is checked on every request: the row stays, it serves nothing while its person may not set one up;
    promoted back, it works again."""
    from dataclasses import replace
    mine = local_models.Setup('http://127.0.0.1:11434/v1', 'local:qwen3:8b', allowed=True)
    assert avail(mine).can_run('local:qwen3:8b', 'conversation')[0]
    demoted = replace(mine, allowed=False)
    a = avail(demoted)
    assert a.can_run('local:qwen3:8b', 'conversation')[:2] == (False, 'unknown')
    given(monkeypatch, demoted)
    with pytest.raises(router.ModelUnavailable) as caught:
        run(router.run('conversation', model='local:qwen3:8b', prompt='Hello', workspace_id=WS))
    assert caught.value.reason == 'not_for_job' and '127.0.0.1' not in caught.value.message
    assert router.picker(a)['local_models'] == []
    assert avail(replace(demoted, allowed=True)).can_run('local:qwen3:8b', 'conversation')[0]


def test_round4_the_role_is_read_from_the_request(monkeypatch):
    from services import auth

    class Who:
        def __init__(self, admin):
            self.person_id, self.admin = 'p-1', admin

        def has_role(self, role):
            return self.admin
    monkeypatch.setattr(auth, 'principal', lambda: Who(True))
    assert local_models.may_set_up() is True
    monkeypatch.setattr(auth, 'principal', lambda: Who(False))
    assert local_models.may_set_up() is False
    monkeypatch.setattr(auth, 'principal', lambda: None)
    assert local_models.may_set_up() is False


def test_round4_reading_and_removing_ones_own_is_every_members():
    from services.auth import ROLE_RULES
    for route in ('GET /ai/local', 'DELETE /ai/local', 'DELETE /ai/local/key'):
        assert route not in ROLE_RULES, route
    assert ROLE_RULES['PUT /ai/local/key'] == 'admin'


def test_round4_the_key_is_refused_without_echo():
    for value in (None, '', '   ', 12345, 'x' * (local_models.MAX_KEY + 1)):
        with pytest.raises(local_models.KeyRefused) as caught:
            local_models.set_key('ws', value, person_id='p-1')
        assert str(value)[:20] not in str(caught.value) or value in (None, '', '   ')


# ------------------------------------------------------------------ round 5: model settings

# ------------------------------------------------------------------ round 5: second layers get their own test

class _Rows:
    """A stand-in for the database client that applies eq filters and limit like PostgREST would, but WITHOUT the
    row rules: the backend's own person filter is the only thing that picks the right row (plant K03)."""

    def __init__(self, tables):
        self.tables = tables

    def table(self, name):
        rows, filters, n = list(self.tables.get(name, [])), [], [None]

        class Q:
            def select(self, *_a, **_k):
                return self

            def eq(self, col, val):
                filters.append((col, str(val)))
                return self

            def limit(self, k):
                n[0] = k
                return self

            def execute(self):
                data = [r for r in rows if all(str(r.get(c)) == v for c, v in filters)]
                return type('R', (), {'data': data[:n[0]] if n[0] else data})()
        return Q()


def test_round5_the_backend_reads_only_the_persons_own_row(monkeypatch):
    """K03: setup_of, key_set and the key read filter by the person themselves, not only by the row rules."""
    from services import supabase_client, vault
    other = {'user_id': WS, 'person_id': 'p-other', 'address': 'http://10.0.0.9:1/v1', 'model': 'mistral:latest',
             'ciphertext': 'c-other', 'nonce': 'n', 'key_id': 'k'}
    mine = {'user_id': WS, 'person_id': 'p-1', 'address': 'http://127.0.0.1:11434/v1', 'model': 'qwen3:8b',
            'ciphertext': 'c-mine', 'nonce': 'n', 'key_id': 'k'}
    db = _Rows({local_models.TABLE: [other, mine], local_models.KEY_TABLE: [other, mine]})
    monkeypatch.setattr(supabase_client, 'get_supabase', lambda: db)
    monkeypatch.setattr(local_models, 'requesting_person', lambda: 'p-1')
    monkeypatch.setattr(local_models, 'may_set_up', lambda: True)
    opened = []
    monkeypatch.setattr(vault, 'decrypt', lambda ws, name, sealed: opened.append((name, sealed['ciphertext'])) or 'k')
    monkeypatch.setattr(vault, '_remember', lambda *a, **k: None)
    setup = local_models.setup_of(WS)
    assert (setup.address, setup.model, setup.chat_on, setup.passed) == (
        'http://127.0.0.1:11434/v1', 'local:qwen3:8b', False, None)
    assert local_models._key(WS) == 'k' and opened == [('local-model-key:p-1', 'c-mine')]
    db.tables[local_models.KEY_TABLE] = [other]
    assert local_models.key_set(WS) is False and local_models._key(WS) == ''


def test_round5_the_admin_routes_carry_their_own_role_check():
    """K08: each route that sets up, detects, tests or stores a key checks owner or admin itself, not only through
    the gate's rule table (two layers, each tested)."""
    from routers import ai_models
    wanted = {('PUT', '/ai/local'), ('PUT', '/ai/local/key'), ('POST', '/ai/local/detect'), ('POST', '/ai/local/test')}
    found = set()
    for r in ai_models.router.routes:
        for method in getattr(r, 'methods', ()):
            if (method, r.path) in wanted:
                assert ai_models.admin_only in [d.dependency for d in r.dependencies], (method, r.path)
                found.add((method, r.path))
    assert found == wanted, wanted - found


def test_round5_the_local_use_nat64_prefix_is_judged_by_its_ipv4():
    """K10: 64:ff9b:1::/48 (RFC 8215) carries an IPv4 address and is judged by it, not by the reserved rule alone."""
    import ipaddress
    from services import urlguard
    assert urlguard.embedded(ipaddress.ip_address('64:ff9b:1::808:808')) == [ipaddress.ip_address('8.8.8.8')]
    assert urlguard.embedded(ipaddress.ip_address('64:ff9b:1::a00:5')) == [ipaddress.ip_address('10.0.0.5')]
    assert urlguard.is_local('64:ff9b:1::a00:5') and not urlguard.is_local('64:ff9b:1::808:808')


def test_round5_a_ledger_row_of_another_business_is_refused(self_hosted, monkeypatch):
    """C2: the reserved ledger row must belong to the business of the call; a row of another business means nothing
    is sent."""
    class OtherBusiness(FakeLedger):
        def reserve(self, **kw):
            entry = super().reserve(**kw)
            from dataclasses import replace
            return replace(entry, workspace_id='ws-someone-else')
    OtherBusiness().install(monkeypatch)
    with LocalModelFake() as fake, workspace_context(WS):
        request = Request(model='local:qwen3:8b', messages=[Message.user('Hello')], max_output_tokens=50)
        with pytest.raises(local_models.LedgerUnavailable):
            run(local_models.complete(request, setup=local_models.Setup(fake.base_url, 'local:qwen3:8b'),
                                      workspace_id=WS, feature='test'))
        assert fake.chats == []


def test_round5_a_name_longer_than_kalmex_takes_is_listed_without_use():
    """L-c: the model id holds 120 characters at every step (the job type choice, the request log, the usage
    ledger); a longer name is listed as not usable, and the save route takes no longer id."""
    from routers import ai_models
    ok = 'q' * (local_models.MODEL_ID_MAX - len('local:'))
    assert local_models.model_view(ok)['usable'] is True
    assert local_models.model_view(ok + 'x')['usable'] is False
    assert ai_models.LocalIn.model_fields['model'].metadata[-1].max_length == local_models.MODEL_ID_MAX
