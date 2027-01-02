from pathlib import Path
from types import SimpleNamespace

import pytest

from services.security_config import settings

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize('env', [
    {'KALMEX_ENVIRONMENT': 'production'}, {'KALMEX_ENVIRONMENT': 'staging'},
    {'KALMEX_RELEASE': 'release'},
    {'ALLOWED_ORIGIN': '*'}, {'ALLOWED_ORIGIN': 'https://good.test/path'},
])


def test_cors_refuses_unconfigured_or_wildcard(env):
    with pytest.raises(ValueError):
        settings(env)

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


def test_operator_identity_is_required_during_hosted_configuration():
    env = {'KALMEX_ENVIRONMENT': 'staging', 'ALLOWED_ORIGIN': 'https://app.example.test'}
    with pytest.raises(RuntimeError, match='KALMEX_OPERATOR_ID'):
        settings(env)
    assert settings({**env, 'KALMEX_OPERATOR_ID': 'test-operator'})['docs'] is None


def test_a_docker_installation_is_no_developers_copy(tmp_path):
    """The backend with what compose.yaml and the installer give it: the strict rules hold, the address of an installation as it
    was before is accepted, and the description of the server's addresses is not there."""
    import importlib.util
    import json
    import re
    import shlex
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root))
    from security_rules import local_development
    spec = importlib.util.spec_from_file_location('kalmex_bootstrap', root / 'deploy/self-host/bootstrap.py')
    bootstrap = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bootstrap)
    bootstrap.initialize(tmp_path / 'secrets', tmp_path / 'public')
    made = dict(shlex.split(line)[1].split('=', 1) for line in (tmp_path / 'secrets' / 'backend.env').read_text().splitlines())
    services = json.loads((root / 'compose.yaml').read_text(encoding='utf-8'))['services']
    for program in ('backend', 'worker'):
        for origin, shown in (('', 'http://localhost:8080'), ('https://kalmex.example.com', 'https://kalmex.example.com')):
            def fill(text):
                text = text.replace('${KALMEX_PORT:-8080}', '8080').replace('${KALMEX_ORIGIN:-http://localhost:8080}', shown)
                return re.sub(r'\$\{\w+:-([^}]*)\}', r'\1', text)
            env = {**made, **{k: fill(v) for k, v in services[program]['environment'].items()}}
            assert not local_development(env), program
            if program == 'backend':
                got = settings(env)
                assert (got['origins'], got['docs'], got['openapi']) == ([shown], None, None)
                assert settings({k: v for k, v in env.items() if k != 'KALMEX_ENVIRONMENT'})['docs'] == '/docs', 'the line in compose.yaml does it'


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
