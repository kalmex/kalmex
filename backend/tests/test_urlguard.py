"""S10b fix round 1: where a business's own model card may send requests (no SSRF). The addresses a card may
not reach, the names that resolve to them, keys in the address, the self-hosted exception, and a call that
connects only to the address that was checked (DNS rebinding) and never follows a redirect."""
from __future__ import annotations

import asyncio
import json
import socket

import httpx
import pytest

from services.ai.errors import BadRequestError
from services import urlguard
from services.ai import compat
from services.ai.types import Message, Request, Text


def resolver(*answers):
    """A fake DNS: each call gives the next answer (a list of addresses)."""
    calls = []
    queue = list(answers)

    def resolve(host, port, type=0):
        calls.append(host)
        found = queue.pop(0) if len(queue) > 1 else queue[0]
        if found is None:
            raise socket.gaierror('no such name')
        return [(socket.AF_INET6 if ':' in a else socket.AF_INET, socket.SOCK_STREAM, 6, '', (a, port)) for a in found]
    resolve.calls = calls
    return resolve


PUBLIC = resolver(['93.184.216.34'])

REFUSED = [
    ('http://169.254.169.254/latest/meta-data', 'link_local'),
    ('http://10.0.0.5/v1', 'private'), ('http://192.168.1.10/v1', 'private'), ('http://172.16.4.1/v1', 'private'),
    ('http://172.31.255.1/v1', 'private'), ('http://127.0.0.1:11434/v1', 'private'), ('http://localhost:8000/v1', 'private'),
    ('http://[::1]:8000/v1', 'private'), ('http://0.0.0.0:8000/v1', 'unspecified'), ('http://[::]/v1', 'unspecified'),
    ('http://100.64.0.1/v1', 'private'), ('http://[fd00::1]/v1', 'private'), ('http://[fe80::1]/v1', 'link_local'),
    ('http://[::ffff:127.0.0.1]/v1', 'private'), ('http://[::ffff:169.254.169.254]/v1', 'link_local'),
    ('http://metadata.google.internal/computeMetadata/v1', 'metadata'), ('http://anything.internal/v1', 'metadata'),
    ('ftp://example.com/v1', 'bad_scheme'), ('file:///etc/passwd', 'bad_scheme'),
    ('https://user:sk-secret@api.example.com/v1', 'credentials'), ('https://user@api.example.com/v1', 'credentials'),
    ('https://api.example.com/v1?api_key=abc', 'key_in_url'), ('https://api.example.com/v1?x=1', 'query'),
    ('https://api.example.com/v1#frag', 'query'), ('https://api.example.com/sk-abcdef0123456789/v1', 'key_in_url'),
    ('https://api.example.com/v1/AbCdEf0123456789XyZ0123456789', 'key_in_url'),
    # S10b fix round 2: keys in the path in other shapes
    ('https://api.example.com/v1;api_key=abc123', 'key_in_url'), ('https://api.example.com/key=abc123/v1', 'key_in_url'),
    ('https://api.example.com/v1/token=zzz', 'key_in_url'), ('https://api.example.com/v1/Bearer%20abc', 'key_in_url'),
    ('https://api.example.com/v1/apikey/abcdef123456', 'key_in_url'), ('https://api.example.com/v1/k3y-AbC123xyZ', 'key_in_url'),
    # the IPv4 inside IPv6 transition forms
    ('http://[2002:a9fe:a9fe::]/v1', 'link_local'), ('http://[2001::a9fe:a9fe]/v1', 'unspecified'),
    ('http://[2002:7f00:1::]/v1', 'private'), ('http://[64:ff9b::7f00:1]/v1', 'private'), ('http://[::127.0.0.1]/v1', 'private'),
]


@pytest.mark.parametrize('url,code', REFUSED)
def test_refused_addresses(url, code, monkeypatch):
    monkeypatch.delenv(urlguard.SELF_HOST_SETTING, raising=False)
    with pytest.raises(urlguard.UnsafeUrl) as exc:
        urlguard.check(url, resolver=resolver(['127.0.0.1']) if 'localhost' in url else PUBLIC)
    assert exc.value.code == code, (url, exc.value.code)


@pytest.mark.parametrize('answer', [['10.1.2.3'], ['169.254.169.254'], ['93.184.216.34', '127.0.0.1'], ['::1'], None])
def test_names_that_resolve_inside_are_refused(answer):
    """Every address a name resolves to must be public, not just the first; an unknown name is refused."""
    with pytest.raises(urlguard.UnsafeUrl):
        urlguard.check('https://models.example.eu/v1', resolver=resolver(answer))


def test_a_public_address_is_allowed():
    assert urlguard.check('https://api.mistral.ai/v1/', resolver=PUBLIC) == 'https://api.mistral.ai/v1'
    for path in ('/openai/deployments/llama-3-70b-instruct', '/v1/models/Meta-Llama-3.1-70B-Instruct', '/api/v2'):
        assert urlguard.check('https://models.example.eu' + path, resolver=PUBLIC)


def test_metadata_inside_transition_forms_stays_refused_on_a_self_hosted_core(monkeypatch):
    monkeypatch.setenv(urlguard.SELF_HOST_SETTING, '1')
    for url in ('http://[2002:a9fe:a9fe::]/v1', 'http://[2001:0:4136:e378:8000:63bf:5601:5601]/v1',
                'http://[64:ff9b::a9fe:a9fe]/v1', 'http://[::ffff:169.254.169.254]/v1', 'http://[2002::]/v1'):
        with pytest.raises(urlguard.UnsafeUrl):
            urlguard.check(url, local_card=True)


def test_the_name_is_resolved_off_the_event_loop():
    """A slow DNS answer must not freeze the other requests of the process."""
    import time

    def slow(host, port, type=0):
        time.sleep(0.5)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', port))]
    ticks = []

    async def ticker():
        for _ in range(8):
            ticks.append(time.monotonic())
            await asyncio.sleep(0.05)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={
                'choices': [{'message': {'content': 'ok'}}], 'usage': {}}))) as http:
            await asyncio.gather(ticker(), compat.complete(card('https://models.example.eu/v1'), request(), '', http=http,
                                                           resolver=slow))
    asyncio.run(go())
    assert max(b - a for a, b in zip(ticks, ticks[1:])) < 0.3


def test_a_local_model_only_on_a_self_hosted_core(monkeypatch):
    monkeypatch.delenv(urlguard.SELF_HOST_SETTING, raising=False)
    with pytest.raises(urlguard.UnsafeUrl):
        urlguard.check('http://127.0.0.1:11434/v1', local_card=True)
    monkeypatch.setenv(urlguard.SELF_HOST_SETTING, '1')
    assert urlguard.check('http://127.0.0.1:11434/v1', local_card=True)
    assert urlguard.check('http://192.168.1.20:8000/v1', local_card=True)
    with pytest.raises(urlguard.UnsafeUrl):                       # an EU card never, even self-hosted
        urlguard.check('http://127.0.0.1:11434/v1', local_card=False)
    for url in ('http://169.254.169.254/v1', 'http://0.0.0.0:11434/v1', 'http://metadata.google.internal/v1'):
        with pytest.raises(urlguard.UnsafeUrl):                   # metadata and 0.0.0.0 stay refused
            urlguard.check(url, local_card=True)


def card(base_url):
    from types import SimpleNamespace
    return SimpleNamespace(id='eu-model', provider='mistral', model='m', region='eu', base_url=base_url, prices={})


def request():
    return Request(model='m', messages=(Message('user', (Text('hi'),)),), max_output_tokens=50)


def test_the_call_connects_to_the_checked_address_only():
    """DNS rebinding: the name is resolved once for the call, checked, and the call goes to THAT address with
    the name kept for TLS and the Host header; a second, different answer is never used."""
    rebinding = resolver(['93.184.216.34'], ['127.0.0.1'])
    seen = []

    def handler(req: httpx.Request):
        seen.append((req.url.host, req.headers['host'], req.extensions.get('sni_hostname')))
        return httpx.Response(200, json={'id': 'x', 'choices': [{'message': {'content': 'hello'}, 'finish_reason': 'stop'}],
                                         'usage': {'prompt_tokens': 3, 'completion_tokens': 1}})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            return await compat.complete(card('https://models.example.eu/v1'), request(), 'k', http=http, resolver=rebinding)
    answer = asyncio.run(go())
    from services.ai.sealed import open_for_test
    assert open_for_test(answer.text) == 'hello'
    assert seen == [('93.184.216.34', 'models.example.eu', 'models.example.eu')]
    assert len(rebinding.calls) == 1


def test_a_call_to_an_inside_address_is_refused_before_sending():
    sent = []

    async def go(url, answer):
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: sent.append(r) or httpx.Response(200))) as http:
            await compat.complete(card(url), request(), '', http=http, resolver=resolver(answer))
    for url, answer in (('https://models.example.eu/v1', ['10.0.0.1']), ('http://169.254.169.254/v1', ['169.254.169.254'])):
        with pytest.raises(BadRequestError):
            asyncio.run(go(url, answer))
    assert sent == []


def test_redirects_are_never_followed():
    def handler(req):
        return httpx.Response(302, headers={'location': 'http://169.254.169.254/latest'})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            await compat.complete(card('https://models.example.eu/v1'), request(), '', http=http, resolver=PUBLIC)
    with pytest.raises(BadRequestError) as exc:
        asyncio.run(go())
    assert exc.value.code == 'redirect'


def test_the_body_holds_no_key():
    body = compat.body(card('https://models.example.eu/v1'), request())
    assert 'key' not in json.dumps(body).lower()
