"""The static lock-order check of a chat (db/tools/lock_order.py).

No database: the check reads the migrations. Each plant is one migration file added after the real ones (a function
re-created with one fault), so the check is run on exactly what a later change would add:

  P1 the event writer without the chat's lock
  P2 request_for_front back to the chat's lock first
  P4 a `for update` on a request
  P5 a new public function that appends an event after locking a request, not classed in PATHS
  P6 the forget without the requests of its turns locked first (requests first)
  P8 (no fault) a set of turns limited to turns without a request needs no request (classed by data)
  P9 the forget's redaction not limited to the turns it locked (a write of a set)
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from db.tools import lock_order as lo

ROOT = Path(__file__).resolve().parents[2]
MIG = ROOT / 'supabase' / 'migrations'


def _latest(key: str) -> str:
    fn = lo.read_schema(MIG).fns[key]
    text = re.sub(r'^create\s+(or\s+replace\s+)?function\s+', 'create or replace function ', fn.full, count=1)
    return text + ';\n'


def _check_with(tmp_path: Path, sql: str) -> list[str]:
    folder = tmp_path / 'migrations'
    shutil.copytree(MIG, folder)
    (folder / '29991231000000_plant.sql').write_text(sql, encoding='utf-8')
    return lo.check(folder)[0]


def _sub(text: str, old: str, new: str) -> str:
    assert old in text, old[:80]
    return text.replace(old, new, 1)


def test_the_tree_keeps_the_rule():
    problems, entries = lo.check(MIG)
    assert len(entries) == len(lo.PATHS)
    assert problems == [], '\n'.join(problems)


def test_the_exceptions_list_is_empty():
    """The one exception was the old chat delete, and it left with its function. A new entry fails here."""
    assert lo.EXCEPTIONS == {}, ('an exception needs its reason and its race test, not a line here', sorted(lo.EXCEPTIONS))


def test_every_function_one_drop_names_is_gone(tmp_path):
    """`drop function a(...), b(...)` takes both, whatever their arguments; a function it does not name stays."""
    keys = ['public.kalmex_chat_trash/2', 'kalmex_private.kalmex_chat_trash/2', 'public.kalmex_chat_release_turns/2']
    assert set(keys) <= set(lo.read_schema(MIG).fns)
    _check_with(tmp_path, 'drop function\n    public.kalmex_chat_trash(uuid,uuid),\n    kalmex_private.kalmex_chat_trash(uuid, uuid);\n')
    assert [k in lo.read_schema(tmp_path / 'migrations').fns for k in keys] == [False, False, True]


def test_every_path_is_classed_and_has_a_driver():
    from db.tests.test_chat_lock_order_db import DRIVERS
    _, entries = lo.check(MIG)
    assert set(entries) == set(lo.PATHS) == set(DRIVERS)


def test_an_insert_that_names_another_type_does_not_fire_the_trigger_and_every_doubt_does():
    """`when (new.type = 'request.state' and ...)`: the note of a fact inserts one row of the type 'memory.hidden'."""
    row = "(user_id, type, data) values (p_user, '%s', jsonb_build_object('type', 'x, y'))"
    cond = "(new.type = 'request.state' and (new.data ->> 'state' in ('done','failed') or new.data ->> 'stopping' = 'true'))"
    assert lo._cannot_fire(cond, 'insert', row % 'memory.hidden')
    for asked, rest in ((cond, row % 'request.state'),                                                # the type itself
                        (cond, row.replace("'%s'", 'p_type')),                                     # a value not known here
                        (cond, (row % 'memory.hidden') + ", (p_user, 'request.state', '{}')"),        # a second row
                        (cond, "(user_id, type, data) select p_user, 'memory.hidden', '{}'"),      # rows of a query
                        (cond, "(user_id, data) values (p_user, '{}')"),                           # the column's default
                        ("(new.type = 'request.state' or new.user_id is not null)", row % 'memory.hidden'),
                        ("((new.type = 'request.state' or new.x) and new.y)", row % 'memory.hidden'),
                        ("(not new.type = 'request.state')", row % 'memory.hidden')):
        assert not lo._cannot_fire(asked, 'insert', rest), (asked, rest)


CLOSER = ("create function kalmex_private.zz_plant_closer() returns trigger language plpgsql set search_path = '' as $$\n"
          "declare\n  v_other uuid;\nbegin\n"
          "  select s.id into v_other from public.kalmex_chat_sessions s where s.id <> new.conversation_id limit 1;\n"
          "  perform pg_advisory_xact_lock(hashtextextended(v_other::text, 0));\n  return new;\nend $$;\n"
          "create trigger zz_plant_closer after insert on public.kalmex_request_events for each row "
          "when (new.type = 'request.state') execute function kalmex_private.zz_plant_closer();\n")


def test_a_note_of_the_type_the_trigger_asks_for_is_still_found(tmp_path):
    """Plant: a trigger that waits for a second chat's lock when an event of its type is written. The note as it is has
    another type and does not fire it; the note written as 'request.state' does."""
    def by_the_note(folder, sql):
        return [p for p in _check_with(folder, sql)
                if 'a second chat\'s lock waited for' in p and 'memory_hidden_note' in p and 'zz_plant_closer' in p]
    assert by_the_note(tmp_path / 'as it is', CLOSER) == []
    note = _sub(_latest('kalmex_private.memory_hidden_note/2'), "'memory.hidden'", "'request.state'")
    assert by_the_note(tmp_path / 'its type', CLOSER + note)


def test_p1_the_event_writer_without_the_chats_lock(tmp_path):
    sql = _sub(_latest('kalmex_private.request_event_append/5'),
               '  perform pg_advisory_xact_lock(hashtextextended(p_conversation::text, 0));\n', '')
    problems = _check_with(tmp_path, sql)
    assert any('kalmex_request_events written without the chat\'s lock' in p and 'kalmex_request_answer/3' in p
               for p in problems), problems


def test_p2_request_for_front_back_to_the_chats_lock_first(tmp_path):
    sql = _latest('kalmex_private.request_for_front/3')
    sql = _sub(sql, '  perform pg_advisory_xact_lock(hashtextextended(r.conversation_id::text, 0));\n', '')
    sql = _sub(sql, '  s kalmex_private.front_settings;\n', '  s kalmex_private.front_settings;\n  v_chat uuid;\n')
    first = '  select * into r from public.kalmex_requests q where q.id = p_request and q.user_id = p_user for no key update;\n'
    sql = _sub(sql, first,
               '  select q.conversation_id into v_chat from public.kalmex_requests q where q.id = p_request;\n'
               '  perform pg_advisory_xact_lock(hashtextextended(v_chat::text, 0));\n' + first)
    problems = _check_with(tmp_path, sql)
    assert any('after the chat\'s lock' in p and 'kalmex_request_fail/4' in p for p in problems), problems


def test_p4_a_for_update_on_a_request(tmp_path):
    sql = _sub(_latest('kalmex_private.request_for_write/2'),
               'where q.id = p_request and q.user_id = p_user for no key update;',
               'where q.id = p_request and q.user_id = p_user for update;')
    problems = _check_with(tmp_path, sql)
    assert any('`for update` on kalmex_requests' in p and 'request_for_write' in p for p in problems), problems


def test_p5_a_new_path_not_classed(tmp_path):
    sql = """create function public.zz_plant_new_path(p_user uuid, p_request uuid) returns void
language plpgsql security definer set search_path = '' as $$
declare
  r public.kalmex_requests;
begin
  select * into r from public.kalmex_requests x where x.id = p_request and x.user_id = p_user for no key update;
  perform kalmex_private.request_event_append(p_user, r.conversation_id, r.id, 'request.state', '{}'::jsonb);
end $$;
"""
    problems = _check_with(tmp_path, sql)
    assert any(p.startswith('public.zz_plant_new_path/2: writes a chat table and is not classed') for p in problems), \
        problems


RULE_2A = 'locks a turn of a request without holding that request first'
# the forget's finish, with the request lock its pass takes and the paths that reach it
FORGETS = {
    'f1': ('kalmex_private.forget_finish/3', "    order by q.id for no key update of q) x;\n", ('kalmex_fact_forget_finish/2',)),
}


@pytest.mark.parametrize('forget', sorted(FORGETS))
def test_p6_the_forget_without_the_requests_of_its_turns(tmp_path, forget):
    """Rule 2a: the forget's pass reads the requests of its turns without locking them."""
    body, req_lock, paths = FORGETS[forget]
    sql = _sub(_latest(body), req_lock, "      order by q.id) x;\n")
    problems = _check_with(tmp_path, sql)
    for path in paths:
        assert any(path in p and RULE_2A in p for p in problems), problems


def test_p8_old_chat_turns_without_a_request_need_none(tmp_path):
    """Rule 2a, classed by data: a set of turns the statement limits to turns without a request needs no request. Planted
    as a delete of a chat's turns: as it is, its walk names it; limited to the turns without a request, it does not."""
    def walked(limit: str):
        folder = tmp_path / str(len(list(tmp_path.iterdir())))
        _check_with(folder, 'create function public.zz_plant_turns_leave(p_user uuid, p_chat uuid) returns void\n'
                            "language plpgsql security definer set search_path = '' as $$\nbegin\n"
                            '  delete from public.kalmex_chat_turns t where t.user_id=p_user and t.conversation_id=p_chat'
                            f'{limit};\nend $$;\n')
        return lo.walk(lo.read_schema(folder / 'migrations'), 'public.zz_plant_turns_leave/2').problems

    assert any(RULE_2A in p for p in walked(''))
    problems = walked('\n   and not exists (select 1 from public.kalmex_requests q where q.id = t.id)')
    assert not any(RULE_2A in p for p in problems), problems


@pytest.mark.parametrize('forget', sorted(FORGETS))
def test_p9_the_forget_writes_turns_it_did_not_lock(tmp_path, forget):
    """Rule 2a, a write of a set: the forget's redaction not limited to the turns it locked."""
    body, _, paths = FORGETS[forget]
    sql = _sub(_latest(body), 'where t.id = any(v_locked) and t.user_id = p_user', 'where t.user_id = p_user')
    problems = _check_with(tmp_path, sql)
    for path in paths:
        assert any(path in p and RULE_2A in p and 'update public.kalmex_chat_turns' in p for p in problems), problems


# ---------------------------------------------------------------- entry points the check once
# missed, each planted in a note to a request (it holds its request, then the chat's lock in its event)

NOTE = 'public.zz_plant_note/2'


def _note(after_chat: str, declare: str = '') -> str:
    return ("create function public.zz_plant_note(p_user uuid, p_request uuid) returns jsonb\n"
            "language plpgsql security definer set search_path = '' as $$\ndeclare\n  r public.kalmex_requests;\n"
            + declare + 'begin\n'
            '  select * into r from public.kalmex_requests x where x.id = p_request and x.user_id = p_user '
            'for no key update;\n'
            '  update public.kalmex_requests set timing = timing where id = r.id\n  returning * into r;\n'
            "  perform kalmex_private.request_event_append(p_user, r.conversation_id, r.id, 'request.state',\n"
            "    jsonb_build_object('code', 'noted', 'data', jsonb_build_object('request_id', r.id)));\n"
            + after_chat + "  return jsonb_build_object('id', r.id);\nend $$;\n")


def _note_problems(tmp_path, sql: str) -> list[str]:
    """What the check says of the planted note, but that it is a new path (the plant is not classed)."""
    said = [p for p in _check_with(tmp_path, sql) if p.startswith(f'{NOTE}:')]
    new = [p for p in said if 'is not classed in PATHS' in p]
    assert len(new) == 1, said                              # the plant is read, and as a chat path
    return [p for p in said if p not in new]


def test_m1_the_note_itself_keeps_the_rule(tmp_path):
    """The plants below add one fault each to this."""
    assert _note_problems(tmp_path, _note('')) == []


def test_m1_for_share_waits(tmp_path):
    """FOR SHARE waits for a FOR NO KEY UPDATE holder: other requests of the chat under the chat's lock."""
    probs = _note_problems(tmp_path, _note(
        '  perform 1 from public.kalmex_requests q where q.conversation_id = r.conversation_id and q.id <> r.id '
        'for share;\n'))
    assert any("waits for a request row of kalmex_requests after the chat's lock" in p for p in probs), probs


def test_m1_for_key_share_waits(tmp_path):
    """FOR KEY SHARE waits too (for a FOR UPDATE holder): a request of the chat under the chat's lock."""
    probs = _note_problems(tmp_path, _note(
        '  perform 1 from public.kalmex_requests q where q.conversation_id = r.conversation_id and q.id <> r.id '
        'for key share;\n'))
    assert any("waits for a request row of kalmex_requests after the chat's lock" in p for p in probs), probs


@pytest.mark.parametrize('var', ['v_other', 'v_other_chat'])
def test_m1_a_second_chat_lock_in_straight_code(tmp_path, var):
    """A second chat's lock waited for in straight code, whatever the variable is called."""
    probs = _note_problems(tmp_path, _note(
        f'  select s.id into {var} from public.kalmex_chat_sessions s where s.user_id = p_user '
        f'and s.id <> r.conversation_id limit 1;\n'
        f'  perform pg_advisory_xact_lock(hashtextextended({var}::text, 0));\n', declare=f'  {var} uuid;\n'))
    assert any("a second chat's lock waited for in one transaction (rule 4)" in p for p in probs), probs


def test_m1_the_same_chat_twice_is_no_second_chat(tmp_path):
    """The call's own chat named again (a parameter, a conversation_id, a variable filled from one) is re-entrant."""
    probs = _note_problems(tmp_path, _note(
        '  select x.conversation_id into v_same from public.kalmex_requests x where x.id = r.id;\n'
        '  perform pg_advisory_xact_lock(hashtextextended(v_same::text, 0));\n'
        '  perform pg_advisory_xact_lock(hashtextextended(r.conversation_id::text, 0));\n', declare='  v_same uuid;\n'))
    assert probs == [], probs


def test_m1_a_trigger_on_a_table_that_is_not_a_chat_table(tmp_path):
    """The triggers of every table a path writes are followed: an update of the chat's session whose trigger locks the
    chat's requests, fired under the chat's lock."""
    sql = _note('  update public.kalmex_chat_sessions set created_at = created_at where id = r.conversation_id;\n') + (
        "create or replace function kalmex_private.zz_plant_session_touch() returns trigger language plpgsql "
        "set search_path = '' as $$\nbegin\n  perform 1 from public.kalmex_requests x where x.conversation_id = new.id "
        "order by x.id for no key update;\n  return new;\nend $$;\n"
        "create trigger zz_plant_session_touch after update on public.kalmex_chat_sessions for each row execute "
        "function kalmex_private.zz_plant_session_touch();\n")
    probs = _note_problems(tmp_path, sql)
    assert any('zz_plant_session_touch' in p and "after the chat's lock" in p for p in probs), probs


def test_m1_a_trigger_whose_when_cannot_hold_is_not_followed(tmp_path):
    """An update that sets a column to another literal than its trigger's `when` asks never fires it."""
    sql = _note("  update public.kalmex_chat_sessions set zz_mark = 'x' where id = r.conversation_id;\n") + (
        "create or replace function kalmex_private.zz_plant_session_touch() returns trigger language plpgsql "
        "set search_path = '' as $$\nbegin\n  perform 1 from public.kalmex_requests x where x.conversation_id = new.id "
        "order by x.id for no key update;\n  return new;\nend $$;\n"
        "create trigger zz_plant_session_touch after update on public.kalmex_chat_sessions for each row "
        "when (new.zz_mark = 'y') execute function kalmex_private.zz_plant_session_touch();\n")
    assert _note_problems(tmp_path, sql) == []


def test_m1_another_requests_owned_row(tmp_path):
    """An owned row of another request (its front lease) waited for under the chat's lock: its owner is not the held one."""
    probs = _note_problems(tmp_path, _note(
        "  perform 1 from kalmex_private.front_leases l where l.request_id <> r.id and l.user_id = p_user for update;\n"))
    assert any('waits for a row of front_leases after the chat\'s lock, its own request not held' in p
               for p in probs), probs
    probs = _note_problems(tmp_path / 'own', _note(
        "  perform 1 from kalmex_private.front_leases l where l.request_id = r.id for update;\n"))
    assert probs == [], probs


@pytest.mark.parametrize('stmt,flagged', [
    ("  execute format('select 1 from public.kalmex_requests where id = %L for no key update', r.id);\n", True),
    ("  execute v_sql;\n", True),
    ("  execute format('select %L::text', r.id);\n", False),
])
def test_m1_dynamic_sql(tmp_path, stmt, flagged):
    """Dynamic SQL in a reachable function: classed when its text is a literal naming no chat table and no lock, a
    violation otherwise."""
    probs = _note_problems(tmp_path, _note(stmt, declare="  v_sql text := 'select 1';\n"))
    assert any('dynamic SQL' in p for p in probs) == flagged, probs


@pytest.mark.parametrize('path', ["= public", "to 'public'", "to 'public', 'extensions'"])
def test_m1_unqualified_calls_resolve_through_the_search_path(tmp_path, path):
    """A public function that calls a chat writer without its schema (search_path public, also written with quotes as
    Postgres prints it) is a chat path."""
    sql = ("create function public.zz_plant_release_again(p_user uuid, p_conversation uuid)\n"
           f"returns integer language plpgsql security definer set search_path {path} as $$\nbegin\n"
           "  return kalmex_chat_release_turns(p_user, p_conversation);\nend $$;\n")
    problems = _check_with(tmp_path, sql)
    assert any(p.startswith('public.zz_plant_release_again/2: writes a chat table and is not classed') for p in problems), \
        problems


def test_no_driver_is_defined_twice():
    """A driver defined twice in the race file shadows the first: every top-level
    function name there is unique."""
    import ast
    tree = ast.parse((ROOT / 'db' / 'tests' / 'test_chat_lock_order_db.py').read_text(encoding='utf-8'))
    names = [n.name for n in tree.body if isinstance(n, ast.FunctionDef)]
    assert len(names) == len(set(names)), sorted({n for n in names if names.count(n) > 1})


def test_m1_the_unseen_entry_points_are_seen():
    """Two entry points the check once did not see: the agent receipt (a trigger on kalmex_agent_receipts) and the begin with
    recall (an unqualified call)."""
    _, entries = lo.check(MIG)
    assert {'public.kalmex_agent_receipt_record/7'} <= set(entries)


def test_an_earlier_branch_shows_the_crossings(tmp_path):
    """On the migrations of an earlier branch the check names its crossings: X4 and X5 (the trip's replay), X6 (the tap),
    X9 and X10 (the old chat's release and retry), and the `for update` of a request."""
    out = tmp_path / 'old.tar'
    r = subprocess.run(['git', 'archive', '-o', str(out), '6b1cfb21', 'supabase/migrations'], cwd=ROOT,
                       capture_output=True)
    if r.returncode != 0:
        pytest.skip('6b1cfb21 is not in this clone')
    import tarfile
    with tarfile.open(out) as t:
        t.extractall(tmp_path / 'old', filter='data')
    problems = lo.check(tmp_path / 'old' / 'supabase' / 'migrations')[0]
    text = '\n'.join(problems)
    for needle in ('kalmex_front_begin/10: waits for a request row of kalmex_requests after the chat\'s lock',
                   'kalmex_front_tap/5: waits for a request row of kalmex_requests after the chat\'s lock',
                   'kalmex_chat_release_turns/2: waits for a row of kalmex_chat_turns after the chat\'s lock',
                   'kalmex_chat_retry_turn/4: waits for a row of kalmex_chat_turns after the chat\'s lock',
                   '`for update` on kalmex_requests'):
        assert needle in text, needle


# ---------------------------------------------------------------- three readings for the chat trash:
# a trigger's new row is followed to its insert's values, and a chat named by an argument of the entry point is one chat in
# every round of a loop

SECOND_CHAT = "a second chat's lock waited for in one transaction (rule 4)"


def test_x1_a_path_made_again_by_a_later_change_is_checked(tmp_path):
    """The restore locks the chat's requests after the chat's lock."""
    sql = _sub(_latest('kalmex_private.kalmex_chat_restore/2'),
               '  perform pg_advisory_xact_lock(hashtextextended(p_chat::text, 0));\n',
               '  perform pg_advisory_xact_lock(hashtextextended(p_chat::text, 0));\n'
               '  perform 1 from public.kalmex_requests q where q.user_id = p_user and q.conversation_id = p_chat\n'
               '    order by q.id for no key update;\n')
    problems = _check_with(tmp_path, sql)
    assert any(p.startswith('public.kalmex_chat_restore/2: waits for a request row of kalmex_requests after the chat')
               for p in problems), problems


def _document_plant(values: str, columns: str = 'user_id, conversation_id, name, sha256, mime',
                    loop: bool = False) -> str:
    insert = (f'  insert into public.kalmex_conversation_sources ({columns})\n'
              f'    values ({values});\n')
    if loop:
        insert = ("  for op in select value from jsonb_array_elements(p_ops) loop\n" + insert.replace('  ', '    ', 1)
                  + '  end loop;\n')
    return ("create function public.zz_plant_document(p_user uuid, p_chat uuid, p_ops jsonb) returns void\n"
            "language plpgsql security definer set search_path = '' as $$\n"
            "declare\n  v_other uuid;\n  op jsonb;\nbegin\n"
            "  perform pg_advisory_xact_lock(hashtextextended(p_chat::text, 0));\n"
            "  select s.id into v_other from public.kalmex_chat_sessions s where s.user_id = p_user and s.id <> p_chat "
            "limit 1;\n" + insert + "end $$;\n")


def _plant_second_chat(tmp_path, sql) -> list[str]:
    return [p for p in _check_with(tmp_path, sql) if p.startswith('public.zz_plant_document/3:') and SECOND_CHAT in p]


def test_x2_a_trigger_follows_the_chat_its_insert_names(tmp_path):
    """The late-write trigger takes the lock of the chat in its new row: the insert's own chat (an argument) is the
    held chat; another chat's id, or an insert that names no chat column, is a second chat's lock, never
    taken for the held one."""
    own = _plant_second_chat(tmp_path / 'own', _document_plant("p_user, p_chat, 'q', 'x', 'a'"))
    assert own == [], own
    other = _plant_second_chat(tmp_path / 'other', _document_plant("p_user, v_other, 'q', 'x', 'a'"))
    assert other, 'an insert into another chat under this chat\'s lock was taken for the same chat'
    unnamed = _plant_second_chat(tmp_path / 'unnamed', _document_plant(
        "p_user, 'q', 'x', 'a'", columns='user_id, name, sha256, mime'))
    assert unnamed, 'an insert that names no chat column was followed as the held chat'


def test_x3_one_chat_per_round_only_for_an_argument(tmp_path):
    """A loop whose rounds name a chat from their own data is a second chat; one that names its argument's chat in every
    round is not."""
    same = _plant_second_chat(tmp_path / 'same', _document_plant("p_user, p_chat, 'q', 'x', 'a'", loop=True))
    assert same == [], same
    rounds = _plant_second_chat(tmp_path / 'rounds', _document_plant(
        "p_user, (op ->> 'chat')::uuid, 'q', 'x', 'a'", loop=True))
    assert rounds, 'a loop naming a chat from its rows was taken for one chat'
