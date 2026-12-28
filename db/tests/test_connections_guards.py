"""Feature 5.1: the generated guards of the connection framework's functions are current.

The bodies are created in kalmex_private by migration 20261026180000; their guards (the workspace and every row
id, db/tools/function_guards.py, a "private" part) by 20261026180100. The S23 follow-up adds one more function
the same way (20261026210000, the role check a disconnect asks before the provider revoke, and its guard
20261026210100), and S10 - GOOGLE-SCOPES-MERGE one more (20261207120000, a permission one service lost, server only,
and its guard 20261207120100; S18.323 one more, 20261213020000 with its guard 20261213020100). Rebuilt from a database built up to each body migration, each guard migration must equal the
file in the repository; and no connection function a person may call is left without the workspace guard.
"""
import pytest


def _part(name='20261026180100'):
    from db.tools import function_guards
    return next(p for p in function_guards.PARTS if p.out.name.startswith(name))


@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
@pytest.mark.parametrize('name', ['20261026180100', '20261026210100', '20261207120100', '20261213020100'])
def test_connection_function_guards_are_current(new_db, name):
    from db import migrate
    from db.tools import function_guards
    part = _part(name)
    _, dsn = new_db
    migrate.apply_release(dsn, shim=True, log=lambda *_: None, until=part.until)
    assert function_guards.build(dsn, part) == part.out.read_text(encoding='utf-8'), \
        f'rerun: python -m db.tools.function_guards --part {part.number} --dsn <a database built up to {part.until}>'


def test_every_connection_function_is_guarded_and_the_server_ones_are_server_only(new_db):
    import psycopg
    from db import migrate
    from db.tools.function_guards import server_only_functions
    _, dsn = new_db
    migrate.apply_release(dsn, shim=True, log=lambda *_: None)
    with psycopg.connect(dsn) as c:
        rows = c.execute("""
            select p.proname, p.prosrc, has_function_privilege('authenticated', p.oid, 'execute'),
                   has_function_privilege('authenticated', b.oid, 'execute')
            from pg_proc p join pg_namespace n on n.oid = p.pronamespace
            join pg_proc b on b.proname = p.proname
            join pg_namespace bn on bn.oid = b.pronamespace and bn.nspname = 'kalmex_private'
            where n.nspname = 'public' and p.proname like 'kalmex_connection%'""").fetchall()
    names = {r[0] for r in rows}
    assert len(names) == 12, names       # S10 - GOOGLE-SCOPES-MERGE: kalmex_connection_scope_lost; S18.323: kalmex_connections_owner_look (both server only)
    server = server_only_functions()
    for name, src, member, body_member in rows:
        assert 'kalmex_private.require_workspace_access' in src, name
        assert not body_member, f'{name}: its body in kalmex_private must not be callable by a person'
        assert member == (name not in server), f'{name}: callable by members {member}, server only {name in server}'
