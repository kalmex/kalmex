"""FORGET-F1-MERGE-FIX: what the forget migration changes in place, held to exactly what its review mark allows, and
its generated guards held to their generator.

The one live trigger body it replaces, kalmex_private.request_keep_rules (live body:
20261114120000_request_record.sql), differs from the live one only by the forget's blanking: a new request carries
no removal, and a request's message may become '-' (with removed_at) only in the transaction that holds its forget
removal record; every other change is refused exactly as before (42501, the same words). Nothing else: no lock, no
stamp, no new refusal of the live release's writes (CHECK-FORGET-F1-MERGE H1).
"""
import difflib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / 'supabase' / 'migrations'
LIVE = MIGRATIONS / '20261114120000_request_record.sql'
FORGET = MIGRATIONS / '20261125160000_forget_f1.sql'
HEAD = 'create or replace function kalmex_private.request_keep_rules()'

# the whole change, line by line: '-' leaves the live body, '+' joins it
BLANKING_ONLY = [
    "+    if new.removed_at is not null then",
    "+      raise exception 'a new request has no removal' using errcode = '42501';",
    "+    end if;",
    "-     or new.message <> old.message or new.created_at <> old.created_at then",
    "+     or new.created_at <> old.created_at then",
    "+  end if;",
    "+  if new.message is distinct from old.message or new.removed_at is distinct from old.removed_at then",
    "+    if old.removed_at is not null or new.removed_at is null or new.message <> '-'",
    "+       or not exists (select 1 from kalmex_private.forget_removals m",
    "+         where m.request_id = old.id and m.user_id = old.user_id and m.transaction_id = pg_current_xact_id())",
    "+       or (to_jsonb(new) - 'message' - 'removed_at') is distinct from",
    "+          (to_jsonb(old) - 'message' - 'removed_at') then",
    "+      raise exception 'a request''s identity cannot change' using errcode = '42501';",
    "+    end if;",
]


def body(path: Path) -> list[str]:
    text = path.read_text(encoding='utf-8')
    assert text.count(HEAD) == 1, path.name
    start = text.index(HEAD)
    return text[start:text.index('end $$;', start) + len('end $$;')].splitlines()


def changed(old: list[str], new: list[str]) -> list[str]:
    return [line for line in difflib.unified_diff(old, new, n=0, lineterm='')
            if line[:1] in '+-' and not line.startswith(('---', '+++'))]


@pytest.mark.needs_source('supabase/migrations/20261125160000_forget_f1.sql')
def test_the_request_trigger_differs_from_the_live_body_only_by_the_blanking():
    defined = [f.name for f in sorted(MIGRATIONS.glob('*.sql')) if HEAD in f.read_text(encoding='utf-8')]
    assert defined == [LIVE.name, FORGET.name], 'the live body is the request record migration\'s'
    assert changed(body(LIVE), body(FORGET)) == BLANKING_ONLY


@pytest.mark.needs_source('supabase/migrations/20261125160000_forget_f1.sql')
def test_the_diff_check_sees_a_planted_ingress_lock():
    planted = body(FORGET)
    at = planted.index("    if new.state <> 'received' or new.outcome is not null or new.ack is not null then")
    planted[at:at] = ["    if not pg_try_advisory_xact_lock_shared(hashtextextended('stated_facts:' || new.user_id::text, 0)) then",
                      "      raise exception 'fact change in progress, retry request' using errcode = '40001';",
                      '    end if;']
    assert changed(body(LIVE), planted) != BLANKING_ONLY


@pytest.mark.needs_source('supabase/migrations/20261125160000_forget_f1.sql')
def test_function_guards_of_the_forget_are_current(new_db):
    """The forget's guard part (written as part 29) is exactly what the generator writes from a database built up to the forget
    migration (as parts 8, 10 and 15 are held)."""
    from db import migrate
    from db.tools import function_guards
    # found by its file (the part number is the next free one at merge time; the file keeps the one it was written with)
    part = next(p for p in function_guards.PARTS if p.out.name == '20261125160100_forget_f1_function_guards.sql')
    _, dsn = new_db
    migrate.apply_release(dsn, shim=True, log=lambda *_: None, until=part.until)
    assert function_guards.build(dsn, part) == part.out.read_text(encoding='utf-8'), \
        f'rerun: python -m db.tools.function_guards --part {part.number} --dsn <a database built up to {part.until}>'
