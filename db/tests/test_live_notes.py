"""S123 - LIVE-L1 (S18 - LIVE-CHANNEL-DESIGN, slice L1): the notes in the database, on a database built with every
migration in the real order, through the real backend, its routes and the record functions. No model, no network.

    case 1   audience: an event in A's private chat writes one note for A (kind, ref, chat) and none for member B; a
             work.items note reaches admin C, who cannot read the chat, without ref and chat; the owner gets the same
             blind note of a member's private work
    case 2   shared chat: every member gets the note with ref and chat; after unsharing, a new event gives B nothing
             and B's unread notes of that chat are not returned by the row rule
    case 3   shape: exactly the seven columns; a kind outside live_kinds and a blind row with a ref are refused
    case 8   retention: the housekeeping purge removes notes older than 60 minutes and keeps every mark of a person
             with an account (a deleted account's notes and marks go: its id can never come back)
    case 9   guards: G13 (the seed equals stores.json), G14 (every durable type mapped or transcript_only), G16 and G17
             pass on the repository and each fails on its planted mistake in a copy

Cases 4 and 7 (order and locks) are in test_live_notes_order.py, cases 5 and 6 (rights, one writer) in
test_live_notes_rights.py.
"""
from __future__ import annotations

import asyncio
import copy
import json
import shutil
import sys
import uuid
from pathlib import Path

import psycopg
import pytest

from db.tests.test_registry_costs_rights import new_chat
from db.tests.test_request_record import begin, db, delegate, rest, team  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / 'backend') not in sys.path:
    sys.path.insert(0, str(ROOT / 'backend'))
COLUMNS = ['user_id', 'person_id', 'seq', 'kind', 'ref', 'chat', 'created_at']
BLIND_KINDS = {'work.items', 'costs.charges'}


def notes(c, ws, person, after: int = 0) -> list[tuple]:
    """A person's notes above `after` as the database holds them (owner's view, no row rule): (seq, kind, ref, chat)."""
    return [(r[0], r[1], str(r[2]) if r[2] else None, str(r[3]) if r[3] else None) for r in c.execute(
        'select seq, kind, ref, chat from public.kalmex_live_notes where user_id = %s and person_id = %s and seq > %s '
        'order by seq', (ws, person.user_id, after)).fetchall()]


def mark(c, ws, person) -> int:
    got = c.execute('select seq from kalmex_private.live_marks where user_id = %s and person_id = %s',
                    (ws, person.user_id)).fetchone()
    return int(got[0]) if got else 0


def marks(c, ws, *people) -> dict:
    return {p.user_id: mark(c, ws, p) for p in people}


@pytest.fixture(scope='module')
def live(team):
    t = team
    s = t['s']
    return {**t, 'a_chat': new_chat(s, t['owner'], t['ws']), 'b_chat': new_chat(s, t['member'], t['ws']),
            'shared_chat': new_chat(s, t['owner'], t['ws'])}


# ------------------------------------------------------------------ case 1: audience

def test_case1_a_private_chat_writes_for_its_reader_and_blind_notes_for_admins(live):
    t = live
    s, ws, a, b, c_admin = t['s'], t['ws'], t['owner'], t['member'], t['admin']
    with db(s) as c:
        before = marks(c, ws, a, b, c_admin)
        rid, _ = begin(c, a, ws, t['a_chat'], 'Plan the spring catalogue')
        a_new = notes(c, ws, a, before[a.user_id])
        assert [(k, ref, chat) for _, k, ref, chat in a_new] == [('chats.requests', rid, t['a_chat'])], a_new      # one message, one note
        assert notes(c, ws, b, before[b.user_id]) == [] and notes(c, ws, c_admin, before[c_admin.user_id]) == []
        # numbered per person, from the mark on, without a gap
        assert [n[0] for n in a_new] == list(range(before[a.user_id] + 1, before[a.user_id] + 1 + len(a_new)))

        # work in A's private chat: A gets work.items with its id; admin C (not a reader) gets it blind; B nothing
        before = marks(c, ws, a, b, c_admin)
        out = delegate(c, a, ws, rid, 'Catalogue research', kind='quick', executor='inline')
        wid = out['work_item_id']
        a_work = [n for n in notes(c, ws, a, before[a.user_id]) if n[1] == 'work.items']
        assert a_work and all(ref == wid and chat == t['a_chat'] for _, _, ref, chat in a_work), a_work
        c_new = notes(c, ws, c_admin, before[c_admin.user_id])
        assert c_new and {k for _, k, _, _ in c_new} <= BLIND_KINDS and 'work.items' in {k for _, k, _, _ in c_new}
        assert all(ref is None and chat is None for _, _, ref, chat in c_new), c_new
        assert notes(c, ws, b, before[b.user_id]) == []

        # work in B's private chat: the owner A and admin C get it blind, B in full
        before = marks(c, ws, a, b, c_admin)
        brid, _ = begin(c, b, ws, t['b_chat'], 'My own private question')
        bout = delegate(c, b, ws, brid, 'Private research', kind='quick', executor='inline')
        for admin_like in (a, c_admin):
            got = notes(c, ws, admin_like, before[admin_like.user_id])
            assert got and {k for _, k, _, _ in got} <= BLIND_KINDS, got
            assert all(ref is None and chat is None for _, _, ref, chat in got), got
            assert sum(1 for n in got if n[1] == 'work.items') == sum(
                1 for n in notes(c, ws, b, before[b.user_id]) if n[1] == 'work.items')
        b_work = [n for n in notes(c, ws, b, before[b.user_id]) if n[1] == 'work.items']
        assert b_work and all(ref == bout['work_item_id'] and chat == t['b_chat'] for _, _, ref, chat in b_work)


# ------------------------------------------------------------------ case 2: shared, then private again

def test_case2_a_shared_chat_reaches_every_member_and_unsharing_stops_and_hides(live):
    t = live
    s, ws, a, b, c_admin, cid = t['s'], t['ws'], t['owner'], t['member'], t['admin'], t['shared_chat']
    r = s.call('POST', f'/history/threads/{cid}/share', a.token, ws, json={'shared': True})
    assert r.status_code == 200, r.text
    with db(s) as c:
        before = marks(c, ws, a, b, c_admin)
        rid, _ = begin(c, a, ws, cid, 'A shared question for the team')
        for p in (a, b, c_admin):
            got = notes(c, ws, p, before[p.user_id])
            assert ('chats.requests', rid, cid) in {(k, ref, chat) for _, k, ref, chat in got}, (p.email, got)
        # B reads its own note of the shared chat through the data API with its own token
        mine = rest(s, b, ws, f'kalmex_live_notes?chat=eq.{cid}&select=seq,kind,ref,chat')
        assert mine.status_code == 200 and any(n['ref'] == rid for n in mine.json()), mine.text[:300]
        b_shared = [n for n in notes(c, ws, b, 0) if n[3] == cid]
        assert b_shared
        before_unshare = marks(c, ws, a, b, c_admin)

    r = s.call('POST', f'/history/threads/{cid}/share', a.token, ws, json={'shared': False})
    assert r.status_code == 200, r.text
    with db(s) as c:
        for p in (b, c_admin):
            received = notes(c, ws, p, before_unshare[p.user_id])
            assert [(kind, ref, chat) for _, kind, ref, chat in received] == [('chats.chats', None, None)]
        before = marks(c, ws, a, b, c_admin)
        rid2, _ = begin(c, a, ws, cid, 'Private again')
        assert notes(c, ws, b, before[b.user_id]) == [] and notes(c, ws, c_admin, before[c_admin.user_id]) == []
        assert ('chats.requests', rid2, cid) in {(k, ref, chat) for _, k, ref, chat in notes(c, ws, a, before[a.user_id])}
        # B's notes of that chat are still stored, and the row rule no longer returns them
        assert [n for n in notes(c, ws, b, 0) if n[3] == cid] == b_shared
    hidden = rest(s, b, ws, f'kalmex_live_notes?chat=eq.{cid}&select=seq')
    assert hidden.status_code == 200 and hidden.json() == [], hidden.text[:300]
    everything = rest(s, b, ws, 'kalmex_live_notes?select=seq,chat&limit=10000')
    assert everything.status_code == 200 and everything.json() and all(n['chat'] != cid for n in everything.json())


# ------------------------------------------------------------------ a note only where a list has changed (25 Dec 2026)

def test_a_list_is_told_only_of_its_own_changes(live):
    t = live
    s, ws, a, b, c_admin, cid = t['s'], t['ws'], t['owner'], t['member'], t['admin'], t['a_chat']
    with db(s) as c:
        def told(statement, *args, person=a):
            before = mark(c, ws, person)
            c.execute(statement, args)
            return [(kind, ref, chat) for _, kind, ref, chat in notes(c, ws, person, before)]
        chat = 'update public.kalmex_chat_directory set {} where id = %s'
        assert told(chat.format('last_message_at = now(), updated_at = now()'), cid) == []       # what a message does to it
        assert told(chat.format("title = 'Catalogue', title_custom = true"), cid) == [('chats.chats', cid, cid)]
        assert told(chat.format("title = 'Spring catalogue'"), cid) == [('chats.chats', cid, cid)]
        assert told(chat.format("summary = 'About the catalogue'"), cid) == [('chats.chats', cid, cid)]

        # a background job: its beginning, a wait, its end; never the steps, the money it holds or its lease in between
        rid, _ = begin(c, a, ws, cid, 'Compare two ovens')
        jid = str(uuid.uuid4())
        assert told('insert into public.kalmex_mind_jobs (id, user_id, conversation_id, author_id, request_id, title, goal, limit_usd) '
                    "values (%s, %s, %s, %s, %s, 'Two ovens', 'Compare two ovens', 1)", jid, ws, cid, a.user_id, rid) == [('work.items', jid, cid)]
        job = 'update public.kalmex_mind_jobs set {} where id = %s'
        assert told(job.format("found = '[{}]', cost_usd = 0.1, updated_at = now(), lease_until = now()"), jid) == []
        assert told(job.format('waiting = \'["a card"]\''), jid) == [('work.items', jid, cid)]
        before = mark(c, ws, c_admin)
        assert told(job.format("state = 'done', result = 'The first one'"), jid) == [('work.items', jid, cid)]
        assert [n[1:] for n in notes(c, ws, c_admin, before)] == [('work.items', None, None)]       # an admin outside the chat
        assert told(job.format('seen_at = now()'), jid) == []

        # what a call said of a key, for every member; the time of the last good call is no news
        health = 'update public.ai_provider_health set {} where user_id = %s and provider = \'google\''
        key = [('connections.keys', None, None)]
        assert told("insert into public.ai_provider_health (user_id, provider, state) values (%s, 'google', 'ok')", ws, person=b) == key
        assert told(health.format('at = now()'), ws) == []
        assert told(health.format("state = 'no_credit'"), ws) == key
        assert told("delete from public.ai_provider_health where user_id = %s and provider = 'google'", ws) == key
        assert told("insert into public.kalmex_local_models (user_id, person_id, address) values (%s, %s, 'http://localhost:11434')", ws, a.user_id) == key

        # words of a chat that are hidden since a forget stand in none of its lists any more
        assert {kind for kind, _, _ in told('select kalmex_private.memory_hidden_note(%s, %s)', ws, cid)} == {'chats.chats', 'actions.waiting', 'work.items'}


# ------------------------------------------------------------------ case 3: shape

def test_case3_a_note_has_seven_columns_a_known_kind_and_a_blind_row_names_nothing(live):
    t = live
    with db(t['s']) as c:
        cols = [r[0] for r in c.execute(
            "select column_name from information_schema.columns where table_schema = 'public' "
            "and table_name = 'kalmex_live_notes' order by ordinal_position").fetchall()]
        assert cols == COLUMNS
        person = str(uuid.uuid4())
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("insert into public.kalmex_live_notes (user_id, person_id, seq, kind) values (%s, %s, 1, 'chats.titles')",
                      (t['ws'], person))
        with pytest.raises(psycopg.errors.CheckViolation):     # a blind row (no chat) of a chat's kind with a ref
            c.execute("insert into public.kalmex_live_notes (user_id, person_id, seq, kind, ref) values "
                      "(%s, %s, 1, 'work.items', %s)", (t['ws'], person, str(uuid.uuid4())))
        known = {r[0] for r in c.execute('select kind from kalmex_private.live_kinds').fetchall()}
        for kind in sorted(known):         # every kind of live_kinds passes the check (blind: no ref, no chat)
            with c.transaction():
                c.execute('insert into public.kalmex_live_notes (user_id, person_id, seq, kind) values (%s, %s, 1, %s)',
                          (t['ws'], person, kind))
                raise psycopg.Rollback()


# ------------------------------------------------------------------ case 8: retention

def test_case8_the_purge_drops_old_notes_and_a_deleted_accounts_marks_and_keeps_every_other_mark(live):
    from services.background import housekeeping
    from services.supabase_client import service_scope
    t = live
    s, ws = t['s'], t['ws']
    person = s.sign_up().user_id          # a person with an account: his old notes go, his mark stays
    gone = str(uuid.uuid4())              # an id with no account (a deleted account): its notes and mark go
    with db(s) as c:
        for who in (person, gone):
            for seq, age in ((1, '3 hours'), (2, '61 minutes'), (3, '59 minutes'), (4, '1 second')):
                c.execute("insert into public.kalmex_live_notes (user_id, person_id, seq, kind, created_at) values "
                          "(%s, %s, %s, 'team.members', now() - %s::interval)", (ws, who, seq, age))
            c.execute('insert into kalmex_private.live_marks (user_id, person_id, seq) values (%s, %s, 4)', (ws, who))
        marks_kept = c.execute('select m.user_id, m.person_id, m.seq, m.at from kalmex_private.live_marks m '
                               'where exists (select 1 from auth.users u where u.id = m.person_id) order by 1, 2').fetchall()
        assert any(str(m[1]) == str(person) for m in marks_kept)
        assert c.execute("select count(*) from public.kalmex_live_notes where created_at < now() - interval '1 hour'"
                         ).fetchone()[0] >= 4
    # a person cannot call the purge (the job worker's own function)
    rr = rest(s, t['owner'], ws, 'rpc/kalmex_live_notes_purge', method='POST', json={'p_keep_seconds': 60})
    assert rr.status_code in (401, 403, 404), rr.text[:200]
    housekeeping._live_notes_last.clear()
    with service_scope('job:housekeeping'):
        purged = asyncio.run(housekeeping.purge_live_notes())
        again = asyncio.run(housekeeping.purge_live_notes())       # within 5 minutes: not due
    assert purged >= 6 and again == 'not due'
    with db(s) as c:
        def left(who):
            return [r[0] for r in c.execute('select seq from public.kalmex_live_notes where person_id = %s order by seq',
                                            (who,)).fetchall()]
        assert left(person) == [3, 4]
        assert left(gone) == []
        assert c.execute("select count(*) from public.kalmex_live_notes where created_at < now() - interval '1 hour'"
                         ).fetchone()[0] == 0
        # every mark of a person with an account is unchanged; the deleted account's is gone, and no other mark
        assert c.execute('select user_id, person_id, seq, at from kalmex_private.live_marks order by 1, 2').fetchall()             == marks_kept


# ------------------------------------------------------------------ case 9: guards (no database)

def _guard():
    from services.registry import guard
    return guard


def _copy_repo(tmp_path: Path) -> Path:
    root = tmp_path / 'repo'
    shutil.copytree(ROOT / 'supabase' / 'migrations', root / 'supabase' / 'migrations')
    return root


def test_case9_the_live_guards_pass_on_the_repository():
    guard = _guard()
    reg = guard.load()
    assert guard.g13(reg) == [] and guard.g14(reg) == [] and guard.g16() == [] and guard.g17(reg) == []


@pytest.mark.needs_source('tools/guards/import_graph.py')
def test_case9_the_whole_registry_guard_passes_on_the_repository():
    guard = _guard()
    problems, report = guard.check()
    assert problems == [] and report['live_kinds'] == 12


@pytest.mark.needs_source('supabase/migrations/20261124130000_live_notes.sql')
def test_case9_g13_the_seed_equals_stores_json(tmp_path):
    guard = _guard()
    reg = copy.deepcopy(guard.load())
    work = reg['items']['work.items']          # an item since S18 - REGISTRY-SLICE-2 (an open entry before)
    work['live']['from'].append({'event': 'output.added', 'ref': 'data.work_item_id'})   # not seeded
    assert any('do not seed' in p for p in guard.g13(reg))
    reg = copy.deepcopy(guard.load())
    del reg['items']['costs.cap']['live']
    assert any('no `live` field' in p for p in guard.g13(reg))
    root = _copy_repo(tmp_path)
    f = root / 'supabase' / 'migrations' / '20261124130000_live_notes.sql'
    f.write_text(f.read_text(encoding='utf-8').replace("  ('work.step', 'work.items', 'data.work_item_id', 'conversation_id'),\n", ''),
                 encoding='utf-8')
    assert any("('work.step', 'work.items'" in p for p in guard.g13(guard.load(), root))


def test_case9_g13_a_step_that_takes_sources_away_is_read_as_written(tmp_path):
    guard = _guard()
    root = _copy_repo(tmp_path)
    (root / 'supabase' / 'migrations' / '29991231000000_plant.sql').write_text(
        "delete from kalmex_private.live_sources where (source, kind) in (('receipt.recorded', 'actions.done'));\n", encoding='utf-8')
    found = [p for p in guard.g13(guard.load(), root) if 'live_sources' in p]
    assert len(found) == 1 and "('receipt.recorded', 'actions.done'" in found[0] and 'do not seed' in found[0], found


def test_case9_g14_every_durable_type_is_mapped_or_transcript_only():
    guard = _guard()
    reg = copy.deepcopy(guard.load())
    del reg['live']['transcript_only']['notice']
    assert any(p.startswith('G14 notice') for p in guard.g14(reg))


def test_case9_g16_a_note_has_no_data_column(tmp_path):
    guard = _guard()
    root = _copy_repo(tmp_path)
    (root / 'supabase' / 'migrations' / '29991231000000_plant.sql').write_text(
        'alter table public.kalmex_live_notes add column title text;\n', encoding='utf-8')
    assert any(p.startswith('G16') for p in guard.g16(root))


def test_case9_g17_one_writer_no_write_grant_and_deferred_triggers(tmp_path):
    guard = _guard()
    reg = guard.load()
    root = _copy_repo(tmp_path)
    plant = root / 'supabase' / 'migrations' / '29991231000000_plant.sql'
    plant.write_text('create or replace function kalmex_private.forge() returns void language sql as $$\n'
                     "  insert into public.kalmex_live_notes (user_id, person_id, seq, kind) values (null, null, 1, 'work.items')\n"
                     '$$;\n', encoding='utf-8')
    assert any('kalmex_private.forge' in p for p in guard.g17(reg, root))
    plant.write_text('grant insert on public.kalmex_live_notes to service_role;\n', encoding='utf-8')
    assert any('grant insert' in p for p in guard.g17(reg, root))
    plant.write_text('drop trigger kalmex_live_note on public.kalmex_agent_settings;\n'
                     'create trigger kalmex_live_note after insert or update on public.kalmex_agent_settings\n'
                     '  for each row execute function kalmex_private.live_note_trigger();\n', encoding='utf-8')
    assert any('kalmex_agent_settings.kalmex_live_note' in p and 'deferrable' in p for p in guard.g17(reg, root))
    plant.write_text('drop trigger kalmex_live_note on public.workspace_members;\n', encoding='utf-8')
    assert any('workspace_members: a note source without its note trigger' in p for p in guard.g17(reg, root))
    plant.write_text('drop trigger kalmex_live_note on public.kalmex_chat_directory;\n'
                     'create trigger kalmex_live_note after insert or update or delete on public.kalmex_chat_directory\n'
                     '  for each row execute function kalmex_private.live_registry_note_trigger();\n', encoding='utf-8')
    assert any('kalmex_chat_directory.kalmex_live_note' in p and 'deferrable' in p for p in guard.g17(reg, root))
