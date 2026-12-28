"""Helpers for the account security tests: two-step factors through the Supabase Auth API of
the local stand-in, a software passkey, feature flags and the captured e-mails.

    p = s.sign_up()
    secret, factor = enroll_totp(s, p)           # p.token is now an aal2 token (the second step done)
    p2 = log_in(s, p.email, ua='Firefox ...', ip='203.0.113.9')   # a new session, aal1
    confirm_totp(s, p2, factor, secret)          # ... and its second step
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from db.smoke import second_step as two
from db.tests.appstack import PASSWORD, Person

CHROME_WINDOWS = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0 Safari/537.36'
FIREFOX_MAC = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 14.6; rv:132.0) Gecko/20100101 Firefox/132.0'
SAFARI_IPHONE = ('Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) '
                 'Version/18.0 Mobile/15E148 Safari/604.1')
GEO_CSV = Path(__file__).with_name('geo_test.csv')


def auth(s, path, body=None, token=None, method='POST', params=None, ua=None, ip=None):
    import httpx
    headers = {'apikey': s.stack.anon_key}
    if token:
        headers['Authorization'] = f'Bearer {token}'
    if ua:
        headers['User-Agent'] = ua
    if ip:
        headers['X-Forwarded-For'] = ip
    return httpx.request(method, f'{s.stack.url}/auth/v1/{path}', json=body, headers=headers, params=params, timeout=30)


def log_in(s, email, password=PASSWORD, ua=CHROME_WINDOWS, ip=None) -> Person:
    # S87 login lock: through the backend's sign-in route, as the web app signs in
    r = s.call('POST', '/auth/password', json={'email': email, 'password': password},
               headers={'User-Agent': ua, **({'X-Real-IP': ip} if ip else {})})
    assert r.status_code == 200, r.text
    b = r.json()
    return Person(email, b['access_token'], b['user']['id'], b.get('refresh_token', ''))


def enroll_totp(s, p: Person, name='Phone') -> tuple[str, str]:
    r = auth(s, 'factors', {'factor_type': 'totp', 'friendly_name': name, 'issuer': 'Kalmex'}, token=p.token)
    assert r.status_code == 200, r.text
    factor, secret = r.json()['id'], r.json()['totp']['secret']
    confirm_totp(s, p, factor, secret)
    return secret, factor


def confirm_totp(s, p: Person, factor: str, secret: str, code: str | None = None):
    ch = auth(s, f'factors/{factor}/challenge', {}, token=p.token)
    assert ch.status_code == 200, ch.text
    r = auth(s, f'factors/{factor}/verify', {'challenge_id': ch.json()['id'], 'code': code or two.totp_code(secret)},
             token=p.token)
    assert r.status_code == 200, r.text
    p.token, p.refresh = r.json()['access_token'], r.json()['refresh_token']
    return r


class SoftPasskey:
    """A software authenticator (ES256, attestation "none"), answering like a browser's passkey would."""

    def __init__(self, rp_id='localhost', origin='http://localhost:5173'):
        from cryptography.hazmat.primitives.asymmetric import ec
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.cred_id = os.urandom(16)
        self.count = 0
        self.rp_id, self.origin = rp_id, origin

    def _cose(self) -> dict:
        n = self.key.public_key().public_numbers()
        return {1: 2, 3: -7, -1: 1, -2: n.x.to_bytes(32, 'big'), -3: n.y.to_bytes(32, 'big')}

    def _client(self, kind, challenge, origin=None) -> bytes:
        return json.dumps({'type': kind, 'challenge': challenge, 'origin': origin or self.origin,
                           'crossOrigin': False}).encode()

    def register(self, options: dict, origin=None) -> dict:
        client = self._client('webauthn.create', options['challenge'], origin)
        auth_data = (hashlib.sha256(self.rp_id.encode()).digest() + bytes([0x41]) + self.count.to_bytes(4, 'big')
                     + bytes(16) + len(self.cred_id).to_bytes(2, 'big') + self.cred_id + two.cbor_encode(self._cose()))
        att = two.cbor_encode({'fmt': 'none', 'attStmt': {}, 'authData': auth_data})
        return {'id': two.b64u(self.cred_id), 'rawId': two.b64u(self.cred_id), 'type': 'public-key',
                'response': {'clientDataJSON': two.b64u(client), 'attestationObject': two.b64u(att)},
                'clientExtensionResults': {}}

    def sign(self, options: dict, origin=None, key=None) -> dict:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        self.count += 1
        client = self._client('webauthn.get', options['challenge'], origin)
        auth_data = hashlib.sha256(self.rp_id.encode()).digest() + bytes([0x01]) + self.count.to_bytes(4, 'big')
        sig = (key or self.key).sign(auth_data + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        return {'id': two.b64u(self.cred_id), 'rawId': two.b64u(self.cred_id), 'type': 'public-key',
                'response': {'authenticatorData': two.b64u(auth_data), 'clientDataJSON': two.b64u(client),
                             'signature': two.b64u(sig), 'userHandle': None}, 'clientExtensionResults': {}}


def webauthn_args(p):
    return {'rpId': p.rp_id, 'rpOrigins': [p.origin]}          # the names auth-js sends


def enroll_passkey(s, person: Person, passkey: SoftPasskey, name='Laptop passkey') -> str:
    r = auth(s, 'factors', {'factor_type': 'webauthn', 'friendly_name': name}, token=person.token)
    assert r.status_code == 200, r.text
    factor = r.json()['id']
    ch = auth(s, f'factors/{factor}/challenge', {'webauthn': webauthn_args(passkey)}, token=person.token)
    assert ch.status_code == 200 and ch.json()['webauthn']['type'] == 'create', ch.text
    cred = passkey.register(ch.json()['webauthn']['credential_options']['publicKey'])
    r = auth(s, f'factors/{factor}/verify', {'challenge_id': ch.json()['id'],
                                            'webauthn': {**webauthn_args(passkey), 'type': 'create',
                                                         'credential_response': cred}}, token=person.token)
    assert r.status_code == 200, r.text
    person.token, person.refresh = r.json()['access_token'], r.json()['refresh_token']
    return factor


def confirm_passkey(s, person: Person, factor: str, passkey: SoftPasskey, **sign_kw):
    ch = auth(s, f'factors/{factor}/challenge', {'webauthn': webauthn_args(passkey)}, token=person.token)
    assert ch.status_code == 200 and ch.json()['webauthn']['type'] == 'request', ch.text
    cred = passkey.sign(ch.json()['webauthn']['credential_options']['publicKey'], **sign_kw)
    return auth(s, f'factors/{factor}/verify', {'challenge_id': ch.json()['id'],
                                               'webauthn': {**webauthn_args(passkey), 'type': 'request',
                                                            'credential_response': cred}}, token=person.token)


def set_flag(s, key: str, workspaces=(), everyone=False):
    import psycopg
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('insert into public.kalmex_feature_flags(key, everyone) values (%s, %s) '
                  'on conflict (key) do update set everyone = excluded.everyone, enabled = true', (key, everyone))
        for ws in workspaces:
            c.execute('insert into public.kalmex_flag_workspaces(flag_key, workspace_id, is_on) values (%s, %s, true) '
                      'on conflict do nothing', (key, ws))
    refresh_flags()


def clear_flag(s, key: str):
    import psycopg
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('delete from public.kalmex_feature_flags where key = %s', (key,))
    refresh_flags()


def refresh_flags():
    from services import feature_flags
    feature_flags.store.reset(feature_flags.load_from_database)
    assert feature_flags.store.refresh_now(10)


def worker_sends() -> int:
    """What the job worker does every few seconds: find the new devices and send the security mails that wait."""
    from services import account_security
    from services.supabase_client import service_scope
    with service_scope('job:sign_in_alerts'):
        account_security.check_unclaimed_once()
        return account_security.send_due_mails()


def backend_mails(s, to: str | None = None, kind_prefix: str = '') -> list[dict]:
    folder = Path(s.stack.backend_env()['KALMEX_MAIL_CAPTURE_DIR'])
    out = []
    for f in sorted(folder.glob('*.json')) if folder.exists() else []:
        m = json.loads(f.read_text(encoding='utf-8'))
        if (to is None or m['to'] == to) and str(m.get('kind', '')).startswith(kind_prefix):
            out.append(m)
    return out


def not_me_code(mail: dict) -> str:
    import re
    return re.search(r'/not-me#alert=([A-Za-z0-9_-]+)', mail['text']).group(1)
