import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from services.security_config import settings

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize('env', [
    {'KALMEX_ENVIRONMENT': 'production'}, {'KALMEX_ENVIRONMENT': 'staging'},
    {'KALMEX_RELEASE': 'release'}, {'RAILWAY_ENVIRONMENT_NAME': 'production'},
    {'ALLOWED_ORIGIN': '*'}, {'ALLOWED_ORIGIN': 'https://good.test/path'},
])
def test_cors_refuses_unconfigured_or_wildcard(env):
    with pytest.raises(ValueError):
        settings(env)

@pytest.mark.needs_source('frontend/vercel.json')
def test_csp_and_standard_headers():
    config = json.loads((ROOT/'frontend/vercel.json').read_text())
    headers = {h['key'].lower(): h['value'] for r in config['headers'] if r['source']=='/(.*)' for h in r['headers']}
    csp = dict((part.strip().split(' ', 1) + [''])[:2] for part in headers['content-security-policy'].split(';') if part.strip())
    assert csp['default-src'] == "'none'"
    assert csp['script-src'] == "'self'"
    assert csp['object-src'] == "'none'" and csp['frame-ancestors'] == "'none'"
    assert headers['x-content-type-options'] == 'nosniff'
    assert headers['referrer-policy'] == 'no-referrer'
    assert headers['strict-transport-security'].startswith('max-age=31536000')
    assert 'permissions-policy' in headers


@pytest.mark.needs_source('tools/dependency_audit.py')
def test_dependency_severity_gate():
    import sys
    sys.path.insert(0,str(ROOT))
    from tools.dependency_audit import npm_findings,python_findings
    assert npm_findings({'vulnerabilities':{'bad':{'severity':'high'},'low':{'severity':'low'}}})==['bad']
    assert python_findings({'dependencies':[{'name':'bad','version':'1','vulns':[{'id':'TEST'}]}]})
    with pytest.raises(ValueError):
        npm_findings({'error':'unavailable'})
    with pytest.raises(ValueError):
        python_findings({'dependencies':[{'name':'unknown','skip_reason':'not found'}]})

@pytest.mark.parametrize('url', ['https://preview.example.test', 'https://vercel.app'])
def test_preview_requires_a_vercel_deployment_host(url):
    with pytest.raises(ValueError, match='exact Vercel deployment'):
        settings({'KALMEX_PREVIEW_ORIGINS': url})

def test_operator_audit_requires_true_result(monkeypatch):
    from services import operator_audit

    def rpc(name, args):
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=False))

    monkeypatch.setenv('KALMEX_OPERATOR_ID', 'test-operator')
    monkeypatch.setattr(operator_audit, 'get_supabase', lambda: SimpleNamespace(rpc=rpc))
    with pytest.raises(RuntimeError, match='audit was not recorded'):
        operator_audit.record('POST', '/admin/test')

def test_python_lock_resolves_uvloop_for_linux():
    name = 'requirements.txt'
    from packaging.requirements import Requirement

    lines = (ROOT / 'backend' / name).read_text(encoding='utf-8').splitlines()
    index = next(index for index, line in enumerate(lines) if line.startswith('uvloop=='))
    requirement = Requirement(lines[index].removesuffix(' \\'))
    assert requirement.marker.evaluate({'sys_platform': 'linux', 'platform_python_implementation': 'CPython'})
    assert not requirement.marker.evaluate({'sys_platform': 'win32', 'platform_python_implementation': 'CPython'})
    assert lines[index + 1].lstrip().startswith('--hash=sha256:')

@pytest.mark.needs_source('tools/dependency_audit.py')
def test_dependency_audit_uses_linux_lock_entries_from_windows():
    import sys
    sys.path.insert(0, str(ROOT))
    from tools.dependency_audit import linux_audit_lock

    lock = (ROOT / 'backend' / 'requirements.txt').read_text(encoding='utf-8')
    selected = linux_audit_lock(lock)
    assert 'uvloop==' in selected
    assert 'colorama==' not in selected
    assert ' ; ' not in selected
    uvloop = selected.split('uvloop==', 1)[1].split('\n#', 1)[0]
    assert '--hash=sha256:' in uvloop


def test_remote_http_origin_is_refused():
    with pytest.raises(ValueError, match='require HTTPS'):
        settings({'ALLOWED_ORIGIN': 'http://app.example.test'})
    assert 'http://localhost:5173' in settings({'ALLOWED_ORIGIN': 'http://localhost:5173'})['origins']


def test_both_exact_loopback_origins_can_be_configured():
    configured = settings({
        'ALLOWED_ORIGIN': 'http://127.0.0.1:5173',
        'SITE_ORIGINS': 'http://localhost:5173',
    })
    assert set(configured['origins']) == {'http://127.0.0.1:5173', 'http://localhost:5173'}
    assert configured['preview'] is None


def test_operator_identity_is_required_during_hosted_configuration():
    env = {'KALMEX_ENVIRONMENT': 'staging', 'ALLOWED_ORIGIN': 'https://app.example.test'}
    with pytest.raises(RuntimeError, match='KALMEX_OPERATOR_ID'):
        settings(env)
    assert settings({**env, 'KALMEX_OPERATOR_ID': 'test-operator'})['docs'] is None


def test_audit_database_error_prevents_admin_action(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from services import auth, operator_audit

    monkeypatch.setattr(auth, 'admin_token_ok', lambda headers: True)
    monkeypatch.setenv('KALMEX_OPERATOR_ID', 'test-operator')
    ran = []
    audit_attempts = []

    def write_audit():
        audit_attempts.append(True)
        raise OSError('simulated audit write failure')

    monkeypatch.setattr(operator_audit, 'get_supabase',
                        lambda: SimpleNamespace(rpc=lambda *args: SimpleNamespace(execute=write_audit)))
    app = FastAPI()
    app.add_middleware(auth.AuthGate)

    @app.post('/admin/vault/check')
    def admin_action():
        ran.append(True)

    response = TestClient(app, raise_server_exceptions=False).post('/admin/vault/check')
    assert response.status_code == 500
    assert audit_attempts == [True]
    assert not ran


def test_legacy_preview_configuration_refused():
    with pytest.raises(ValueError, match='PREVIEW_ORIGIN_REGEX'):
        settings({'PREVIEW_ORIGIN_REGEX': 'old-setting'})
