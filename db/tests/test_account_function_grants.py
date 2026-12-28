"""The account security functions are not open to the world: no grant to PUBLIC and none to anon, except the
"this was not me" function, whose one-time code is its proof, and the one that says whether sign-up is open. Read from the migration-built database (pg_proc ACL and
has_function_privilege), so a later migration that grants one of them to anon or PUBLIC fails here."""
import psycopg
import pytest

ACCOUNT_FUNCTIONS = [
    'public.kalmex_sign_in_state(uuid)', 'public.kalmex_save_recovery_codes(text[])',
    'public.kalmex_use_recovery_code(text)', 'public.kalmex_use_recovery_code_counted(text)',
    'public.kalmex_my_sign_ins()', 'public.kalmex_end_sign_in(uuid)', 'public.kalmex_register_device(text, text, text)',
    'public.kalmex_open_sign_in_alert(text, text)', 'public.kalmex_take_invite_allowance(uuid)',
    'public.kalmex_sign_ins_to_check(integer, integer)', 'public.kalmex_record_unclaimed_sign_in(uuid, text, text)',
    'public.kalmex_live_sign_ins(uuid[])', 'public.kalmex_not_me(text)',
    'public.kalmex_alert_throttle_take(uuid, text)', 'public.kalmex_notice_context(uuid)',
    'public.kalmex_queue_recovery_alert(text, text, uuid, text)', 'public.kalmex_sign_up_open()',
    'public.kalmex_sign_ins_to_tell(integer, integer)',
    'public.kalmex_queue_sign_in_alert(uuid, text, boolean)', 'public.kalmex_account_mail_take()',
    'public.kalmex_account_mail_link(uuid, text)', 'public.kalmex_account_mail_done(uuid)',
    'kalmex_private.address_at(uuid, timestamptz)', 'kalmex_private.address_may_return(uuid, text, text)',
    'kalmex_private.unknown_code_hash()', 'kalmex_private.note_address_change()', 'kalmex_private.one_account_only()',
    'kalmex_private.rate_take(text, integer, integer)', 'kalmex_private.rate_seen(text, integer)',
    'kalmex_private.second_step_ok(uuid, text)', 'kalmex_private.flag_on(text, uuid)',
    'kalmex_private.sign_in_attempt(jsonb, timestamptz)', 'kalmex_private.sign_in_attempt_hook(jsonb)',
]
WORKER_ONLY = ['public.kalmex_sign_ins_to_tell(integer, integer)', 'public.kalmex_queue_sign_in_alert(uuid, text, boolean)',
               'public.kalmex_alert_throttle_take(uuid, text)']
ANON_MAY_CALL = {'public.kalmex_not_me(text)', 'public.kalmex_sign_up_open()'}


@pytest.fixture(scope='module')
def db(app_stack):
    with psycopg.connect(app_stack.stack.dsn(), autocommit=True) as conn:
        yield conn


@pytest.mark.parametrize('signature', ACCOUNT_FUNCTIONS)
def test_no_account_function_is_granted_to_public_or_anon(db, signature):
    oid = db.execute('select to_regprocedure(%s)::oid', (signature,)).fetchone()[0]
    assert oid is not None, f'{signature} does not exist: update the list'
    public_grant = db.execute(
        "select count(*) from pg_proc p, aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a "
        "where p.oid = %s and a.grantee = 0 and a.privilege_type = 'EXECUTE'", (oid,)).fetchone()[0]
    assert public_grant == 0, f'{signature} is executable by PUBLIC'
    if signature in WORKER_ONLY:
        assert not db.execute("select has_function_privilege('authenticated', %s::oid, 'execute')", (oid,)).fetchone()[0], signature
    anon = db.execute("select has_function_privilege('anon', %s::oid, 'execute')", (oid,)).fetchone()[0]
    assert anon is (signature in ANON_MAY_CALL), f'{signature}: anon execute is {anon}'

