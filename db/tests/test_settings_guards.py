"""No public database function a person may call is without its check of the business."""

def test_every_function_is_guarded_or_server_only(new_db):
    import psycopg
    from db import migrate
    from db.tools import function_guards
    _, dsn = new_db
    migrate.apply_release(dsn, shim=True, log=lambda *_: None)
    with psycopg.connect(dsn) as c:
        rows = c.execute("""
            select p.proname, p.prosrc, has_function_privilege('authenticated', p.oid, 'execute')
            from pg_proc p join pg_namespace n on n.oid = p.pronamespace
            where n.nspname = 'public' and p.prokind = 'f' and p.prorettype <> 'trigger'::regtype
              and not exists (select 1 from pg_depend d where d.objid = p.oid and d.deptype = 'e')""").fetchall()
    usage = function_guards.USAGE_PERIOD_WORKSPACE_API | function_guards.WORKSPACE_HEADER_ACCOUNT_API
    callable_names = {name for name, _, member in rows if member}
    assert usage <= callable_names
    assert not usage & (function_guards.WORKSPACE_API | function_guards.ACCOUNT_API | function_guards.PURE)

    problems = []
    for name, src, member in rows:
        if name in function_guards.WORKSPACE_API or name in function_guards.PURE:
            continue
        if member and 'kalmex_private.require_workspace_access' not in src:
            problems.append(f'{name}: callable by a person without a workspace guard')
    assert not problems, problems
