"""Security mail that holds nothing up, the undo link that puts an address back, and one account per self-hosted install.

Against the migration-built database, the real backend and the sign-in stand-in. The worker's part is run by hand
(account_helpers.worker_sends), so each test says when a mail leaves.
"""
import importlib.util
import logging
import socket
import threading
import time
import uuid
from pathlib import Path

import psycopg
import pytest

from db.tests import account_helpers as h
from db.tests.appstack import PASSWORD

ROOT = Path(__file__).resolve().parents[2]


def key():
    return 'k' + uuid.uuid4().hex * 2


def post(s, path, token=None, **kw):
    return s.call('POST', path, token, **kw)


def sql(s, text, *args):
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        cur = c.execute(text, args)
        return cur.fetchall() if cur.description else None


def waiting(s, person):
    return sql(s, 'select kind, sent_to, tries from kalmex_private.account_mails where person_id = %s order by created_at, kind', person.user_id)


def fresh():
    return f'm-{uuid.uuid4().hex[:10]}@example.com'


def change_address(s, person, address):
    r = h.auth(s, 'user', {'email': address}, token=person.token, method='PUT')
    assert r.status_code == 200, r.text


def resets(s, address):
    return [m for m in s.stack.mailbox if m['to'] == address and m['kind'] == 'recovery']


def late_round():
    """The worker's round once the settle time of every sign-in is over."""
    from services import account_security
    from services.supabase_client import service_scope
    with service_scope('job:sign_in_alerts'):
        account_security.check_unclaimed_once(settle_seconds=0)
    h.worker_sends()


def own_call(s, person, name, **body):
    """A database function called with the person's own token, past the backend."""
    return s.rpc(name, person, **body)


def alerts(s, person):
    return h.backend_mails(s, person.email, 'sign-in-alert')


@pytest.fixture
def account(app_stack):
    """A person with one known device and a business."""
    s = app_stack
    owner, ws = s.owner_with_workspace('Mail and undo')
    assert post(s, '/account/devices', owner.token, json={'key': key()}).json()['first'] is True
    h.worker_sends()
    time.sleep(0.05)
    return s, owner, ws


@pytest.fixture
def silent_mail_server(monkeypatch):
    """A mail server that takes the connection and never says a word."""
    server = socket.create_server(('127.0.0.1', 0))
    monkeypatch.delenv('KALMEX_MAIL_CAPTURE_DIR')
    monkeypatch.setenv('KALMEX_SMTP_HOST', '127.0.0.1')
    monkeypatch.setenv('KALMEX_SMTP_PORT', str(server.getsockname()[1]))
    from services import mailer
    monkeypatch.setattr(mailer, 'TIMEOUT', 2)
    yield
    server.close()


# ------------------------------------------------------------------ no request waits for a mail

def test_requests_answer_at_once_while_the_mail_server_never_answers(account, silent_mail_server, monkeypatch, caplog):
    s, owner, ws = account
    secret, factor = h.enroll_totp(s, owner)
    codes = post(s, '/account/two-step/recovery-codes', owner.token).json()['codes']
    other = h.log_in(s, owner.email, ua=h.FIREFOX_MAC)
    h.confirm_totp(s, other, factor, secret)

    def timed(path, token=None, **kw):
        t0 = time.perf_counter()
        r = post(s, path, token, **kw)
        return r, time.perf_counter() - t0
    device, t_device = timed('/account/devices', other.token, json={'key': key()})
    recover, t_recover = timed('/account/two-step/recover', other.token, json={'code': codes[0]})
    assert device.json()['alerted'] is True and recover.status_code == 200, (device.text, recover.text)
    assert [k for k, _, _ in waiting(s, owner)] == ['recovery_code', 'two-step-removed']

    # the worker finds the new device and meets the silent server: nothing is lost, the next try is set, no address in the log
    with caplog.at_level(logging.DEBUG):
        assert h.worker_sends() == 0
    assert sorted((k, n) for k, _, n in waiting(s, owner)) == [('new_device', 1), ('recovery_code', 1), ('two-step-removed', 1)]
    assert 'sign-in-alert:new_device' in caplog.text and 'a two-step-removed e-mail was not sent' in caplog.text and owner.email not in caplog.text
    assert h.worker_sends() == 0 and {n for _, _, n in waiting(s, owner)} == {1}, 'a mail came back before its pause was over'
    first_link = sql(s, "select code_hash from kalmex_private.account_alerts where person_id = %s and kind = 'new_device'", owner.user_id)

    # the server is back: every mail goes out once, with the link of the first try
    monkeypatch.setenv('KALMEX_MAIL_CAPTURE_DIR', s.stack.backend_env()['KALMEX_MAIL_CAPTURE_DIR'])
    sql(s, 'update kalmex_private.account_mails set next_at = now() where person_id = %s', owner.user_id)
    assert h.worker_sends() == 3 and waiting(s, owner) == []
    assert sql(s, "select code_hash from kalmex_private.account_alerts where person_id = %s and kind = 'new_device'", owner.user_id) == first_link
    monkeypatch.delenv('KALMEX_MAIL_CAPTURE_DIR')
    alert = h.backend_mails(s, owner.email, 'sign-in-alert:new_device')[-1]
    pressed, t_pressed = timed('/account/not-me', json={'code': h.not_me_code(alert)})
    assert pressed.status_code == 200, pressed.text
    print(f'\nseconds: devices {t_device:.2f}, recover {t_recover:.2f}, not-me {t_pressed:.2f}')
    assert max(t_device, t_recover, t_pressed) < 1


def test_a_mail_that_never_gets_through_is_given_up_after_five_tries(account, silent_mail_server, monkeypatch, caplog):
    s, owner, ws = account
    from services import mailer
    monkeypatch.setattr(mailer, 'TIMEOUT', 0.2)
    other = h.log_in(s, owner.email, ua=h.FIREFOX_MAC)
    post(s, '/account/devices', other.token, json={'key': key()})
    for n in range(1, 6):
        h.worker_sends()
        assert [t for _, _, t in waiting(s, owner)] == ([n] if n < 5 else [])
        sql(s, 'update kalmex_private.account_mails set next_at = now() where person_id = %s', owner.user_id)
    assert waiting(s, owner) == [] and 'given up after 5 tries' in caplog.text and owner.email not in caplog.text


# ------------------------------------------------------------------ who may say that an alert was sent: the worker alone

@pytest.mark.parametrize('silencing', ['nothing', 'names a device', 'queues the alert itself', 'marks the limit', 'names it twice'])
def test_a_stolen_password_cannot_silence_its_own_alert(account, silencing):
    s, owner, ws = account
    from services import account_security as sec
    thief = h.log_in(s, owner.email, ua='curl/8')
    if silencing != 'nothing':
        r = own_call(s, thief, 'kalmex_register_device', p_key_hash='a' * 64, p_label='x', p_country='IL')
        assert r.status_code == 200, r.text
    if silencing == 'names it twice':
        assert own_call(s, thief, 'kalmex_register_device', p_key_hash='a' * 64, p_label='x', p_country='IL').json()['known'] is False
    if silencing == 'queues the alert itself':
        assert own_call(s, thief, 'kalmex_queue_recovery_alert', p_country='IL', p_user_agent='x').json() is False
        assert own_call(s, thief, 'kalmex_queue_sign_in_alert', p_sign_in=thief.claims['session_id'], p_country='IL',
                        p_alert=False).status_code in (401, 403)
    if silencing == 'marks the limit':
        for ip in sql(s, 'select host(ip) from auth.sessions where user_id = %s', owner.user_id):
            for client in ('device:' + 'a' * 64, 'ua:curl/8'):
                assert own_call(s, thief, 'kalmex_alert_throttle_take',
                                **sec.throttle_params(owner.user_id, client, ip[0])).status_code in (401, 403)
    late_round()
    late_round()
    mail, = alerts(s, owner)
    assert 'curl/8' in mail['text'] and 'Israel' not in mail['text']


def test_a_device_nobody_was_told_about_never_becomes_known(account):
    """Named by the thief's own call, signed out before the worker looks, back through the app with the same device."""
    s, owner, ws = account
    from services import account_security as sec
    k = key()
    thief = h.log_in(s, owner.email, ua='curl/8')
    own_call(s, thief, 'kalmex_register_device', p_key_hash=sec.device_key_hash(owner.user_id, k), p_label='x', p_country=None)
    s.auth('logout', token=thief.token, params={'scope': 'local'})
    late_round()
    assert alerts(s, owner) == []
    back = h.log_in(s, owner.email, ua=h.FIREFOX_MAC)
    assert post(s, '/account/devices', back.token, json={'key': k}).json() == {'known': False, 'first': False, 'alerted': True}
    late_round()
    assert len(alerts(s, owner)) == 1


def test_a_normal_sign_in_on_a_new_device_gives_exactly_one_mail(account):
    s, owner, ws = account
    k = key()
    for known in (False, True):
        person = h.log_in(s, owner.email, ua=h.FIREFOX_MAC)
        assert post(s, '/account/devices', person.token, json={'key': k}).json()['known'] is known
        late_round()
        late_round()
        mail, = alerts(s, owner)
        assert mail['kind'] == 'sign-in-alert:new_device' and 'Firefox on macOS' in mail['text']


# ------------------------------------------------------------------ the undo link

@pytest.mark.parametrize('pressed', ['the alert of the sign-in', 'the changed-address notice'])
def test_the_old_address_comes_back_and_the_new_one_gets_nothing(account, pressed):
    s, owner, ws = account
    mine, theirs = owner.email, fresh()
    intruder = h.log_in(s, mine, ua=h.FIREFOX_MAC)
    change_address(s, intruder, theirs)
    # an open reset link to the new address: it must not outlive the undo
    h.auth(s, 'recover', {'email': theirs})
    stolen = resets(s, theirs)[-1]['token_hash']
    assert post(s, '/account/devices', intruder.token, json={'key': key()}).json()['alerted'] is True
    h.worker_sends()
    alert, = h.backend_mails(s, mine, 'sign-in-alert:new_device')
    notice, = h.backend_mails(s, mine, 'email-changed')
    assert mine in notice['text'] and theirs in notice['text'] and h.backend_mails(s, theirs) == []

    mail = alert if pressed.startswith('the alert') else notice
    r = post(s, '/account/not-me', json={'code': h.not_me_code(mail)})
    assert r.status_code == 200 and r.json()['address'] == 'restored' and r.json()['reset_email'] is True, r.text
    before = len(resets(s, theirs))
    h.worker_sends()
    assert len(resets(s, mine)) == 1 and len(resets(s, theirs)) == before and h.backend_mails(s, theirs) == []
    assert sql(s, 'select email from auth.users where id = %s', owner.user_id) == [(mine,)]
    assert sql(s, "select email from auth.identities where user_id = %s and provider = 'email'", owner.user_id) == [(mine,)]
    # the intruder is out by every door
    assert s.call('GET', '/account/sign-ins', intruder.token).status_code == 401
    assert h.auth(s, 'verify', {'type': 'recovery', 'token_hash': stolen}).status_code == 403
    for address in (mine, theirs):
        assert h.auth(s, 'token', {'email': address, 'password': PASSWORD}, params={'grant_type': 'password'}).status_code == 400
    # and the owner is in again through the reset mail
    assert h.auth(s, 'verify', {'type': 'recovery', 'token_hash': resets(s, mine)[-1]['token_hash']}).status_code == 200


def test_the_late_alert_goes_to_the_address_of_that_sign_in(account):
    s, owner, ws = account
    mine, theirs = owner.email, fresh()
    thief = h.log_in(s, mine, ua='curl/8.4.0')          # no app, so only the worker's round finds it
    change_address(s, thief, theirs)
    late_round()
    assert len(h.backend_mails(s, mine, 'sign-in-alert:no_app')) == 1 and h.backend_mails(s, theirs) == []


def test_an_address_another_account_uses_by_now_closes_the_account_and_mails_nobody(account):
    s, owner, ws = account
    mine, theirs = owner.email, fresh()
    intruder = h.log_in(s, mine, ua=h.FIREFOX_MAC)
    change_address(s, intruder, theirs)
    h.worker_sends()
    s.sign_up(mine)                                     # somebody confirmed the free address
    code = h.not_me_code(h.backend_mails(s, mine, 'email-changed')[-1])
    r = post(s, '/account/not-me', json={'code': code})
    assert r.status_code == 200 and r.json()['address'] == 'taken' and r.json()['reset_email'] is False, r.text
    h.worker_sends()
    assert resets(s, mine) == [] and resets(s, theirs) == [] and waiting(s, owner) == []
    assert s.call('GET', '/account/sign-ins', intruder.token).status_code == 401
    # the address on the account is the intruder's: asking for a reset with it opens nothing
    h.auth(s, 'recover', {'email': theirs})
    opened = h.auth(s, 'verify', {'type': 'recovery', 'token_hash': resets(s, theirs)[-1]['token_hash']})
    assert opened.status_code == 403 and opened.json().get('error_code', opened.json().get('code')) == 'user_banned', opened.text


def test_an_unconfirmed_sign_up_cannot_hold_the_address(account):
    s, owner, ws = account
    mine = owner.email
    change_address(s, h.log_in(s, mine, ua=h.FIREFOX_MAC), fresh())
    sql(s, 'insert into auth.users (email, encrypted_password) values (%s, %s)', mine, 'x')
    h.worker_sends()
    r = post(s, '/account/not-me', json={'code': h.not_me_code(h.backend_mails(s, mine, 'email-changed')[-1])})
    assert r.json()['address'] == 'restored', r.text


def test_an_intruder_cannot_undo_the_undoing(account):
    s, owner, ws = account
    mine, theirs = owner.email, fresh()
    change_address(s, h.log_in(s, mine, ua=h.FIREFOX_MAC), theirs)
    late = h.log_in(s, theirs, ua=h.SAFARI_IPHONE)       # signs in again under the new address: that alert is theirs
    post(s, '/account/devices', late.token, json={'key': key()})
    change_address(s, owner, mine)                       # the owner, still signed in, puts it right by hand
    h.worker_sends()
    told, = h.backend_mails(s, theirs, 'email-changed')
    assert '#alert=' not in told['text'], 'the intruder was handed an undo link'
    r = post(s, '/account/not-me', json={'code': h.not_me_code(h.backend_mails(s, theirs, 'sign-in-alert')[-1])})
    assert r.json()['address'] == 'unchanged', r.text
    h.worker_sends()
    assert sql(s, 'select email from auth.users where id = %s', owner.user_id) == [(mine,)]
    assert len(resets(s, mine)) == 1 and resets(s, theirs) == []


def test_after_the_undo_the_intruders_own_alerts_are_dead(account):
    s, owner, ws = account
    mine, theirs = owner.email, fresh()
    change_address(s, h.log_in(s, mine, ua=h.FIREFOX_MAC), theirs)
    late = h.log_in(s, theirs, ua=h.SAFARI_IPHONE)
    post(s, '/account/devices', late.token, json={'key': key()})
    h.worker_sends()
    post(s, '/account/not-me', json={'code': h.not_me_code(h.backend_mails(s, mine, 'email-changed')[-1])})
    assert post(s, '/account/not-me', json={'code': h.not_me_code(h.backend_mails(s, theirs, 'sign-in-alert')[-1])}).status_code == 404


def test_an_old_change_is_not_undone_by_who_reads_the_old_mailbox(account):
    """The person moved from A to B long ago. Whoever holds mailbox A gets in and moves the account back to A."""
    s, owner, ws = account
    a, b = owner.email, fresh()
    change_address(s, owner, b)
    h.worker_sends()
    old_link = h.not_me_code(h.backend_mails(s, a, 'email-changed')[-1])
    sql(s, "update kalmex_private.account_address_changes set changed_at = now() - interval '8 days' where person_id = %s", owner.user_id)
    thief = h.log_in(s, b, ua=h.FIREFOX_MAC)
    assert post(s, '/account/devices', thief.token, json={'key': key()}).json()['alerted'] is True
    change_address(s, thief, a)
    h.worker_sends()
    told = h.backend_mails(s, b, 'email-changed')[-1]
    assert '#alert=' in told['text'], 'the present address was not given the undo link'
    r = post(s, '/account/not-me', json={'code': h.not_me_code(told)})
    assert r.json()['address'] == 'restored', r.text
    h.worker_sends()
    assert sql(s, 'select email from auth.users where id = %s', owner.user_id) == [(b,)]
    assert len(resets(s, b)) == 1 and resets(s, a) == []
    assert post(s, '/account/not-me', json={'code': old_link}).status_code == 404


def test_an_old_link_leaves_an_old_change_alone(account):
    s, owner, ws = account
    a, b = owner.email, fresh()
    change_address(s, owner, b)
    h.worker_sends()
    sql(s, "update kalmex_private.account_address_changes set changed_at = now() - interval '8 days' where person_id = %s", owner.user_id)
    r = post(s, '/account/not-me', json={'code': h.not_me_code(h.backend_mails(s, a, 'email-changed')[-1])})
    assert r.json()['address'] == 'unchanged', r.text
    h.worker_sends()
    assert sql(s, 'select email from auth.users where id = %s', owner.user_id) == [(b,)] and resets(s, a) == []


def own_code(s, person):
    """A code the person opened for themselves in an earlier version, as its row stands: no address it was sent to."""
    from services.account_security import alert_code_hash
    raw = uuid.uuid4().hex * 2
    own_call(s, person, 'kalmex_register_device', p_key_hash=uuid.uuid4().hex * 2, p_label='x', p_country=None)
    sql(s, 'insert into kalmex_private.account_alerts (person_id, session_id, kind, code_hash, session_started_at) '
           "select user_id, id, 'new_device', %s, created_at from auth.sessions where id = %s returning id",
        alert_code_hash(raw), person.claims['session_id'])
    return raw


def test_one_press_closes_every_other_open_code(account):
    s, owner, ws = account
    mine = owner.email
    thief = h.log_in(s, mine, ua=h.FIREFOX_MAC)
    raw = own_code(s, thief)
    other = h.log_in(s, mine, ua=h.SAFARI_IPHONE)
    post(s, '/account/devices', other.token, json={'key': key()})
    change_address(s, thief, fresh())
    h.worker_sends()
    codes = [h.not_me_code(m) for m in h.backend_mails(s, mine) if '#alert=' in m['text']]
    assert len(codes) == 3
    assert post(s, '/account/not-me', json={'code': codes.pop()}).status_code == 200
    assert [post(s, '/account/not-me', json={'code': c}).status_code for c in (raw, *codes)] == [404] * 3
    # a call of the ended session that crossed the press: its code is written later and is dead all the same
    sql(s, "update kalmex_private.account_alerts set used_at = null where person_id = %s and sent_to is null", owner.user_id)
    assert post(s, '/account/not-me', json={'code': raw}).status_code == 404


def test_the_intruders_press_does_not_close_the_owners_way_back(account):
    s, owner, ws = account
    mine, theirs = owner.email, fresh()
    change_address(s, h.log_in(s, mine, ua=h.FIREFOX_MAC), theirs)
    late = h.log_in(s, theirs, ua=h.SAFARI_IPHONE)       # the alert of this sign-in goes to the intruder's mailbox
    post(s, '/account/devices', late.token, json={'key': key()})
    raw = own_code(s, late)
    h.worker_sends()
    assert post(s, '/account/not-me', json={'code': h.not_me_code(h.backend_mails(s, theirs, 'sign-in-alert')[-1])}).status_code == 200
    assert post(s, '/account/not-me', json={'code': raw}).status_code == 404
    r = post(s, '/account/not-me', json={'code': h.not_me_code(h.backend_mails(s, mine, 'email-changed')[-1])})
    assert r.status_code == 200 and r.json()['address'] == 'restored', r.text


# ------------------------------------------------------------------ one account per self-hosted installation

def provision():
    spec = importlib.util.spec_from_file_location('kalmex_provision', ROOT / 'deploy/self-host/provision.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def new_install(cluster):
    """An empty installation: the migrated database and the sign-in service's own public path, no backend."""
    from db import migrate
    from db.smoke.stack import Stack
    name = 'install_' + uuid.uuid4().hex[:8]
    cluster.create_db(name)
    migrate.apply_release(cluster.dsn(name), shim=True, log=lambda *_: None)
    stack = Stack(cluster.port, name)
    stack.start_gateway()
    yield stack
    stack.stop()
    cluster.drop_db(name)


def raw_sign_up(stack):
    import httpx
    return httpx.post(f'{stack.url}/auth/v1/signup', json={'email': fresh(), 'password': PASSWORD},
                      headers={'apikey': stack.anon_key}, timeout=30).status_code


def test_sign_up_closes_after_the_first_account_and_the_setting_opens_it(new_install):
    with psycopg.connect(new_install.dsn(), autocommit=True) as c:
        is_open = lambda: c.execute('select public.kalmex_sign_up_open()').fetchone()[0]       # noqa: E731
        count = lambda: c.execute('select count(*) from auth.users').fetchone()[0]             # noqa: E731
        set_rule = provision().sign_up_rule
        set_rule(c, '')
        assert is_open() and raw_sign_up(new_install) == 200
        assert not is_open() and raw_sign_up(new_install) >= 400 and count() == 1
        with pytest.raises(psycopg.Error) as refused:
            c.execute('insert into auth.users (email) values (%s)', (fresh(),))
        assert refused.value.sqlstate == 'PT403'
        set_rule(c, '')                                 # the next start changes nothing
        assert not is_open()
        set_rule(c, 'true')
        assert is_open() and raw_sign_up(new_install) == 200 and count() == 2
        set_rule(c, '')
        assert not is_open() and raw_sign_up(new_install) >= 400 and count() == 2


def test_two_first_sign_ups_at_once_give_one_account(new_install):
    with psycopg.connect(new_install.dsn(), autocommit=True) as c:
        provision().sign_up_rule(c, '')
    results, ready = [], threading.Barrier(2)

    def one():
        with psycopg.connect(new_install.dsn()) as conn:
            ready.wait()
            try:
                conn.execute('insert into auth.users (email) values (%s)', (fresh(),))
                time.sleep(0.5)                          # still open when the other one arrives
                conn.commit()
                results.append('made')
            except psycopg.Error as exc:
                results.append(exc.sqlstate)
    threads = [threading.Thread(target=one) for _ in range(2)]
    [t.start() for t in threads]
    [t.join(30) for t in threads]
    assert sorted(results) == ['PT403', 'made'], results
    with psycopg.connect(new_install.dsn()) as c:
        assert c.execute('select count(*) from auth.users').fetchone()[0] == 1


def test_a_hosted_database_has_no_rule(app_stack):
    assert sql(app_stack, 'select count(*) from kalmex_private.sign_up_rule') == [(0,)]
    assert app_stack.call('GET', '/account/entry').json() == {'sign_up': True, 'reset_mail': True}


def test_the_entry_screen_learns_the_truth_on_a_self_hosted_install(app_stack, monkeypatch):
    s = app_stack
    s.sign_up()
    monkeypatch.setenv('KALMEX_SELF_HOST', '1')
    monkeypatch.delenv('KALMEX_SMTP_HOST', raising=False)
    monkeypatch.setattr('socket.gethostname', lambda: 'this-computer')      # these tests may run in a container themselves
    sql(s, 'insert into kalmex_private.sign_up_rule (only_first) values (true)')
    try:
        assert s.call('GET', '/account/entry').json() == {'sign_up': False, 'reset_mail': False}
        monkeypatch.setattr('socket.gethostname', lambda: '0123456789ab')   # in Docker the page names the command that sets a new password
        assert s.call('GET', '/account/entry').json() == {'sign_up': False, 'reset_mail': False,
                                                          'reset_command': 'docker exec -it 0123456789ab kalmex-password'}
    finally:
        sql(s, 'delete from kalmex_private.sign_up_rule')
    monkeypatch.setenv('KALMEX_ALLOW_SIGNUP', 'true')                 # the operator opened it: provision.py takes the rule away
    monkeypatch.setenv('KALMEX_SMTP_HOST', 'smtp.example.test')
    assert s.call('GET', '/account/entry').json() == {'sign_up': True, 'reset_mail': True}
