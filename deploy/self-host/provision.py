"""Prepare bundled Supabase roles, then apply the application's recorded migrations."""
import os
import sys
import time
import psycopg
from psycopg import sql
from db.migrate import DatabaseNewer, RowsKept, apply_release
from tools.self_host import restore_messages as messages


def provision():
    from urllib.parse import urlsplit
    dsn = os.environ['KALMEX_DATABASE_URL']
    parts = urlsplit(dsn)
    password = parts.password
    # The bundled roles (pgbouncer, supabase_auth_admin, ...) are reserved: only the image's superuser, created
    # by the database image with the same generated password (POSTGRES_USER), may set their passwords.
    admin = parts._replace(netloc='supabase_admin:' + parts.netloc.split(':', 1)[1]).geturl()
    with psycopg.connect(admin, autocommit=True) as conn:
        for (role,) in conn.execute('select rolname from pg_roles where rolcanlogin').fetchall():
            conn.execute(sql.SQL('alter role {} password {}').format(sql.Identifier(role), sql.Literal(password)))
    with psycopg.connect(dsn, autocommit=True) as conn:
        # Where the migrations put it (their `create extension if not exists vector` and functions that set
        # search_path = public): their operators must resolve in public.
        conn.execute('create extension if not exists vector with schema public')


def sign_up_rule(conn, allow):
    """This installation takes one account, its owner's, unless its operator opened it. The database keeps the rule
    (kalmex_private.one_account_only), so it holds for every way to make an account."""
    if allow.strip().lower() in ('1', 'true'):
        conn.execute('delete from kalmex_private.sign_up_rule')
    else:
        conn.execute('insert into kalmex_private.sign_up_rule (only_first) values (true) on conflict do nothing')


def migrate():
    dsn = os.environ['KALMEX_DATABASE_URL']
    # Auth and Storage must finish their own migrations before application policies refer to them.
    for _ in range(120):
        with psycopg.connect(dsn) as conn:
            ready = conn.execute("select to_regclass('auth.sessions') is not null and to_regclass('storage.objects') is not null").fetchone()[0]
        if ready:
            apply_release(dsn, log=lambda *_: None, rehearse=True)
            with psycopg.connect(dsn, autocommit=True) as conn:
                sign_up_rule(conn, os.getenv('KALMEX_ALLOW_SIGNUP', ''))
                conn.execute("notify pgrst, 'reload schema'")
            return
        time.sleep(1)
    raise TimeoutError


if __name__ == '__main__':
    try:
        provision() if sys.argv[1] == 'provision' else migrate()
    except RowsKept as kept:
        if kept.table:
            messages.emit_message('rows_kept', table=kept.table, rows=kept.rows, file=sys.stderr)
        else:
            messages.emit_message('work_kept', why=kept.why, file=sys.stderr)
        sys.exit(1)
    except DatabaseNewer:
        messages.emit(messages.DATABASE_NEWER, file=sys.stderr)
        sys.exit(1)
    except Exception:
        messages.emit(messages.PROVISION_FAILED, file=sys.stderr)
        sys.exit(1)
