"""Feature 1.3: the generated guards of the settings and key vault functions are current.

Part 2 of db/tools/function_guards.py guards every function the S08 migration creates and rewrites
the guard of email_reply_set_mode with the admin role. Rebuilt from a database built up to that
migration, it must equal the file in the repository (like part 1 in test_workspace_row_rules.py).
"""
import pytest




@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
def test_function_guards_part_2_is_current(new_db):
    from db import migrate
    from db.tools import function_guards
    part = function_guards.PARTS[1]
    _, dsn = new_db
    migrate.apply_release(dsn, shim=True, log=lambda *_: None, until=part.until)
    assert function_guards.build(dsn, part) == part.out.read_text(encoding='utf-8'), \
        'rerun: python -m db.tools.function_guards --part 2 --dsn <a database built up to ' + part.until + '>'


def test_every_function_of_a_later_part_is_guarded_or_server_only(new_db):
    """A function created after part 1 without its own part would slip through unguarded."""
    import psycopg
    from db import migrate
    from db.tools import function_guards
    _, dsn = new_db
    migrate.apply_release(dsn, shim=True, log=lambda *_: None)
    covered = set().union(*(p.functions() for p in function_guards.PARTS[1:]))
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
    print(f'\n[guards] later parts cover {sorted(covered)}')
    assert not problems, problems
