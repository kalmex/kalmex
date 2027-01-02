"""No connection function a person may call is without the check of the business, and the server's own are the server's only."""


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
    assert len(names) == 12, names       # server only: kalmex_connection_scope_lost, kalmex_connections_owner_look
    server = server_only_functions()
    for name, src, member, body_member in rows:
        assert 'kalmex_private.require_workspace_access' in src, name
        assert not body_member, f'{name}: its body in kalmex_private must not be callable by a person'
        assert member == (name not in server), f'{name}: callable by members {member}, server only {name in server}'
