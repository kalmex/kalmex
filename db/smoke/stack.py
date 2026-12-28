"""A local stand-in for the Supabase API in front of a migration-built database (tests only).

    real PostgreSQL (db/cluster.py, migrations applied)
        <- real PostgREST (the same REST server Supabase runs)       /rest/v1/*
        <- a small auth stand-in that speaks the Supabase Auth API    /auth/v1/*

The backend is pointed at this gateway exactly as it is pointed at Supabase (SUPABASE_URL, the anon
key, the service-role key and the JWT secret), so the tests run the real backend code against the
real database schema and the real row rules.

The auth stand-in is NOT Supabase Auth, but it does the real checks of the calls it covers, with the
same request and response shapes and the same tables (auth.users, auth.sessions,
auth.refresh_tokens, auth.one_time_tokens):

    POST /auth/v1/signup                       e-mail and password; with confirmations on, a
                                               confirmation e-mail instead of a session
    POST /auth/v1/verify                       {type: signup | email | recovery, token_hash} -> a session
    POST /auth/v1/token?grant_type=password    refuses unconfirmed addresses and wrong passwords
    POST /auth/v1/token?grant_type=refresh_token   rotates the refresh token
    POST /auth/v1/recover                      a password recovery e-mail
    GET  /auth/v1/user, PUT /auth/v1/user      the signed-in user; change the password
    POST /auth/v1/logout                       ends the session (scope local, others or global)
    GET  /auth/v1/settings, /auth/v1/.well-known/jwks.json
    /storage/v1/object ...                     upload, download, list, move and remove, run as the
                                               caller on storage.objects (the storage row rules decide)

Feature 1.11 adds what account security needs, with Supabase Auth's request and response
shapes (the web app's own auth-js client talks to it unchanged):

    POST   /auth/v1/factors                    enrol a two-step factor: totp (a secret and its
                                               otpauth address) or webauthn (a passkey)
    POST   /auth/v1/factors/{id}/challenge     a challenge (for webauthn: the browser's options)
    POST   /auth/v1/factors/{id}/verify        checks the code or the passkey's answer
                                               (db/smoke/second_step.py); the session becomes aal2
    DELETE /auth/v1/factors/{id}               remove a factor (a verified one needs an aal2 session)
    GET    /auth/v1/authorize?provider=        Google and Apple sign-in, against a local fake provider
    GET|POST /auth/v1/callback                 (/fake-idp/<provider>/...): a new person, or the same
                                               person when the address is already known (identities
                                               are linked). With a code_challenge (PKCE, the web app's
                                               flow) the browser comes back with ?code= only and trades
                                               it, with the verifier only it holds, at
    POST   /auth/v1/token?grant_type=pkce      {auth_code, code_verifier} -> a session. The provider's
                                               code answers one sign-in (its state) and carries that
                                               sign-in's nonce: another sign-in's code or nonce is refused
    POST   /auth/v1/otp                        an e-mail sign-in link for an existing person (opened with
                                               /verify type email); a password lock does not stop it
    sessions keep their id when refreshed (as Supabase's do) and record the browser and IP address;
    the password and two-step attempt hooks (kalmex_private.sign_in_try_hook) run as Supabase runs
    them; a password from the leaked-password list is refused (weak_password, reason "pwned").

Access tokens are HS256 JWTs signed with the PostgREST secret, carrying sub, role, aud, email, exp,
iat, session_id, aal and amr like Supabase's. E-mails are not sent: they are kept in `stack.mailbox` (and
written to `stack.mail_dir`) so tests can follow the links. Passwords are stored as PBKDF2 hashes.
A full Supabase stack (`supabase start`) replaces this stand-in in CI.

PostgREST: set KALMEX_POSTGREST_BIN to the postgrest executable, or put postgrest on PATH.
"""
import asyncio
import hashlib
import json
import os
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path


def postgrest_bin():
    env = os.getenv('KALMEX_POSTGREST_BIN')
    if env and Path(env).exists():
        return env
    return shutil.which('postgrest')


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def _wait_port(port: int, seconds: float = 30) -> None:
    end = time.time() + seconds
    while time.time() < end:
        with socket.socket() as s:
            if s.connect_ex(('127.0.0.1', port)) == 0:
                return
        time.sleep(0.2)
    raise RuntimeError(f'nothing listening on port {port}')


def _pw_hash(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(8)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), salt.encode(), 20000).hex()
    return f'pbkdf2${salt}${digest}'


def _pw_ok(password: str, stored: str | None) -> bool:
    try:
        _, salt, _digest = (stored or '').split('$')
    except ValueError:
        return False
    return secrets.compare_digest(_pw_hash(password, salt), stored)


# Passwords known from breaches (a few of the most common): Supabase checks every new password against
# Have I Been Pwned when "leaked password protection" is on; the stand-in refuses these the same way.
LEAKED_PASSWORDS = frozenset({
    'password', 'password1', 'password123', '12345678', '123456789', '1234567890', 'qwerty123', 'qwertyuiop',
    'iloveyou', '11111111', 'abc12345', 'letmein1', 'welcome1', 'sunshine', 'princess', 'football', 'baseball',
    'superman', 'trustno1', 'passw0rd', 'admin123', 'p@ssw0rd', 'monkey123', 'dragon12', 'starwars'})
# The fake sign-in providers this stand-in serves when they are switched on (`providers=`).
PROVIDERS = ('google', 'apple')


class Stack:
    def __init__(self, db_port: int, db_name: str, autoconfirm: bool = True, access_minutes: int = 60,
                 providers: tuple = (), leaked_check: bool = True, hooks: bool = True, token_hook: bool = False,
                 redirect_pattern: str = r'^http://(127\.0\.0\.1|localhost)(:\d+)?(/.*)?$'):
        import jwt
        self.jwt = jwt
        self.providers = tuple(p for p in providers if p in PROVIDERS)
        self.leaked_check, self.hooks, self.redirect_pattern = leaked_check, hooks, redirect_pattern
        # the auth service's hooks, as a deployment has them (S87 - SECURITY-LAND, the password count modes):
        # hooks = the password and two-step verification hooks (Team, Enterprise, self-hosted GoTrue);
        # token_hook = the custom access token hook (every plan), run on every token made for a new session
        self.token_hook = token_hook
        self.db_port, self.db_name = db_port, db_name
        self.secret = secrets.token_urlsafe(48)
        self.rest_port = _free_port()
        self.gateway_port = _free_port()
        self.dir = Path(tempfile.mkdtemp(prefix='kalmex-smoke-'))
        self.mail_dir = self.dir / 'mail'
        self.mail_dir.mkdir()
        self.mailbox: list[dict] = []
        self.autoconfirm = autoconfirm
        self.access_minutes = access_minutes
        self.proc = None
        self.server = None
        self.anon_key = self.sign({'role': 'anon', 'iss': 'kalmex-smoke'}, hours=24)
        self.service_key = self.sign({'role': 'service_role', 'iss': 'kalmex-smoke'}, hours=24)

    # ---- tokens
    def sign(self, claims: dict, hours: float = 1) -> str:
        now = datetime.now(timezone.utc)
        body = {'iat': int(now.timestamp()), 'exp': int((now + timedelta(hours=hours)).timestamp()), **claims}
        return self.jwt.encode(body, self.secret, algorithm='HS256')

    def verify(self, token: str) -> dict:
        return self.jwt.decode(token, self.secret, algorithms=['HS256'], options={'verify_aud': False})

    @property
    def url(self) -> str:
        return f'http://127.0.0.1:{self.gateway_port}'

    def dsn(self) -> str:
        return f'postgresql://postgres@127.0.0.1:{self.db_port}/{self.db_name}'

    def backend_env(self) -> dict:
        """The environment that points the backend at this stack, as it is pointed at Supabase."""
        return {'SUPABASE_URL': self.url, 'SUPABASE_ANON_KEY': self.anon_key,
                'KALMEX_OPERATOR_ID': 'local-test-operator',
                'SUPABASE_SERVICE_ROLE_KEY': self.service_key, 'SUPABASE_JWT_SECRET': self.secret,
                'KALMEX_MAIL_CAPTURE_DIR': str(self.mail_dir / 'backend'),
                # feature 1.3: the key vault's master key of this throwaway stack (never a real one)
                'KALMEX_VAULT_KEYS': self.vault_keys}

    @property
    def vault_keys(self) -> str:
        if not getattr(self, '_vault_keys', None):
            import base64
            import secrets as _s
            self._vault_keys = 'stack-1:' + base64.b64encode(_s.token_bytes(32)).decode()
        return self._vault_keys

    def mails_to(self, email: str, kind: str | None = None) -> list[dict]:
        return [m for m in self.mailbox if m['to'] == email.lower() and (kind is None or m['kind'] == kind)]

    # ---- PostgREST
    def start_postgrest(self, exe: str, pool: int = 20):
        conf = self.dir / 'postgrest.conf'
        conf.write_text('\n'.join([
            f'db-uri = "postgres://authenticator@127.0.0.1:{self.db_port}/{self.db_name}"',
            'db-schemas = "public"',
            'db-extra-search-path = "public, extensions"',
            'db-anon-role = "anon"',
            f'jwt-secret = "{self.secret}"',
            'server-host = "127.0.0.1"',
            f'server-port = {self.rest_port}',
            f'db-pool = {pool}',
        ]) + '\n', encoding='utf-8')
        log = open(self.dir / 'postgrest.log', 'wb')
        env = dict(os.environ)
        # PostgREST needs libpq. On Windows it is found through PATH: add a PostgreSQL bin folder.
        libpq = os.getenv('KALMEX_LIBPQ_DIR')
        if not libpq:
            from db.cluster import find_bin
            for candidate in (Path(__file__).resolve().parents[3] / 'tools' / 'pgsql' / 'bin', find_bin()):
                if (Path(candidate) / 'libpq.dll').exists() or (Path(candidate) / 'libpq.so').exists():
                    libpq = str(candidate)
                    break
        if libpq:
            env['PATH'] = libpq + os.pathsep + env.get('PATH', '')
        self.proc = subprocess.Popen([exe, str(conf)], stdin=subprocess.DEVNULL, stdout=log,
                                     stderr=subprocess.STDOUT, env=env)
        _wait_port(self.rest_port, 60)
        import httpx
        end = time.time() + 30
        while time.time() < end:
            try:
                if httpx.get(f'http://127.0.0.1:{self.rest_port}/', timeout=5).status_code < 500:
                    return
            except Exception:
                pass
            time.sleep(0.3)
        raise RuntimeError('PostgREST did not become ready: ' + self.postgrest_log())

    def postgrest_log(self) -> str:
        try:
            return (self.dir / 'postgrest.log').read_text(encoding='utf-8', errors='replace')[-3000:]
        except OSError:
            return ''

    # ---- the gateway (auth stand-in + REST pass-through)
    def app(self):
        import httpx
        import psycopg
        from fastapi import FastAPI, Request
        from fastapi.responses import JSONResponse, Response

        app = FastAPI()
        rest = f'http://127.0.0.1:{self.rest_port}'
        stack = self
        clients: dict = {}

        def rest_client():
            # one pooled client per event loop (the gateway runs in its own thread and loop)
            import asyncio
            loop = id(asyncio.get_running_loop())
            if loop not in clients:
                clients[loop] = httpx.AsyncClient(timeout=60, limits=httpx.Limits(max_connections=60,
                                                                                    max_keepalive_connections=30))
            return clients[loop]

        def db():
            return psycopg.connect(stack.dsn(), autocommit=True)

        def error(status: int, code: str, msg: str):
            return JSONResponse({'code': status, 'error_code': code, 'msg': msg}, status_code=status)

        from fastapi.responses import HTMLResponse, RedirectResponse
        from urllib.parse import urlencode, quote
        import html as html_mod
        import re as re_mod
        from db.smoke import second_step as two

        flows: dict = {}          # OAuth state -> {provider, redirect_to, at, nonce, code_challenge, method}
        idp_codes: dict = {}      # the fake providers' codes -> the person they speak for, their sign-in and nonce
        pkce_codes: dict = {}     # PKCE auth codes (Supabase's flow_state) -> {person, challenge, method, at}

        def iso(v):
            return v.isoformat() if v else None

        def factors_json(c, uid) -> list[dict]:
            return [{'id': str(i), 'friendly_name': n or '', 'factor_type': t, 'status': s,
                     'created_at': iso(ca), 'updated_at': iso(ua)}
                    for i, n, t, s, ca, ua in c.execute(
                        'select id, friendly_name, factor_type, status, created_at, updated_at from auth.mfa_factors '
                        'where user_id=%s order by created_at', (uid,)).fetchall()]

        def identities_json(c, uid) -> list[dict]:
            return [{'identity_id': str(i), 'id': pid, 'user_id': str(uid), 'identity_data': data or {}, 'provider': p,
                     'email': email, 'created_at': iso(ca), 'updated_at': iso(ua), 'last_sign_in_at': iso(last)}
                    for i, pid, data, p, email, ca, ua, last in c.execute(
                        'select id, provider_id, identity_data, provider, email, created_at, updated_at, last_sign_in_at '
                        'from auth.identities where user_id=%s order by created_at', (uid,)).fetchall()]

        def user_json(c, uid) -> dict:
            row = c.execute('select id,email,created_at,raw_user_meta_data,email_confirmed_at,last_sign_in_at,'
                            'raw_app_meta_data from auth.users where id=%s', (uid,)).fetchone()
            uid, email, created, meta, confirmed, last, app_meta = row
            identities = identities_json(c, uid)
            providers = [i['provider'] for i in identities] or ['email']
            return {'id': str(uid), 'aud': 'authenticated', 'role': 'authenticated', 'email': email,
                    'app_metadata': {'provider': (app_meta or {}).get('provider') or providers[0], 'providers': providers},
                    'user_metadata': meta or {},
                    'created_at': iso(created), 'updated_at': iso(created), 'email_confirmed_at': iso(confirmed),
                    'confirmed_at': iso(confirmed), 'last_sign_in_at': iso(last), 'identities': identities,
                    'factors': factors_json(c, uid)}

        def client_ip(request: Request) -> str:
            forwarded = (request.headers.get('x-forwarded-for') or '').split(',')[0].strip()
            return forwarded or (request.client.host if request.client else '127.0.0.1')

        def mint(c, uid, sid) -> dict:
            """The token pair of an existing session (its level and how it was proven)."""
            aal = c.execute('select aal from auth.sessions where id=%s', (sid,)).fetchone()[0] or 'aal1'
            amr = [{'method': m, 'timestamp': int(t.timestamp())} for m, t in c.execute(
                'select authentication_method, created_at from auth.mfa_amr_claims where session_id=%s '
                'order by created_at desc', (sid,)).fetchall()]
            refresh = secrets.token_urlsafe(24)
            c.execute('insert into auth.refresh_tokens(token,user_id,session_id) values (%s,%s,%s)', (refresh, str(uid), sid))
            user = user_json(c, uid)
            token = stack.sign({'sub': user['id'], 'role': 'authenticated', 'aud': 'authenticated',
                                'email': user['email'], 'session_id': sid, 'aal': aal, 'amr': amr,
                                'user_metadata': user['user_metadata'],
                                'is_anonymous': False}, hours=stack.access_minutes / 60)
            return {'access_token': token, 'token_type': 'bearer', 'expires_in': stack.access_minutes * 60,
                    'expires_at': int(time.time()) + stack.access_minutes * 60, 'refresh_token': refresh,
                    'user': user}

        def new_session(c, uid, request: Request | None = None, method: str = 'password'):
            if stack.token_hook:
                found = c.execute("select 1 from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
                                  "where n.nspname = 'kalmex_private' and p.proname = 'sign_in_token_hook'").fetchone()
                if found:
                    with c.transaction():
                        c.execute('set local role supabase_auth_admin')
                        out = c.execute('select kalmex_private.sign_in_token_hook(%s::jsonb)', (json.dumps(
                            {'user_id': str(uid), 'claims': {'sub': str(uid)}, 'authentication_method': method}),)
                                        ).fetchone()[0]
                    if isinstance(out, dict) and out.get('error'):
                        e = out['error']
                        code = int(e.get('http_code') or 400)
                        return error(code, 'over_request_rate_limit' if code == 429 else 'hook_error', e.get('message') or '')
            sid = str(uuid.uuid4())
            ua = (request.headers.get('user-agent') if request is not None else '') or ''
            ip = client_ip(request) if request is not None else '127.0.0.1'
            c.execute('insert into auth.sessions(id,user_id,not_after,user_agent,ip,aal) values (%s,%s,null,%s,%s,%s)',
                      (sid, uid, ua[:500], ip, 'aal1'))
            c.execute('insert into auth.mfa_amr_claims(session_id, authentication_method) values (%s,%s)', (sid, method))
            c.execute('update auth.users set last_sign_in_at=now() where id=%s', (uid,))
            return mint(c, uid, sid)

        def banned(c, uid) -> bool:
            return c.execute('select coalesce(banned_until > now(), false) from auth.users where id=%s', (uid,)).fetchone()[0]

        def mail(to: str, kind: str, token: str):
            token_hash = hashlib.sha256(token.encode()).hexdigest()
            link = f'{stack.url}/auth/v1/verify?type={kind}&token_hash={token_hash}'
            m = {'to': to.lower(), 'kind': kind, 'token_hash': token_hash, 'link': link, 'at': time.time()}
            stack.mailbox.append(m)
            (stack.mail_dir / f'{int(time.time() * 1000)}-{kind}-{uuid.uuid4().hex[:6]}.json').write_text(
                json.dumps(m), encoding='utf-8')
            return token_hash

        def one_time(c, uid, kind: str, email: str) -> str:
            token = secrets.token_urlsafe(24)
            c.execute('delete from auth.one_time_tokens where user_id=%s and token_type=%s', (uid, kind))
            token_hash = mail(email, kind, token)
            c.execute('insert into auth.one_time_tokens(user_id,token_type,token_hash,relates_to) '
                      'values (%s,%s,%s,%s)', (uid, kind, token_hash, email))
            return token_hash

        def claims_of(request: Request):
            raw = (request.headers.get('authorization') or '').split(None, 1)
            if len(raw) != 2:
                return None
            try:
                claims = stack.verify(raw[1])
            except Exception:
                return None
            if claims.get('role') != 'authenticated':
                return None
            with db() as c:
                alive = c.execute('select 1 from auth.sessions where id=%s and user_id=%s',
                                  (claims.get('session_id'), claims.get('sub'))).fetchone()
            return claims if alive else None

        def leaked(password: str):
            if stack.leaked_check and password.lower() in LEAKED_PASSWORDS:
                r = error(422, 'weak_password', 'Password is known to be weak and easy to guess, please choose a different one.')
                body = json.loads(r.body)
                body['weak_password'] = {'reasons': ['pwned']}
                return JSONResponse(body, status_code=422)
            return None

        def attempt_hook(c, event: dict):
            """Supabase Auth's password / MFA verification attempt hooks, as Supabase runs them."""
            if not stack.hooks:
                return None
            found = c.execute("select 1 from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
                              "where n.nspname = 'kalmex_private' and p.proname = 'sign_in_try_hook'").fetchone()
            if not found:
                return None
            with c.transaction():
                c.execute('set local role supabase_auth_admin')
                out = c.execute('select kalmex_private.sign_in_try_hook(%s::jsonb)', (json.dumps(event),)).fetchone()[0]
            if isinstance(out, dict) and out.get('error'):
                e = out['error']
                code = int(e.get('http_code') or 400)
                return error(code, 'over_request_rate_limit' if code == 429 else 'hook_error', e.get('message') or '')
            if isinstance(out, dict) and out.get('decision') == 'reject':
                return error(403, 'hook_rejected', out.get('message') or 'Sign-in refused')
            return None

        @app.get('/auth/v1/settings')
        async def settings():
            external = {'email': True, **{p: p in stack.providers for p in PROVIDERS}}
            return {'external': external, 'disable_signup': False, 'mailer_autoconfirm': stack.autoconfirm}

        @app.get('/auth/v1/.well-known/jwks.json')
        async def jwks():
            return {'keys': []}      # HS256 only: the shared secret is never published

        @app.post('/auth/v1/signup')
        async def signup(request: Request):
            body = await request.json()
            email, password = (body.get('email') or '').strip().lower(), body.get('password') or ''
            if '@' not in email:
                return error(400, 'validation_failed', 'Unable to validate email address: invalid format')
            if len(password) < 8:
                return error(422, 'weak_password', 'Password should be at least 8 characters.')
            bad = leaked(password)
            if bad:
                return bad
            with db() as c:
                if c.execute('select 1 from auth.users where email=%s', (email,)).fetchone():
                    return error(422, 'user_already_exists', 'User already registered')
                uid = str(uuid.uuid4())
                c.execute('insert into auth.users(id,email,encrypted_password,email_confirmed_at,raw_user_meta_data,'
                          'raw_app_meta_data) values (%s,%s,%s,%s,%s::jsonb,%s::jsonb)',
                          (uid, email, _pw_hash(password),
                           datetime.now(timezone.utc) if stack.autoconfirm else None,
                           json.dumps(body.get('data') or {}), json.dumps({'provider': 'email', 'providers': ['email']})))
                c.execute("insert into auth.identities(provider_id,user_id,identity_data,provider) values (%s,%s,%s::jsonb,'email')",
                          (uid, uid, json.dumps({'sub': uid, 'email': email, 'email_verified': stack.autoconfirm})))
                if stack.autoconfirm:
                    return new_session(c, uid, request)
                one_time(c, uid, 'signup', email)
                return user_json(c, uid)

        @app.post('/auth/v1/verify')
        async def verify(request: Request):
            body = await request.json()
            kind, token_hash = body.get('type'), body.get('token_hash') or ''
            if kind not in ('signup', 'email', 'recovery', 'magiclink'):
                return error(400, 'validation_failed', 'Verify requires a verification type')
            # type "email" opens a sign-up confirmation or an e-mail sign-in link (Supabase: both)
            wanted = ['recovery'] if kind == 'recovery' else ['magiclink'] if kind == 'magiclink' else ['signup', 'magiclink']
            with db() as c:
                row = c.execute('delete from auth.one_time_tokens where token_hash=%s and token_type = any(%s) '
                                "and created_at > now() - interval '1 day' returning user_id, token_type",
                                (token_hash, wanted)).fetchone()
                if not row:
                    return error(403, 'otp_expired', 'Email link is invalid or has expired')
                if banned(c, row[0]):
                    return error(403, 'user_banned', 'User is banned')
                if row[1] == 'magiclink':
                    return new_session(c, row[0], request, 'otp')
                c.execute('update auth.users set email_confirmed_at=coalesce(email_confirmed_at, now()) '
                          'where id=%s', (row[0],))
                return new_session(c, row[0], request, 'otp' if kind == 'recovery' else 'email/signup')

        @app.post('/auth/v1/token')
        async def token(request: Request):
            grant = request.query_params.get('grant_type')
            body = await request.json()
            with db() as c:
                if grant == 'password':
                    row = c.execute('select id,encrypted_password,email_confirmed_at from auth.users '
                                    'where email=%s', ((body.get('email') or '').strip().lower(),)).fetchone()
                    if not row:
                        return error(400, 'invalid_credentials', 'Invalid login credentials')
                    valid = _pw_ok(body.get('password') or '', row[1])
                    refused = attempt_hook(c, {'user_id': str(row[0]), 'valid': valid})
                    if refused is not None:
                        return refused
                    if not valid:
                        return error(400, 'invalid_credentials', 'Invalid login credentials')
                    if row[2] is None:
                        return error(400, 'email_not_confirmed', 'Email not confirmed')
                    if banned(c, row[0]):
                        return error(400, 'user_banned', 'User is banned')
                    return new_session(c, row[0], request)
                if grant == 'pkce':
                    # the second half of a PKCE sign-in: only the browser that started it holds the verifier
                    code = str(body.get('auth_code') or '')
                    flow = pkce_codes.get(code)
                    if not flow:
                        return error(404, 'flow_state_not_found', 'invalid flow state, no valid flow state found')
                    if time.time() - flow['at'] > 300:
                        return error(422, 'flow_state_expired', 'invalid flow state, flow state has expired')
                    verifier = str(body.get('code_verifier') or '')
                    if flow['method'] == 's256':
                        import base64
                        made = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
                    else:
                        made = verifier
                    if not verifier or not secrets.compare_digest(made, flow['challenge']):
                        return error(403, 'bad_code_verifier',
                                     'code challenge does not match previously saved code verifier')
                    pkce_codes.pop(code, None)                 # used once
                    return new_session(c, flow['person'], request, flow['method_used'])
                if grant == 'refresh_token':
                    # Supabase keeps the session when it refreshes: the same session id, a new refresh token
                    # a token used a moment ago is accepted again (its reuse interval, 10 s): two tabs may ask at once
                    row = c.execute('update auth.refresh_tokens set revoked=true, '
                                    'updated_at=case when revoked then updated_at else now() end where token=%s '
                                    "and (not revoked or updated_at > now() - interval '10 seconds') returning user_id, session_id",
                                    (body.get('refresh_token') or '',)).fetchone()
                    if not row or not c.execute('select 1 from auth.sessions where id=%s', (row[1],)).fetchone():
                        return error(400, 'refresh_token_not_found', 'Invalid Refresh Token: Refresh Token Not Found')
                    c.execute('update auth.sessions set refreshed_at=now() at time zone \'utc\', updated_at=now() '
                              'where id=%s', (row[1],))
                    return mint(c, row[0], str(row[1]))
            return error(400, 'unsupported_grant_type', 'unsupported grant type')

        @app.post('/auth/v1/otp')
        async def otp(request: Request):
            # an e-mail sign-in link (signInWithOtp, no new accounts here: create_user false); it never goes
            # through the password attempt hook, so a password lock does not stop it
            body = await request.json()
            email = (body.get('email') or '').strip().lower()
            if '@' not in email:
                return error(400, 'validation_failed', 'Unable to validate email address: invalid format')
            with db() as c:
                row = c.execute('select id, email_confirmed_at from auth.users where email=%s', (email,)).fetchone()
                if not row:      # Supabase with create_user false; the web app shows the same words either way
                    return error(422, 'otp_disabled', 'Signups not allowed for otp')
                if row[1] is not None:
                    one_time(c, row[0], 'magiclink', email)
            return {}

        @app.post('/auth/v1/recover')
        async def recover(request: Request):
            body = await request.json()
            email = (body.get('email') or '').strip().lower()
            with db() as c:
                row = c.execute('select id from auth.users where email=%s', (email,)).fetchone()
                if row:
                    one_time(c, row[0], 'recovery', email)
            return {}       # the same answer whether or not the address exists

        @app.get('/auth/v1/user')
        async def get_user(request: Request):
            claims = claims_of(request)
            if not claims:
                return error(403, 'session_not_found', 'Session from session_id claim in JWT does not exist')
            with db() as c:
                if not c.execute('select 1 from auth.users where id=%s', (claims['sub'],)).fetchone():
                    return error(404, 'user_not_found', 'User not found')
                return user_json(c, claims['sub'])

        @app.put('/auth/v1/user')
        async def update_user(request: Request):
            claims = claims_of(request)
            if not claims:
                return error(403, 'session_not_found', 'Session from session_id claim in JWT does not exist')
            body = await request.json()
            with db() as c:
                if body.get('password'):
                    if claims.get('aal') != 'aal2' and c.execute(
                        "select 1 from auth.mfa_factors where user_id=%s and status='verified'", (claims['sub'],)
                    ).fetchone():
                        return error(403, 'insufficient_aal', 'Verify a second factor before changing the password')
                    if len(body['password']) < 8:
                        return error(422, 'weak_password', 'Password should be at least 8 characters.')
                    bad = leaked(body['password'])
                    if bad:
                        return bad
                    c.execute('update auth.users set encrypted_password=%s, updated_at=now() where id=%s',
                              (_pw_hash(body['password']), claims['sub']))
                    # as the real service does (models/user.go UpdatePassword): every other session ends
                    c.execute('delete from auth.sessions where user_id=%s and id<>%s', (claims['sub'], claims['session_id']))
                if body.get('email'):      # as with confirmations off: the new address counts at once
                    address = body['email'].strip().lower()
                    if c.execute('select 1 from auth.users where email=%s and id<>%s', (address, claims['sub'])).fetchone():
                        return error(422, 'email_exists', 'A user with this email address has already been registered')
                    c.execute('update auth.users set email=%s, updated_at=now() where id=%s', (address, claims['sub']))
                    c.execute("update auth.identities set identity_data = identity_data || jsonb_build_object('email', %s::text) "
                              "where user_id=%s and provider='email'", (address, claims['sub']))
                return user_json(c, claims['sub'])

        @app.post('/auth/v1/logout')
        async def logout(request: Request):
            claims = claims_of(request)
            if not claims:
                return Response(status_code=204)
            scope = request.query_params.get('scope', 'global')
            with db() as c:
                if scope == 'local':
                    c.execute('delete from auth.sessions where id=%s', (claims['session_id'],))
                elif scope == 'others':
                    c.execute('delete from auth.sessions where user_id=%s and id<>%s',
                              (claims['sub'], claims['session_id']))
                else:
                    c.execute('delete from auth.sessions where user_id=%s', (claims['sub'],))
            return Response(status_code=204)

        # ---- two-step sign-in (Supabase Auth's MFA API)

        @app.post('/auth/v1/factors')
        async def enroll(request: Request):
            claims = claims_of(request)
            if not claims:
                return error(401, 'session_not_found', 'Session from session_id claim in JWT does not exist')
            body = await request.json()
            kind = body.get('factor_type')
            if kind not in ('totp', 'webauthn'):
                return error(422, 'mfa_factor_type_unsupported', 'factor_type must be totp or webauthn')
            name = str(body.get('friendly_name') or '').strip()
            uid = claims['sub']
            with db() as c:
                verified = c.execute("select count(*) from auth.mfa_factors where user_id=%s and status='verified'",
                                     (uid,)).fetchone()[0]
                if verified and claims.get('aal') != 'aal2':
                    return error(403, 'insufficient_aal', 'AAL2 required to enroll a new factor')
                if c.execute('select count(*) from auth.mfa_factors where user_id=%s', (uid,)).fetchone()[0] >= 10:
                    return error(422, 'too_many_enrolled_mfa_factors', 'Maximum number of verified factors reached')
                # an earlier attempt that was never finished gives way to this one
                c.execute("delete from auth.mfa_factors where user_id=%s and status='unverified' and friendly_name=%s",
                          (uid, name))
                if name and c.execute('select 1 from auth.mfa_factors where user_id=%s and friendly_name=%s',
                                      (uid, name)).fetchone():
                    return error(422, 'mfa_factor_name_conflict', 'A factor with the friendly name already exists')
                fid = str(uuid.uuid4())
                secret = two.new_totp_secret() if kind == 'totp' else None
                c.execute('insert into auth.mfa_factors(id,user_id,friendly_name,factor_type,status,secret) '
                          "values (%s,%s,%s,%s,'unverified',%s)", (fid, uid, name or None, kind, secret))
                out = {'id': fid, 'type': kind, 'friendly_name': name}
                if kind == 'totp':
                    issuer = str(body.get('issuer') or 'Kalmex')
                    uri = (f'otpauth://totp/{quote(issuer)}:{quote(claims.get("email") or "")}?secret={secret}'
                           f'&issuer={quote(issuer)}')
                    # Supabase sends a real QR code; the stand-in sends a small picture with the same address
                    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="180" height="180" viewBox="0 0 180 180">'
                           '<rect width="180" height="180" fill="white"/><text x="10" y="95" font-size="10">'
                           f'{html_mod.escape(secret[:16])}</text></svg>')
                    out['totp'] = {'qr_code': svg, 'secret': secret, 'uri': uri}
                return out

        @app.post('/auth/v1/factors/{factor_id}/challenge')
        async def challenge(factor_id: str, request: Request):
            claims = claims_of(request)
            if not claims:
                return error(401, 'session_not_found', 'Session from session_id claim in JWT does not exist')
            try:
                body = await request.json()
            except ValueError:
                body = {}
            with db() as c:
                row = c.execute('select factor_type, status, web_authn_credential from auth.mfa_factors '
                                'where id=%s and user_id=%s', (factor_id, claims['sub'])).fetchone()
                if not row:
                    return error(404, 'mfa_factor_not_found', 'Factor not found')
                kind, status, cred = row
                cid = str(uuid.uuid4())
                expires = int(time.time()) + 300
                if kind == 'totp':
                    c.execute('insert into auth.mfa_challenges(id,factor_id,created_at,ip_address) values (%s,%s,now(),%s)',
                              (cid, factor_id, client_ip(request)))
                    return {'id': cid, 'type': 'totp', 'expires_at': expires}
                wa = (body.get('webauthn') or {})
                # auth-js sends rpId and rpOrigins (the shape Supabase Auth reads); rp_id / rp_origins also work
                rp_id = str(wa.get('rpId') or wa.get('rp_id') or '')
                origins = [str(o) for o in (wa.get('rpOrigins') or wa.get('rp_origins') or [])]
                if not rp_id or not origins:
                    return error(422, 'validation_failed', 'rpId and rpOrigins are required for webauthn')
                nonce = two.b64u(secrets.token_bytes(32))
                session = {'challenge': nonce, 'rp_id': rp_id, 'rp_origins': origins}
                c.execute('insert into auth.mfa_challenges(id,factor_id,created_at,ip_address,web_authn_session_data) '
                          'values (%s,%s,now(),%s,%s::jsonb)', (cid, factor_id, client_ip(request), json.dumps(session)))
                if status == 'verified':
                    opts = two.request_options(nonce, rp_id, cred['id'])
                    return {'id': cid, 'type': 'webauthn', 'expires_at': expires,
                            'webauthn': {'type': 'request', 'credential_options': {'publicKey': opts}}}
                exclude = [r[0]['id'] for r in c.execute(
                    "select web_authn_credential from auth.mfa_factors where user_id=%s and factor_type='webauthn' "
                    "and status='verified'", (claims['sub'],)).fetchall() if r[0]]
                email = c.execute('select email from auth.users where id=%s', (claims['sub'],)).fetchone()[0]
                opts = two.creation_options(nonce, rp_id, claims['sub'], email or '', exclude)
                return {'id': cid, 'type': 'webauthn', 'expires_at': expires,
                        'webauthn': {'type': 'create', 'credential_options': {'publicKey': opts}}}

        @app.post('/auth/v1/factors/{factor_id}/verify')
        async def verify_factor(factor_id: str, request: Request):
            claims = claims_of(request)
            if not claims:
                return error(401, 'session_not_found', 'Session from session_id claim in JWT does not exist')
            body = await request.json()
            uid, sid = claims['sub'], claims['session_id']
            with db() as c:
                row = c.execute('select factor_type, status, secret, web_authn_credential from auth.mfa_factors '
                                'where id=%s and user_id=%s', (factor_id, uid)).fetchone()
                if not row:
                    return error(404, 'mfa_factor_not_found', 'Factor not found')
                kind, status, secret, cred = row
                ch = c.execute('select created_at, verified_at, web_authn_session_data, otp_code from auth.mfa_challenges '
                               'where id=%s and factor_id=%s', (body.get('challenge_id'), factor_id)).fetchone()
                if not ch or ch[1] is not None:
                    return error(404, 'mfa_challenge_not_found', 'Challenge not found')
                if ch[0] < datetime.now(timezone.utc) - timedelta(minutes=5):
                    return error(422, 'mfa_challenge_expired', 'MFA challenge has expired, verify against another challenge')
                problem, stored = None, None
                if kind == 'totp':
                    # one step of clock drift either way, as Supabase Auth allows
                    if two.totp_step(secret, str(body.get('code') or '')) is None:
                        problem = 'Invalid TOTP code entered'
                else:
                    wa = body.get('webauthn') or {}
                    session = ch[2] or {}
                    try:
                        if status == 'verified':
                            count_ = two.verify_assertion(wa.get('credential_response') or {}, cred, session['challenge'],
                                                          session['rp_id'], session['rp_origins'])
                            stored = {**cred, 'sign_count': count_}
                        else:
                            stored = two.verify_registration(wa.get('credential_response') or {}, session['challenge'],
                                                             session['rp_id'], session['rp_origins'])
                    except (two.WebAuthnError, KeyError, ValueError, TypeError) as exc:
                        problem = f'WebAuthn verification failed: {exc}'
                refused = attempt_hook(c, {'factor_id': factor_id, 'factor_type': kind, 'user_id': uid,
                                           'valid': problem is None})
                if refused is not None:
                    return refused
                if problem:
                    return error(422, 'mfa_verification_failed', problem)
                c.execute('update auth.mfa_challenges set verified_at=now() where id=%s', (body.get('challenge_id'),))
                if stored is not None:
                    c.execute('update auth.mfa_factors set web_authn_credential=%s::jsonb, web_authn_aaguid=%s where id=%s',
                              (json.dumps(stored), str(uuid.UUID(stored['aaguid'])) if stored.get('aaguid') else None,
                               factor_id))
                c.execute("update auth.mfa_factors set status='verified', updated_at=now() where id=%s", (factor_id,))
                # the same session, now with its second step (Supabase upgrades the session it was asked from)
                c.execute("update auth.sessions set aal='aal2', factor_id=%s, updated_at=now() where id=%s", (factor_id, sid))
                c.execute('insert into auth.mfa_amr_claims(session_id, authentication_method) values (%s,%s) '
                          'on conflict (session_id, authentication_method) do update set updated_at = now()',
                          (sid, 'totp' if kind == 'totp' else 'webauthn'))
                return mint(c, uid, sid)

        @app.delete('/auth/v1/factors/{factor_id}')
        async def unenroll(factor_id: str, request: Request):
            claims = claims_of(request)
            if not claims:
                return error(401, 'session_not_found', 'Session from session_id claim in JWT does not exist')
            with db() as c:
                row = c.execute('select status from auth.mfa_factors where id=%s and user_id=%s',
                                (factor_id, claims['sub'])).fetchone()
                if not row:
                    return error(404, 'mfa_factor_not_found', 'Factor not found')
                if row[0] == 'verified' and claims.get('aal') != 'aal2':
                    return error(403, 'insufficient_aal', 'AAL2 required to unenroll verified factor')
                c.execute('delete from auth.mfa_factors where id=%s', (factor_id,))
            return {'id': factor_id}

        # ---- Google and Apple sign-in, against a local fake provider

        def allowed_redirect(target: str) -> str:
            site = os.getenv('KALMEX_STACK_SITE_URL', '')
            if target and re_mod.match(stack.redirect_pattern, target):
                return target
            return site or 'http://127.0.0.1:5173'

        @app.get('/auth/v1/authorize')
        async def authorize(request: Request):
            provider = request.query_params.get('provider', '')
            if provider not in stack.providers:
                return error(400, 'validation_failed', 'Unsupported provider: provider is not enabled')
            state = secrets.token_urlsafe(24)
            challenge = request.query_params.get('code_challenge', '')
            method = (request.query_params.get('code_challenge_method') or 's256').lower()
            if challenge and method not in ('s256', 'plain'):
                return error(400, 'validation_failed', 'code challenge method not supported')
            # the nonce goes to the provider and must come back inside its ID token: a token or code made
            # for another sign-in (another nonce) is refused at the callback
            nonce = secrets.token_urlsafe(16)
            flows[state] = {'provider': provider, 'at': time.time(), 'nonce': nonce,
                            'code_challenge': challenge, 'method': method,
                            'redirect_to': allowed_redirect(request.query_params.get('redirect_to', ''))}
            q = {'client_id': f'kalmex-local-{provider}', 'redirect_uri': f'{stack.url}/auth/v1/callback',
                 'response_type': 'code', 'scope': 'openid email profile' if provider == 'google' else 'name email',
                 'state': state, 'nonce': nonce}
            if provider == 'apple':
                q['response_mode'] = 'form_post'
            return RedirectResponse(f'{stack.url}/fake-idp/{provider}/authorize?{urlencode(q)}', status_code=302)

        @app.get('/fake-idp/{provider}/authorize')
        async def idp_page(provider: str, request: Request):
            if provider not in stack.providers:
                return HTMLResponse('unknown provider', status_code=404)
            name = {'google': 'Google', 'apple': 'Apple'}[provider]
            state = html_mod.escape(request.query_params.get('state', ''))
            nonce = html_mod.escape(request.query_params.get('nonce', ''))
            return HTMLResponse(f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{name} (local test provider)</title></head>
<body><main><h1>Sign in with {name}</h1><p>A local stand-in for {name}, used by the tests only.</p>
<form method="post" action="/fake-idp/{provider}/approve">
<input type="hidden" name="state" value="{state}">
<input type="hidden" name="nonce" value="{nonce}">
<label>Email <input name="email" type="email" required></label>
<label>Name <input name="name" type="text"></label>
<label><input name="email_verified" type="checkbox" value="true" checked> Email verified</label>
<button type="submit" name="decision" value="allow">Continue</button>
<button type="submit" name="decision" value="deny">Cancel</button>
</form></main></body></html>""")

        @app.post('/fake-idp/{provider}/approve')
        async def idp_approve(provider: str, request: Request):
            form = dict((await request.form()).items())
            state = form.get('state', '')
            callback = f'{stack.url}/auth/v1/callback'
            if form.get('decision') == 'deny':
                params = {'error': 'access_denied', 'error_description': 'The person cancelled', 'state': state}
            else:
                email = str(form.get('email') or '').strip().lower()
                sub = hashlib.sha256(f'{provider}:{email}'.encode()).hexdigest()[:21]
                code = secrets.token_urlsafe(24)
                # the code is the provider's answer to this one sign-in: its state, and the nonce it puts in
                # the ID token
                idp_codes[code] = {'provider': provider, 'sub': sub, 'email': email, 'name': str(form.get('name') or ''),
                                   'email_verified': form.get('email_verified') == 'true', 'at': time.time(),
                                   'state': state, 'nonce': str(form.get('nonce') or '')}
                params = {'code': code, 'state': state}
            if provider == 'apple':      # Apple answers with a form that posts itself (response_mode=form_post)
                fields = ''.join(f'<input type="hidden" name="{html_mod.escape(k)}" value="{html_mod.escape(v)}">'
                                 for k, v in params.items())
                return HTMLResponse(f'<!doctype html><html><body><form id="f" method="post" action="{callback}">{fields}'
                                    '</form><script>document.getElementById("f").submit()</script></body></html>')
            return RedirectResponse(f'{callback}?{urlencode(params)}', status_code=302)

        @app.api_route('/auth/v1/callback', methods=['GET', 'POST'])
        async def oauth_callback(request: Request):
            params = dict(request.query_params)
            if request.method == 'POST':
                params.update(dict((await request.form()).items()))
            flow = flows.pop(params.get('state', ''), None)
            if not flow or time.time() - flow['at'] > 600:
                return error(400, 'bad_oauth_state', 'OAuth state is missing or has expired')
            back = flow['redirect_to']
            pkce = bool(flow.get('code_challenge'))

            def fail(code: str, text: str):
                # Supabase answers a PKCE sign-in in the query (?error=...), the older implicit one in the fragment
                return RedirectResponse(back + ('?' if pkce else '#') + urlencode(
                    {'error': code, 'error_code': code, 'error_description': text}), status_code=302)
            if params.get('error'):
                return fail(params['error'], params.get('error_description') or 'Sign-in was cancelled')
            who = idp_codes.pop(params.get('code', ''), None)
            # a provider code answers one sign-in: not another person's sign-in, nor another provider's
            if not who or who['provider'] != flow['provider'] or who['state'] != params.get('state'):
                return fail('server_error', 'Unable to exchange external code')
            if not who['nonce'] or not secrets.compare_digest(who['nonce'], flow['nonce']):
                return fail('server_error', 'Nonces mismatch')
            provider, email = who['provider'], who['email']
            data = {'sub': who['sub'], 'email': email, 'email_verified': who['email_verified'],
                    'name': who['name'], 'full_name': who['name'], 'iss': f'https://{provider}.local-test',
                    'provider_id': who['sub']}
            with db() as c:
                found = c.execute('select user_id from auth.identities where provider=%s and provider_id=%s',
                                  (provider, who['sub'])).fetchone()
                if found:
                    uid = str(found[0])
                    c.execute('update auth.identities set last_sign_in_at=now(), identity_data=%s::jsonb where provider=%s '
                              'and provider_id=%s', (json.dumps(data), provider, who['sub']))
                else:
                    known = c.execute('select id, email_confirmed_at from auth.users where lower(email)=%s',
                                      (email,)).fetchone() if email else None
                    if known and not who['email_verified']:
                        return fail('server_error', 'Unverified email with ' + provider)
                    if known:
                        # automatic linking: the same verified address is the same person. An address that was
                        # never confirmed gets its password removed, so whoever set it cannot sign in with it.
                        uid = str(known[0])
                        if known[1] is None:
                            c.execute('update auth.users set email_confirmed_at=now(), encrypted_password=null '
                                      'where id=%s', (uid,))
                    else:
                        uid = str(uuid.uuid4())
                        c.execute('insert into auth.users(id,email,email_confirmed_at,raw_user_meta_data,raw_app_meta_data) '
                                  'values (%s,%s,%s,%s::jsonb,%s::jsonb)',
                                  (uid, email or None, datetime.now(timezone.utc) if who['email_verified'] else None,
                                   json.dumps({k: v for k, v in data.items() if k != 'iss'}),
                                   json.dumps({'provider': provider, 'providers': [provider]})))
                    c.execute('insert into auth.identities(provider_id,user_id,identity_data,provider,last_sign_in_at) '
                              'values (%s,%s,%s::jsonb,%s,now())', (who['sub'], uid, json.dumps(data), provider))
                if pkce:
                    # PKCE: no tokens in the address, only a short-lived code that the starting browser trades,
                    # with the verifier only it holds, at /token?grant_type=pkce
                    auth_code = str(uuid.uuid4())
                    pkce_codes[auth_code] = {'person': uid, 'challenge': flow['code_challenge'],
                                             'method': flow['method'], 'at': time.time(), 'method_used': 'oauth'}
                    return RedirectResponse(f'{back}?{urlencode({"code": auth_code})}', status_code=302)
                s = new_session(c, uid, request, 'oauth')
            fragment = urlencode({'access_token': s['access_token'], 'expires_at': s['expires_at'],
                                  'expires_in': s['expires_in'], 'provider_token': f'local-{provider}-token',
                                  'refresh_token': s['refresh_token'], 'token_type': 'bearer'})
            return RedirectResponse(f'{back}#{fragment}', status_code=302)

        @app.api_route('/rest/v1/{path:path}', methods=['GET', 'POST', 'PATCH', 'PUT', 'DELETE', 'HEAD'])
        async def rest_proxy(path: str, request: Request):
            keep = {k: v for k, v in request.headers.items()
                    if k.lower() in ('authorization', 'prefer', 'content-type', 'accept', 'range', 'range-unit',
                                     'accept-profile', 'content-profile', 'x-kalmex-workspace')}
            if 'authorization' not in {k.lower() for k in keep} and request.headers.get('apikey'):
                keep['Authorization'] = 'Bearer ' + request.headers['apikey']
            r = await rest_client().request(request.method, f'{rest}/{path}', params=list(request.query_params.multi_items()),
                                            content=await request.body(), headers=keep)
            out = {k: v for k, v in r.headers.items()
                   if k.lower() in ('content-type', 'content-range', 'location', 'preference-applied')}
            return Response(r.content, status_code=r.status_code, headers=out)

        # ---- the Storage API (upload, download, list, move, remove), authorised like Supabase Storage:
        # every object operation is SQL on storage.objects run as the caller (role, claims and the
        # X-Kalmex-Workspace header), so the storage row rules decide; the service key passes them.
        # File bodies live in memory here; the rows are the real ones.
        bodies: dict = {}

        def storage_error(status: str, error: str, message: str):
            return JSONResponse({'statusCode': status, 'error': error, 'message': message}, status_code=400)

        def as_caller(request: Request, work):
            raw = (request.headers.get('authorization') or '').split(None, 1)
            token = raw[1] if len(raw) == 2 else request.headers.get('apikey', '')
            try:
                claims = stack.verify(token)
            except Exception:
                return storage_error('403', 'Unauthorized', 'Invalid JWT')
            role = claims.get('role')
            if role not in ('anon', 'authenticated', 'service_role'):
                return storage_error('403', 'Unauthorized', 'Invalid JWT')
            headers = {k.lower(): v for k, v in request.headers.items() if k.lower() == 'x-kalmex-workspace'}
            try:
                with db() as c, c.transaction():
                    c.execute(f'set local role {role}')
                    c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(claims),))
                    c.execute("select set_config('request.headers', %s, true)", (json.dumps(headers),))
                    return work(c, claims)
            except psycopg.errors.InsufficientPrivilege as exc:
                return storage_error('403', 'Unauthorized', str(exc).split('\n')[0])
            except psycopg.errors.UniqueViolation:
                return storage_error('409', 'Duplicate', 'The resource already exists')

        @app.post('/storage/v1/object/list/{bucket}')
        async def storage_list(bucket: str, request: Request):
            body = await request.json()
            prefix = (body.get('prefix') or '').strip('/')

            def work(c, claims):
                rows = c.execute("select id, name, metadata, created_at, updated_at from storage.objects "
                                 "where bucket_id = %s and (%s = '' or name like %s) order by name limit %s offset %s",
                                 (bucket, prefix, prefix + '/%', int(body.get('limit') or 100),
                                  int(body.get('offset') or 0))).fetchall()
                return JSONResponse([{'id': str(i), 'name': n[len(prefix) + 1:] if prefix else n, 'metadata': m,
                                      'created_at': ca.isoformat() if ca else None,
                                      'updated_at': ua.isoformat() if ua else None} for i, n, m, ca, ua in rows])
            return await asyncio.to_thread(as_caller, request, work)

        @app.post('/storage/v1/object/move')
        async def storage_move(request: Request):
            body = await request.json()
            bucket, src, dst = body.get('bucketId'), body.get('sourceKey'), body.get('destinationKey')

            def work(c, claims):
                moved = c.execute('update storage.objects set name = %s, updated_at = now() '
                                  'where bucket_id = %s and name = %s returning name', (dst, bucket, src)).fetchone()
                if not moved:
                    return storage_error('404', 'not_found', 'Object not found')
                bodies[(bucket, dst)] = bodies.pop((bucket, src), b'')
                return JSONResponse({'message': 'Successfully moved'})
            return await asyncio.to_thread(as_caller, request, work)

        @app.delete('/storage/v1/object/{bucket}')
        async def storage_remove(bucket: str, request: Request):
            body = await request.json()
            names = [str(x) for x in body.get('prefixes') or []]

            def work(c, claims):
                gone = [r[0] for r in c.execute('delete from storage.objects where bucket_id = %s and name = any(%s) '
                                                'returning name', (bucket, names)).fetchall()]
                for n in gone:
                    bodies.pop((bucket, n), None)
                return JSONResponse([{'name': n, 'bucket_id': bucket} for n in gone])
            return await asyncio.to_thread(as_caller, request, work)

        @app.api_route('/storage/v1/object/authenticated/{bucket}/{name:path}', methods=['GET'])
        @app.api_route('/storage/v1/object/{bucket}/{name:path}', methods=['GET', 'POST', 'PUT'])
        async def storage_object(bucket: str, name: str, request: Request):
            mime = request.headers.get('content-type', '')
            if mime.startswith('multipart/form-data'):
                # the Supabase client (storage3) sends the file as the form part "file" with its own type, as
                # Supabase Storage reads it (S87 - SECURITY-LAND: the app's real upload path, not only raw bodies)
                part = (await request.form()).get('file')
                data, mime = (await part.read(), part.content_type or '') if part is not None else (b'', '')
            else:
                data = await request.body()
            upsert = (request.headers.get('x-upsert') or '').lower() == 'true' or request.method == 'PUT'

            def work(c, claims):
                if request.method == 'GET':
                    found = c.execute('select 1 from storage.objects where bucket_id = %s and name = %s',
                                      (bucket, name)).fetchone()
                    if not found:
                        return storage_error('404', 'not_found', 'Object not found')
                    return Response(bodies.get((bucket, name), b''), media_type='application/octet-stream')
                with db() as storage_catalog:
                    limits = storage_catalog.execute(
                        'select file_size_limit, allowed_mime_types from storage.buckets where id = %s',
                        (bucket,)).fetchone()
                if limits:
                    max_size, allowed_types = limits
                    if max_size is not None and len(data) > max_size:
                        return storage_error('413', 'too_large', 'File exceeds the bucket size limit')
                    if allowed_types is not None and mime.split(';', 1)[0] not in allowed_types:
                        return storage_error('415', 'wrong_type', 'File type is outside bucket limits')
                meta = json.dumps({'size': len(data), 'mimetype': mime})
                if upsert:
                    row = c.execute('insert into storage.objects (bucket_id, name, owner, metadata) values (%s, %s, %s, %s) '
                                    'on conflict (bucket_id, name) do update set metadata = excluded.metadata, '
                                    'updated_at = now() returning id', (bucket, name, claims.get('sub'), meta)).fetchone()
                else:
                    row = c.execute('insert into storage.objects (bucket_id, name, owner, metadata) values (%s, %s, %s, %s) '
                                    'returning id', (bucket, name, claims.get('sub'), meta)).fetchone()
                bodies[(bucket, name)] = data
                return JSONResponse({'Key': f'{bucket}/{name}', 'Id': str(row[0])})
            return await asyncio.to_thread(as_caller, request, work)

        @app.api_route('/storage/v1/{path:path}', methods=['GET', 'POST', 'PUT', 'DELETE'])
        async def storage(path: str):
            return JSONResponse({'error': 'this storage call is not part of the local stack'}, status_code=501)

        return app

    def start_gateway(self):
        import uvicorn
        # an idle line is kept longer than the clients keep it (5 s): with the same second at both ends a write now and then met one that was just closed
        config = uvicorn.Config(self.app(), host='127.0.0.1', port=self.gateway_port, log_level='warning', timeout_keep_alive=30)
        self.server = uvicorn.Server(config)
        threading.Thread(target=self.server.run, daemon=True).start()
        _wait_port(self.gateway_port, 30)

    def stop(self):
        if self.server:
            self.server.should_exit = True
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            try:
                self.proc.wait(10)
            except Exception:
                pass
        time.sleep(0.5)
        shutil.rmtree(self.dir, ignore_errors=True)
