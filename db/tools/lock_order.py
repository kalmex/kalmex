"""The lock order of a chat, checked from the migrations (CONTRACT 18.107, design report section 6 A).

    python db/tools/lock_order.py                 # check; exit 1 on any violation
    python db/tools/lock_order.py --map NAME/N     # print the expanded locks of one function (NAME with schema)
    python db/tools/lock_order.py --entries        # list the chat-writing entry points and their paths

The rule, "C-LAST" (design section 3): in one transaction the rows of a chat are locked in this order, and the chat's
advisory lock comes after them:
  1. work items (class item);
  2. their requests, then the caller's own request (class request);
  3. rows owned by a held item or request: leases, plans, reservations, actions, ledger rows, the turn (class owned);
     3a. a turn of a request (the turn and its request share one id) is locked or written only by a transaction that
     already holds that request; classed by the data a statement names: one turn by its id needs
     that request; a set of turns needs the requests of the set, locked first by one statement that takes its ids
     from the turns (`q.id in (select t.id from kalmex_chat_turns t ...)`), and a write of a set is limited to an
     array the transaction filled with the turns it locked (`t.id = any(v_locked)`, CONTRACT 18.110); all the turns
     of a chat need all the requests of that chat (`q.conversation_id = p_chat`); a set the statement itself limits
     to turns without a request (the old chat: `not exists (select 1 from kalmex_requests q where q.id = t.id)`)
     needs none;
  4. then the chat's lock C (pg_advisory_xact_lock(hashtextextended(<chat>, 0))), one chat per transaction;
  5. holding C, the transaction waits for no row of class 1 to 3 again: it locked it before C (the same row, then
     the lock is re-entrant), or it uses skip locked / nowait; the rows written under C are the chat's events and
     the item number rows (class after-chat), which are never touched without C;
  6. item and request rows are locked FOR NO KEY UPDATE, never FOR UPDATE, so a foreign key check (key share) that
     names them never waits.

The class "live, leaf, last": the business's note lock
(pg_advisory_xact_lock(hashtextextended('live:' || <business>, 0))) is the last lock of every transaction. Only the
deferred note trigger takes it, at commit, after everything else the transaction does: a constraint trigger that is
`deferrable initially deferred` is walked at the end of the entry point (once per trigger function), not where its row
is written. Holding it, a transaction waits for nothing and writes nothing but the notes and their marks: no row lock,
no chat lock, no other advisory lock, no write of another table (another business's note lock, taken in business order
by the same writer, is allowed). Every public function is walked for this rule, not only the chat-writing ones.

How it reads the migrations: the latest definition of every function in migration order, the files that wait for the
owner's review in supabase/review/ among them in version order (the schema as it will run after the review, as the
test databases build it with KALMEX_APPLY_REVIEW=1; a guard migration moves an original to kalmex_private, `alter
function ... set schema`), every trigger on a table, and for every entry point
(every function in the public schema, which the guard migrations grant to the signed-in role or to the server) the
statements in order, with the calls to other kalmex functions and the triggers of the rows it writes expanded in
place, and every loop run twice (a loop not bound to one chat may reach another chat in its second round).

Which row a lock takes is followed by name (`select * into w ... where x.id = p_work`, a parameter bound to the
caller's argument, `w.request_id`, a jsonb argument built with `jsonb_build_object('work_item_id', w.id)`), so a
second lock of a row already held is known to be re-entrant (it never waits). One request has at most one work item
(an outcome delegates once), so "the item of request R" and "the item whose request is R" are the same row. A lock
whose row cannot be followed is counted as a new row: the check errs on the side of a wait.

It fails when, for any entry point:
  - a wait for an item, request or owned row follows the chat's lock;
  - an item is waited for after a request was locked;
  - a turn of a request is waited for without that request held (rule 3a);
  - a second chat's lock is waited for in one transaction;
  - an event or number row is written without the chat's lock;
  - `for update` (not `for no key update`) locks kalmex_requests or kalmex_work_items in any function;
  - an entry point writes a chat table and is missing from PATHS (the table of section 2: a new path is classed before
    it merges), or PATHS names a function that writes no chat table any more.
Exceptions only through EXCEPTIONS below, each with its reason and the race test that covers it. One entry, set by
ruling 18.111 (the orchestrator's, not the builder's): the legacy chat delete, until the chat trash task replaces it.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

if __package__ in (None, ''):                     # run as a file (tools/check.py): the repository is the import root
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / 'supabase' / 'migrations'

ITEM, REQUEST, OWNED, CHAT, AFTER = 'item', 'request', 'owned', 'chat', 'after-chat'
TABLE_CLASS = {
    'kalmex_work_items': ITEM,
    'kalmex_requests': REQUEST,
    'front_leases': OWNED, 'leases': OWNED, 'kalmex_work_plans': OWNED, 'work_reservations': OWNED,
    'work_actions': OWNED, 'kalmex_chat_turns': OWNED, 'kalmex_usage_ledger': OWNED, 'kalmex_work_steps': OWNED,
    'kalmex_request_answers': OWNED, 'kalmex_request_outputs': OWNED,
    'kalmex_request_reads': OWNED, 'front_released': OWNED,
    'kalmex_request_events': AFTER, 'work_item_numbers': AFTER,
}
# tables whose writing makes a function a chat path (the ledger alone does not: it is the business's money)
CHAT_TABLES = set(TABLE_CLASS) - {'kalmex_usage_ledger'}

# The table of section 2 of the design report: every entry point that writes in a chat, by its path number there.
# A new function that writes a chat table is classed here (and gets a driver in db/tests/test_chat_lock_order_db.py)
# before it merges.
PATHS: dict[str, str] = {
    'public.kalmex_mind_action_event/5': 'record a card event in its chat',
    'public.kalmex_mind_answered/3': 'close a question with the next request',
    'public.kalmex_mind_document/5': 'keep a document on its request',
    'public.kalmex_mind_keep/4': 'keep the private steps of a reply',
    'public.kalmex_mind_job_end/5': 'the end of a background job: a message Kalmex began, with its answer',
    'public.kalmex_request_begin/6': '1 begin (B3, legacy route)',
    'public.kalmex_front_begin/10': '2 the trip',
    'public.kalmex_front_release/4': '3 front release',
    'public.kalmex_front_beat/4': '4 front beat',
    'public.kalmex_request_outcome/4': '6 leased outcome',
    'public.kalmex_request_outcome_v2/4': '6 leased outcome (S10 - MODEL-SELECTOR-M3-FIX: it stamps the models of the work item)',
    'public.kalmex_request_outcome_v3/5': '6 leased outcome (S10 - MODELS-DEFAULT-UNAVAILABLE)',
    'public.kalmex_request_outcome_v4/5': '6 leased outcome (S10 - MODELS-FALLBACK-ALLOWANCE)',
    'public.kalmex_request_fail/4': '7 leased fail',
    'public.kalmex_request_live/7': '8 leased live words',
    'public.kalmex_front_tap_v2/5': '9 the tap',
    'public.kalmex_request_outcome/3': '10 legacy outcome',
    'public.kalmex_request_answer/3': '11 legacy answer',
    'public.kalmex_request_fail/3': '12 legacy fail',
    'public.kalmex_request_live/5': '13 legacy live words',
    'public.kalmex_request_routing_add/3': '13 routing add',
    'public.kalmex_request_timing_add/3': '13 timing add',
    'public.kalmex_request_event/5': '14 request event',
    'public.kalmex_request_note/5': '14 request note (S18 - REGISTRY-SLICE-1: a slip record or a price mark, leased)',
    'public.kalmex_request_event_v2/6': '14 request event that names its own id (S18.320)',
    'public.kalmex_request_note_v2/6': '14 request note that names its own id (S18.320)',
    'public.kalmex_request_receipt_record/9': '14 receipt record',
    'public.kalmex_request_output_add/3': '15 output add',
    'public.kalmex_request_output_put/3': '15 output add with the stop rule (S18 - WORK-HANDOFF-S1-FIX)',
    'public.kalmex_work_made_save/4': '15 a document a work made, under its lease (S18 - WORK-HANDOFF-S1-FIX)',
    'public.kalmex_work_stop/2': '16 Stop',
    'public.kalmex_work_stop_v2/2': '16 Stop',
    'public.kalmex_work_model_access/8': '16 Stop when the leased work uses a forgotten source',
    'public.kalmex_work_stop_if_forgotten/2': '16 Stop before the author approves a forgotten work',
    'public.kalmex_work_forget_sweep/0': '23 sweep one forgotten item through Stop',
    'public.kalmex_work_stop_ref/2': '16 Stop by reference',
    'public.kalmex_work_steer/3': '17 steer',
    'public.kalmex_work_steer/4': '17 steer (with the request of the note)',
    'public.kalmex_research_keep/6': '15 the research of a request, written by the server',
    'public.kalmex_work_wake/3': '17 wake',
    'public.kalmex_work_update/4': '18 engine update',
    'public.kalmex_work_checkpoint_save/4': '18 stop-fenced checkpoint',
    'public.kalmex_work_checkpoint_save_v2/5': '18 stop-fenced checkpoint with its save number (S18.320)',
    'public.kalmex_work_step_reads/5': '18 stop-fenced reads of a step (S18 - LONG-WORK-STEP-READS)',
    'public.kalmex_work_plan_propose/4': '19 plan propose (four arguments, the live release)',
    'public.kalmex_work_plan_propose/5': '19 plan propose (previous release)',
    'public.kalmex_work_plan_propose_v2/5': '19 plan propose',
    'public.kalmex_work_plan_decide/4': '19 plan decide',
    'public.kalmex_work_plan_decide_v2/4': '19 plan decide',
    'public.kalmex_work_plan_edit/3': '19 plan edit',
    'public.kalmex_work_plan_keep/4': '19 plan keep',
    'public.kalmex_work_info_answer/3': '19 info answer',
    'public.kalmex_work_info_answer_v2/4': '19 info answer, naming the plan version it answers (S14 - PLAN-WAITING-STATES)',
    'public.kalmex_work_pause/2': '19 pause',
    'public.kalmex_work_resume/2': '19 resume',
    'public.kalmex_work_resume_v2/2': '19 resume, clearing the pause reason (S18 - REGISTRY-SLICE-3-FIX)',
    'public.kalmex_work_hold/3': '19 hold for Pause all, under the engine lease (S18 - REGISTRY-SLICE-3)',
    'public.kalmex_work_resume_held/1': '19 one held item goes on after Resume all (S18 - REGISTRY-SLICE-3)',
    'public.kalmex_work_answer/4': '20 engine answer',
    'public.kalmex_work_answer_v2/4': '20 engine answer with settled cost',
    'public.kalmex_work_reserve/5': '21 reserve (previous release)',
    'public.kalmex_work_reserve_v2/5': '21 reserve',
    'public.kalmex_work_reserve/4': '21 reserve (four arguments)',
    'public.kalmex_work_settle/5': '21 settle (five arguments, the live release)',
    'public.kalmex_work_settle/6': '21 settle',
    'public.kalmex_work_action_claim/5': '21 action claim',
    'public.kalmex_work_action_claim_v2/5': '21 action claim, refused after a stop (S18 - WORK-HANDOFF-S1-FIX2)',
    'public.kalmex_work_action_close/6': '21 action close',
    'public.kalmex_lease_take/5': '22 lease take',
    'public.kalmex_lease_beat/4': '22 lease beat',
    'public.kalmex_lease_release/4': '22 lease release',
    'public.kalmex_work_sweep/0': '23 sweep',
    'public.kalmex_work_sweep/1': '23 sweep',
    'public.kalmex_work_sweep/2': '23 sweep',
    'public.kalmex_work_sweep_v2/2': '23 sweep with settled cost',
    'public.kalmex_old_work_end/1': '23 the end of work an earlier version left waiting',
    'public.kalmex_chat_release_turns/2': '25 old chat release',
    'public.kalmex_chat_delete/2': '26 legacy chat delete',
    # the live forget and card signature stay untouched until the contract release
    'public.kalmex_fact_forget/2': '31 a stated fact forgotten: its words leave the turns of the business (rows only)',
    'public.kalmex_fact_forget_card/4': '31 a stated fact forgotten from its card (rows only)',
    'public.kalmex_fact_forget_v2/2': '31 a stated fact forgotten from the Facts window',
    'public.kalmex_fact_forget_card/2': '31 a stated fact forgotten from its approved card',
    'public.kalmex_fact_forget_finish/2': '31 finish a pending forget and append its chat events',
    'public.kalmex_fact_forget_soft/4': '31 a stated fact put aside, its marks on the turns that used it',
    'public.kalmex_fact_restore/4': '31 a stated fact taken back into use',
    'public.kalmex_mind_facts_back/3': '31 the facts of one forget taken back into use together',
    'public.kalmex_fact_remember/3': '31 a fact stated in a message; one it replaces hides what was read from it',
    'public.kalmex_fact_remember_v2/3': '31 a fact stated in a message, answer rules included',
    'public.kalmex_fact_correct/5': '31 a fact corrected on the Facts window',
    'public.kalmex_fact_confirm/2': '31 a waiting fact confirmed; it may replace one in force',
    'public.kalmex_fact_undo/2': '31 a remembered fact undone from the chat',
    'public.kalmex_chat_reveal_put/5': '32 the single-use numbers of an answer the person may show',
    # seen since Guard round 5: through a trigger on a table that is not a chat table, and through an
    # unqualified call
    'public.kalmex_agent_receipt_record/7': '32 an agent receipt (server): its trigger opens an automatic action in its '
                                            'turn and closes stale claimed turns of the business',
    # the chat trash: the mark that replaces the legacy delete, its undo, the final erase, the
    # outbox send fence, and the paths the late-write trigger (reject_erased_chat_insert, supabase/review) makes chat
    # paths: it takes the chat's lock inside their insert, after every row they lock
    'public.kalmex_chat_trash/2': '33 chat trash: the chat lock, then its trash row (a mark; nothing deleted, no row of '
                                  'class 1 to 3 locked)',
    'public.kalmex_chat_restore/2': '33 chat restore: the chat lock, then its trash row',
    'public.kalmex_chat_erase/2': '34 final erase: the chat\'s items, requests and outbox rows nowait, the chat lock '
                                  'last; under it items, requests and turns again nowait, then the rows they own',
    'public.kalmex_outbox_claim/3': '35 outbox claim (server): its outbox row, then the lock of the chat that row names',
    'public.kalmex_research_save/5': '36 research record (server): its insert takes the chat lock in the late-write '
                                     'trigger, nothing locked after',
    'public.commit_kalmex_work_context/8': '37 shared work record: its work row, then the chat lock in the late-write '
                                           'trigger of its insert',
    'public.commit_shared_work/10': '37 shared work commit: its work row and job, then the chat lock in the late-write '
                                    'trigger of the record\'s insert',
    'public.kalmex_chat_approval_propose/8': '39 a card asked by a work: the work item, then its new card (S18.343)',
    'public.kalmex_chat_approval_propose_v2/8': '39 a card asked by a work: the work item, then its new card (S18.343)',
    'public.settle_kalmex_usage/9': '38 a charge corrected once (server): the work item of a linked charge, then its '
                                    'ledger row, as the work\'s own close takes them (S10.31)',
}

# Exceptions: {entry point: (reason, the race test that covers it)}. Exactly one, set by ruling 18.111 (ruling 18.107
# point 4 made the list empty; 18.111 overrules it for this entry only). db/tests/test_lock_order_static.py fails when a
# second entry appears, and when this one is no longer needed (the function gone, or no longer deleting turns itself).
EXCEPTIONS: dict[str, tuple[str, str]] = {
    'public.kalmex_chat_delete/2': (
        'physical delete of a whole chat cannot follow C-LAST with lock lines alone; replaced by the chat trash task; '
        'CONTRACT 18.111. The three measured cycles (round 4d, the relock built and taken back):\n'
        'A: the delete holds the chat list row (its first lock) and waits for the chat lock; an old chat begin holds '
        'the chat lock and its turn trigger updates that list row.\n'
        'B: the delete holds the chat requests FOR UPDATE and waits for the chat lock; a writer holding the chat lock '
        'takes a foreign key share on one of them (an event, a begin); with FOR NO KEY UPDATE the cascade upgrades '
        'after the chat lock and waits for an origin key share taken before it.\n'
        'C: a fact forget has deleted the stated facts and waits for a chat request the delete holds; the delete '
        'sets those facts\' source turn to null and waits for the forget.',
        'db/tests/test_chat_lock_order_db.py::test_matrix_every_pair (KALMEX_LOCK_MATRIX_ONLY=kalmex_chat_delete; '
        'its pairs carried, written down)'),
}

SKIP_CALLS = {'require_chat_access', 'require_workspace_access', 'event_text', 'require_ids_in_workspace',
              'require_ids_present', 'signed_in_person', 'work_state_data', 'lease_serves', 'work_check_inputs',
              'requested_workspace', 'my_workspaces', 'own_chats', 'flag_on', 'second_step_ok', 'my_role',
              'role_rank', 'require_role', 'trusted_caller', 'work_plan_data', 'work_money_keys', 'work_estimate',
              'work_closing', 'work_ceil05', 'work_call_amount', 'work_plan_steps', 'turn_session_ended',
              'request_writer_gone', 'front_form_open', 'may_stop', 'work_charged', 'work_changed',
              'work_approval_pending', 'request_auto_ok'}


# ---------------------------------------------------------------- reading the migrations

def _strip_comments(text: str) -> str:
    out, i, n, quote = [], 0, len(text), False
    while i < n:
        c = text[i]
        if c == "'":
            quote = not quote
            out.append(c)
        elif not quote and c == '-' and text.startswith('--', i):
            j = text.find('\n', i)
            i = n if j < 0 else j
            continue
        else:
            out.append(c)
        i += 1
    return ''.join(out)


def _close_paren(text: str, start: int) -> int:
    depth, quote = 0, False
    for i in range(start, len(text)):
        c = text[i]
        if c == "'":
            quote = not quote
        elif not quote and c == '(':
            depth += 1
        elif not quote and c == ')':
            depth -= 1
            if depth == 0:
                return i
    return -1


def _split_top(text: str, sep: str = ',') -> list[str]:
    parts, depth, quote, cur = [], 0, False, []
    for c in text:
        if c == "'":
            quote = not quote
        elif not quote and c in '([':
            depth += 1
        elif not quote and c in ')]':
            depth -= 1
        if c == sep and depth == 0 and not quote:
            parts.append(''.join(cur))
            cur = []
        else:
            cur.append(c)
    if ''.join(cur).strip():
        parts.append(''.join(cur))
    return parts


def _arg_names(args: str) -> list[str]:
    names = []
    for a in _split_top(args):
        toks = a.strip().split()
        if toks and toks[0].lower() in ('in', 'out', 'inout', 'variadic'):
            toks = toks[1:]
        names.append(toks[0].lower() if toks else '')
    return names


HEAD = re.compile(r'create\s+(?:or\s+replace\s+)?function\s+((?:public|kalmex_private)\.\w+)\s*\(', re.I)
ALTER_SCHEMA = re.compile(r'alter\s+function\s+(public\.\w+)\s*\(', re.I)
DROP_FN = re.compile(r'drop\s+function\s+(?:if\s+exists\s+)?((?:public|kalmex_private)\.\w+)\s*\(', re.I)
TRIGGER = re.compile(r'create\s+(?:or\s+replace\s+)?(?:constraint\s+)?trigger\s+(\w+)\s+(before|after)\s+(.*?)\s+on\s+'
                     r'(?:public\.|kalmex_private\.)?(\w+)\b(.*?)execute\s+(?:function|procedure)\s+'
                     r'((?:public|kalmex_private)\.\w+)\s*\(', re.I | re.S)
# a constraint trigger that runs at commit: walked at the end of the entry point, not in place
DEFERRED = re.compile(r'\s*create\s+constraint\s+trigger\b.*?\binitially\s+deferred\b', re.I | re.S)
# the business's note lock (the class "live, leaf, last") and the only tables written under it
LIVE_KEY = re.compile(r"'live:'", re.I)
LIVE_TABLES = {'kalmex_live_notes', 'live_marks'}
DROP_TRIGGER = re.compile(r'drop\s+trigger\s+(?:if\s+exists\s+)?(\w+)\s+on\s+(?:public\.|kalmex_private\.)?(\w+)', re.I)


@dataclass
class Fn:
    key: str            # schema.name/nargs
    file: str
    params: list[str]
    body: str           # lower case, comments removed
    full: str           # the create statement as written (for the for-update scan)
    search_path: tuple = ()   # the schemas an unqualified call resolves in (`set search_path = public`)


@dataclass
class Schema:
    fns: dict[str, Fn] = field(default_factory=dict)
    # (table, name) -> (before or after, events, function, has a when condition, the when condition, runs at commit)
    triggers: dict[tuple[str, str], tuple[str, str, str, bool, str, bool]] = field(default_factory=dict)

    def find(self, name: str, nargs: int) -> Fn | None:
        key = f'{name}/{nargs}'
        if key in self.fns:
            return self.fns[key]
        cands = sorted((f for k, f in self.fns.items() if k.rsplit('/', 1)[0] == name and int(k.rsplit('/', 1)[1]) >= nargs),
                       key=lambda f: int(f.key.rsplit('/', 1)[1]))
        return cands[0] if cands else None


def migration_files(folder: Path = MIGRATIONS) -> list[Path]:
    """The migrations of a folder and, beside it, the files waiting for review (`review/` next to `migrations/`), in
    version order (S14 - CHAT-TRASH-MERGE: the chat trash's late-write triggers wait there, and they take the chat's
    lock inside the inserts of other paths), and the next release's files the test clusters apply
    (db/migrate.py NEXT_RELEASE_TESTED, S14 - CHAT-TRASH-LAND). A copy of the source without the oldest files has the
    start file in their place: it holds the last definition of everything up to its version."""
    review = folder.parent / 'review'
    files = list(folder.glob('*.sql')) + (list(review.glob('*.sql')) if review.is_dir() else [])
    start = sorted((ROOT / 'supabase' / 'baseline').glob('*.json'))[-1]
    covered, here = json.loads(start.read_text(encoding='utf-8'))['files'], {f.name for f in files}
    if covered[0] not in here and here & set(covered):
        files = [start.with_suffix('.sql')] + [f for f in files if f.name not in set(covered)]
    from db.migrate import NEXT_RELEASE_TESTED      # the same next-release folders the test clusters apply
    files += [p for d in NEXT_RELEASE_TESTED for p in (folder.parent.parent / d).glob('*.sql')]
    return sorted(files, key=lambda f: f.name)


COMPARED = re.compile(r"\(((?:new|old)\.\w+ (?:=|<>|is (?:not )?(?:null|distinct from))(?: (?:'[^']*'|(?:new|old)\.\w+))?)\)")


def _plain_condition(when: str) -> str:
    """A trigger's condition as a person writes it. The start file has PostgreSQL's own spelling: a cast on every text
    and brackets around every comparison, `((new.type = 'x'::text) and (...))`."""
    cond = re.sub(r"::text\b(?!\[)", '', ' '.join(when.lower().split()))
    while (shorter := COMPARED.sub(r'\1', cond[1:-1])) != cond[1:-1]:      # the outer brackets stay
        cond = cond[0] + shorter + cond[-1]
    return cond


def read_schema(folder: Path = MIGRATIONS) -> Schema:
    s = Schema()
    for f in migration_files(folder):
        raw = f.read_text(encoding='utf-8')
        events = []
        for m in HEAD.finditer(raw):
            events.append((m.start(), 'create', m))
        for m in ALTER_SCHEMA.finditer(raw):
            events.append((m.start(), 'alter', m))
        for m in DROP_FN.finditer(raw):
            events.append((m.start(), 'drop', m))
        for m in TRIGGER.finditer(raw):
            events.append((m.start(), 'trigger', m))
        for m in DROP_TRIGGER.finditer(raw):
            events.append((m.start(), 'droptrigger', m))
        for _, kind, m in sorted(events, key=lambda e: e[0]):
            if kind == 'create':
                end = _close_paren(raw, m.end() - 1)
                args = raw[m.end():end]
                dm = re.search(r'\bas\s+(\$\w*\$)', raw[end:end + 4000], re.I)
                if not dm:
                    continue
                tag = dm.group(1)
                bstart = end + dm.end()
                bend = raw.find(tag, bstart)
                params = _arg_names(args) if args.strip() else []
                key = f'{m.group(1).lower()}/{len(params)}'
                sp = re.search(r'\bset\s+search_path\s*(?:=|to)\s*(.*?)\s*$', raw[end:end + dm.start()], re.I | re.S)
                # `set search_path = public` or `to 'public', 'extensions'` (quotes as Postgres prints them)
                path = tuple(x.strip().strip('\'"').lower() for x in sp.group(1).split(',')
                             if x.strip().strip('\'"')) if sp else ('public',)
                s.fns[key] = Fn(key, f.name, params, _strip_comments(raw[bstart:bend]).lower(),
                                raw[m.start():bend + len(tag)], path)
            elif kind in ('alter', 'drop'):
                end = _close_paren(raw, m.end() - 1)
                args = raw[m.end():end]
                tail = raw[end:end + 80].lower()
                nargs = len(_split_top(args)) if args.strip() else 0
                name = m.group(1).lower()
                key = f'{name}/{nargs}'
                if kind == 'drop':
                    s.fns.pop(key, None)
                elif re.match(r'\)\s*set\s+schema\s+kalmex_private', tail) and key in s.fns:
                    fn = s.fns.pop(key)
                    newkey = 'kalmex_private.' + key.split('.', 1)[1]
                    fn.key = newkey
                    s.fns[newkey] = fn
            elif kind == 'trigger':
                wm = re.search(r'\bwhen\s*(\(.*\))', m.group(5), re.I | re.S)
                s.triggers[(m.group(4).lower(), m.group(1).lower())] = (
                    m.group(2).lower(), m.group(3).lower(), m.group(6).lower(), bool(re.search(r'\bwhen\b', m.group(5), re.I)),
                    _plain_condition(wm.group(1)) if wm else '', bool(DEFERRED.match(m.group(0))))
            else:
                s.triggers.pop((m.group(2).lower(), m.group(1).lower()), None)
    return s


# ---------------------------------------------------------------- the body as a tree: statements, loops, branches

def _scan_kw(text: str, kws: tuple[str, ...]) -> tuple[int, int, str] | None:
    """The first of kws as a word at parenthesis depth 0, outside quotes and outside `case ... end`."""
    depth, quote, case = 0, False, 0
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "'":
            quote = not quote
        elif not quote:
            if c == '(':
                depth += 1
            elif c == ')':
                depth -= 1
            elif c.isalpha() and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] in '_.$')):
                j = i
                while j < n and (text[j].isalnum() or text[j] == '_'):
                    j += 1
                word = text[i:j]
                if depth == 0:
                    if word == 'case':
                        case += 1
                    elif word == 'end' and case:
                        case -= 1
                    elif case == 0 and word in kws:
                        return i, j, word
                i = j
                continue
        i += 1
    return None


_PARSED: dict = {}


def parse_body(body: str) -> list:
    if body not in _PARSED:
        _PARSED[body] = _parse_body(body)
    return _PARSED[body]


def _parse_body(body: str) -> list:
    """('stmt', text) | ('loop', header, items) | ('if', [items, ...], has_else)."""
    pieces, cur, quote, depth = [], [], False, 0
    for c in body:
        if c == "'":
            quote = not quote
        elif not quote and c == '(':
            depth += 1
        elif not quote and c == ')':
            depth -= 1
        if c == ';' and not quote and depth == 0:
            pieces.append(''.join(cur))
            cur = []
        else:
            cur.append(c)
    pieces.append(''.join(cur))
    root: list = []
    stack: list = [('root', root)]

    def top():
        kind, node = stack[-1]
        if kind == 'if':
            return node[1][-1]
        if kind == 'loop':
            return node[2]
        return node

    for p in pieces:
        text = ' '.join(p.split())
        while text:
            m = re.match(r'(end\s+loop|end\s+if|end\s+case)\b\s*\w*\s*$', text)
            if m:
                want = m.group(1).split()[1]
                for k in range(len(stack) - 1, 0, -1):
                    if stack[k][0] == want:
                        del stack[k:]
                        break
                text = ''
                break
            if re.fullmatch(r'end(\s+\w+)?', text):
                text = ''
                break
            m = re.match(r'(begin|declare)\b\s*', text)
            if m:
                text = text[m.end():]
                continue
            m = re.match(r'exception\s+when\b', text)
            if m:
                t = _scan_kw(text[m.end():], ('then',))
                text = text[m.end() + t[1]:].strip() if t else ''
                continue
            if re.match(r'if\b', text):
                t = _scan_kw(text[2:], ('then',))
                if t:
                    node = ('if', [[]], [False], [text[2:2 + t[0]].strip()])
                    top().append(node)
                    stack.append(('if', node))
                    text = text[2 + t[1]:].strip()
                    continue
            m = re.match(r'elsif\b', text)
            if m and stack[-1][0] == 'if':
                t = _scan_kw(text[5:], ('then',))
                stack[-1][1][1].append([])
                stack[-1][1][3].append(text[5:5 + t[0]].strip() if t else '')
                text = text[5 + t[1]:].strip() if t else ''
                continue
            m = re.match(r'else\b', text)
            if m and stack[-1][0] == 'if':
                stack[-1][1][1].append([])
                stack[-1][1][2][0] = True
                text = text[4:].strip()
                continue
            lm = _scan_kw(text, ('loop',)) if re.match(r'(for|while|foreach|loop)\b', text) else None
            if lm:
                node = ('loop', text[:lm[0]].strip(), [])
                top().append(node)
                stack.append(('loop', node))
                text = text[lm[1]:].strip()
                continue
            top().append(('stmt', text))
            text = ''
    return root


# ---------------------------------------------------------------- following which row a lock takes

class Frame:
    _n = 0

    def __init__(self, fn: Fn | None, args: list[str], caller: 'Frame | None'):
        Frame._n += 1
        self.uid = Frame._n
        self.fn = fn
        self.params: dict[str, tuple[str, 'Frame | None']] = {}
        if fn:
            for i, p in enumerate(fn.params):
                self.params[p] = (args[i].strip(), caller) if i < len(args) and caller is not None else (f'${p}', None)
        self.vars: dict[str, tuple[str, str]] = {}
        self.returns: tuple[str, str] | None = None
        # a row trigger's frame: `new.<column>` is the value its insert statement gave that column (followed by name)
        self.new: dict[str, str] = {}
        # chat variables filled from an argument of the entry point: one chat in every round of a loop
        self.chat_args: set[str] = set()


def _norm(expr: str) -> str:
    e = expr.strip()
    e = re.sub(r'::\s*\w+(\[\])?', '', e)
    while e.startswith('(') and _close_paren(e, 0) == len(e) - 1:
        e = e[1:-1].strip()
    return e


def _canon(x: str) -> str:
    """itemid(reqid(X)) is X, reqid(itemid(Y)) is Y: one request has at most one item."""
    while True:
        m = re.fullmatch(r'itemid\(reqid\((.*)\)\)', x) or re.fullmatch(r'reqid\(itemid\((.*)\)\)', x)
        if not m:
            return x
        x = m.group(1)


def resolve(expr: str, frame: Frame, depth: int = 0) -> str:
    e = _norm(expr)
    if depth > 12:
        return f'?{e}'
    if e.startswith('$'):
        return e
    m = re.fullmatch(r'(\w+)', e)
    if m:
        name = m.group(1)
        if name in frame.params:
            raw, caller = frame.params[name]
            return raw if caller is None else resolve(raw, caller, depth + 1)
        if name in frame.vars and frame.vars[name][0] in ('item', 'request'):
            return frame.vars[name][1]
        return f'{name}@{frame.uid}'
    m = re.fullmatch(r'(\w+)\.(\w+)', e)
    if m:
        var, col = m.group(1), m.group(2)
        if var == 'new' and col in frame.new:
            return frame.new[col]
        if var in frame.vars:
            kind, ident = frame.vars[var]
            if col == 'id' and kind in ('item', 'request'):
                return ident
            if col == 'request_id' and kind == 'item':
                return _canon(f'reqid({ident})')
        if var in frame.params and col in ('id', 'request_id'):
            # a row passed whole (work_sweep_fail(w, ...)): its fields are the caller's
            raw, caller = frame.params[var]
            if caller is not None and re.fullmatch(r'\w+', raw.strip()):
                return resolve(f'{raw.strip()}.{col}', caller, depth + 1)
        return f'{var}.{col}@{frame.uid}'
    m = re.fullmatch(r"(\w+)\s*->>\s*'(\w+)'", e)
    if m and m.group(1) in frame.params:
        raw, caller = frame.params[m.group(1)]
        if caller is not None:
            km = re.search(r"'" + m.group(2) + r"'\s*,\s*", raw)
            if km:
                rest = raw[km.end():]
                val = _split_top(rest)[0] if rest else ''
                return resolve(val, caller, depth + 1)
    return f'?{e}@{frame.uid}'


KEY_EQ = re.compile(r'(?:\b(\w+)\.)?\b(id|request_id|work_item_id|subject_id|conversation_id)(?:::text)?\s*=\s*', re.I)


def _key_values(where: str, frame: Frame, own: str = '') -> list[tuple[str, str]]:
    out = []
    for m in KEY_EQ.finditer(where):
        rest = where[m.end():]
        stop = re.search(r'\s+(?:and|or|for|order|limit|returning|group|on)\b|\)|$', rest)
        val = rest[:stop.start()] if stop else rest
        if not val.strip() or re.match(r'\s*(any|all)\b', val):
            continue
        if own and re.fullmatch(own + r'\.\w+', val.strip(), re.I):
            continue        # a subquery tied to the locked row itself (`q.id = t.id`) names no row
        out.append((m.group(2).lower(), resolve(val, frame)))
    return out


def identities(table: str, where: str, frame: Frame, own: str = '') -> set[str]:
    cls = TABLE_CLASS.get(table)
    ids = set()
    chats = []
    for col, val in _key_values(where, frame, own):
        if col == 'conversation_id':
            chats.append(val)
            continue
        if cls == ITEM:
            if col == 'id':
                ids.add('I[' + _canon(val) + ']')
            elif col == 'request_id':
                ids.add('I[' + _canon(f'itemid({val})') + ']')
        elif cls == REQUEST and col == 'id':
            ids.add('R[' + _canon(val) + ']')
        elif cls == OWNED and col in ('request_id', 'work_item_id', 'subject_id', 'id'):
            ids.add(f'{table}[{col}={val}]')
    if not ids and chats:
        # no one row named: every row of the chat (CONTRACT 18.110: the chat delete locks all its items, requests and
        # turns); a set, so it is re-entrant only for a later lock of the same set
        tag = {ITEM: 'I', REQUEST: 'R'}.get(cls, table if table == TURNS else None)
        if tag:
            ids.update(f'{tag}[chat={_canon(v)}]' for v in chats)
    return ids


TURNS = 'kalmex_chat_turns'
# the requests of a set of turns, locked by one statement that takes its ids from the turns (`q.id in (select t.id
# from kalmex_chat_turns t ...)`): the turns of that set may then be locked
TURN_SET = 'R[*turns]'
REQUESTS_OF_TURNS = re.compile(r'\b\w+\.id\s+in\s*\(\s*select\s+\w+\.id\s+from\s+(?:public\.)?kalmex_chat_turns\b', re.I)
INTO_ARRAY = re.compile(r'select\s+.*?\binto\s+(\w+)\s+from\s*\(', re.I | re.S)
ANY_ARRAY = re.compile(r'\b\w+\.id\s*=\s*any\s*\(\s*(\w+)\s*\)', re.I)
NO_REQUEST = re.compile(r'\bnot\s+exists\s*\(\s*select\s+1\s+from\s+(?:public\.)?kalmex_requests\s+(\w+)\s+where\s+'
                        r'\1\.id\s*=\s*\w+\.id\s*\)', re.I)


def _cannot_fire(cond: str, kind: str, rest: str) -> bool:
    """A trigger whose `when` asks `new.col = 'x'` cannot fire on an update that sets that column to another literal
    (`set status = 'failed'`), nor on an insert of one row that gives it another literal (`(type, ...) values
    ('memory.hidden', ...)`) when the condition is that equality and something more: its rows never meet the condition."""
    if kind == 'insert' and cond:
        return _inserts_another(cond, rest)
    if kind != 'update' or not cond:
        return False
    sm = re.match(r'(.*?)(?:\bwhere\b|$)', rest, re.S)        # rest starts after `update <table> set`
    sets = dict(re.findall(r"(?<![\w.])(\w+)\s*=\s*'([^']*)'", sm.group(1))) if sm else {}
    for col, val in re.findall(r"\bnew\.(\w+)\s*=\s*'([^']*)'", cond):
        if col in sets and sets[col] != val:
            return True
    return False


def _inserts_another(cond: str, rest: str) -> bool:
    """The one row of `insert into t (cols) values (vals)` gives a column a literal that a top-level `and` term of the
    condition refuses. A select, several rows, a computed value, or an `or` beside the term: it may fire."""
    cm = INSERT_VALUES.match(rest)
    close = _close_paren(rest, cm.end() - 1) if cm else -1
    if close < 0 or re.match(r'\s*,', rest[close + 1:]):
        return False
    vals = dict(zip([c.strip().lower() for c in cm.group(1).split(',')], _split_top(rest[cm.end():close])))
    cond = cond.strip()
    while cond.startswith('(') and _close_paren(cond, 0) == len(cond) - 1:
        cond = cond[1:-1].strip()
    flat, depth = '', 0                                      # the condition with what stands in parentheses blotted out
    for ch in cond:
        depth += ch == '('
        flat += ch if depth == 0 else '~'
        depth -= ch == ')'
    if re.search(r'\bor\b', flat, re.I):
        return False
    for term in re.split(r'\band\b', flat, flags=re.I):
        em = re.fullmatch(r"\s*new\.(\w+)\s*=\s*'([^']*)'\s*", term)
        given = em and re.fullmatch(r"\s*'([^']*)'\s*", vals.get(em.group(1).lower(), ''))
        if given and given.group(1) != em.group(2):
            return True
    return False


OWNER_KEYS = ('request_id', 'work_item_id', 'subject_id')
OTHER_OWNER = re.compile(r'\b(?:request_id|work_item_id|subject_id)\s*(?:<>|!=|\bnot\s+in\b)', re.I)


def _owner_ok(ids: set, held: frozenset, owner_held: bool, text: str) -> bool:
    """An owned row waited for under the chat's lock belongs to a held item or request. When the statement names its
    owner (request_id, work_item_id, subject_id = ...), that owner must be held; when it names another owner (`<>`,
    `not in`), it is another item's row; when it names none (rows reached through a join or a helper), a held item or
    request is taken as its owner."""
    named = False
    for i in ids:
        m = re.fullmatch(r'(\w+)\[(\w+)=(.*)\]', i)
        if not m or m.group(2) not in OWNER_KEYS:
            continue
        named = True
        col, val = m.group(2), _canon(m.group(3))
        owners = {f'I[{val}]', f'R[{val}]'}
        if col == 'request_id':
            owners.add('I[' + _canon(f'itemid({val})') + ']')
        if col in ('work_item_id', 'subject_id'):
            owners.add('R[' + _canon(f'reqid({val})') + ']')
        if owners & held:
            return True
    if named or OTHER_OWNER.search(text):
        return False
    return owner_held


def _old_chat_only(table: str, ids: set, text: str) -> set:
    """A set of a chat's turns the statement limits to turns without a request is not all the chat's turns: its name
    differs, so a later write of all of them is not taken for re-entrant."""
    if table != TURNS or not NO_REQUEST.search(text):
        return ids
    return {i.replace(TURNS + '[chat=', TURNS + '[oldchat=') for i in ids}


def _turn_owner_held(ids: set, held: frozenset, text: str, write: bool) -> bool:
    """Rule 3a: a turn of a request (the turn and its request share one id) is locked or
    written only by a transaction that already holds that request, and a set of turns is written only as far as this
    transaction locked it. Classed by the data the statement names:
      - one turn by its id needs R[that id];
      - all the turns of a chat need all the requests of that chat (R[chat=...]);
      - a set the statement itself limits to turns without a request (`not exists (select 1 from kalmex_requests q
        where q.id = t.id)`, the old chat) needs none;
      - any other set: a lock needs the turns limited to the requests this transaction locked and kept in an array
        (`select ... into v_reqs from (select q.id ... for no key update of q) x`, then `t.id = any(v_reqs)`, CONTRACT
        18.115): a turn that turns into one of the set after the requests were locked is not locked without its
        request; a write needs the turns it writes limited to an array this transaction filled with locked turns
        (`t.id = any(v_locked)`)."""
    if NO_REQUEST.search(text):
        return True
    one = [i for i in ids if i.startswith(TURNS + '[id=')]
    if one:
        return all('R[' + _canon(i[len(TURNS) + 4:-1]) + ']' in held for i in one)
    chat = [i for i in ids if i.startswith(TURNS + '[chat=')]
    if chat:
        return all('R[chat=' + i[len(TURNS) + 6:-1] + ']' in held for i in chat)
    arrays = [i for i in ids if i.startswith('T[')]
    if write:
        return bool(arrays) and all(i in held for i in arrays)
    limits = [i for i in ids if i.startswith('TA[')]
    return any('RA[' + i[3:] in held for i in limits)


# ---------------------------------------------------------------- walking an entry point

@dataclass(frozen=True)
class State:
    held: frozenset = frozenset()
    chats: frozenset = frozenset()      # the rounds whose chat's lock is held (0: the one chat of the call)
    request_locked: bool = False
    owner_held: bool = False
    assume: frozenset = frozenset()     # (symbol, op, value) the branches taken so far assume about the arguments
    live: bool = False                  # the business's note lock is held (the class "live, leaf, last")

    def with_(self, **kw) -> 'State':
        d = dict(held=self.held, chats=self.chats, request_locked=self.request_locked, owner_held=self.owner_held,
                 assume=self.assume, live=self.live)
        d.update(kw)
        return State(**d)


def merge_all(states: list) -> list:
    """States that assume the same things about the arguments are merged: a row is held after a join only when every
    branch holds it; a chat's lock or a request lock taken in any branch counts."""
    groups: dict = {}
    for s in states:
        if s is None:
            continue
        g = groups.get(s.assume)
        groups[s.assume] = s if g is None else State(g.held & s.held, g.chats | s.chats,
                                                     g.request_locked or s.request_locked,
                                                     g.owner_held and s.owner_held, s.assume, g.live or s.live)
    return list(groups.values())


def _consistent(assume: frozenset) -> bool:
    eq: dict = {}
    for sym, op, val in assume:
        if op == 'eq':
            if sym in eq and eq[sym] != val:
                return False
            eq[sym] = val
    for sym, op, val in assume:
        if op == 'ne' and eq.get(sym) == val:
            return False
        if op == 'in' and sym in eq and eq[sym] not in val:
            return False
    return True


ATOM_EQ = re.compile(r"(not\s+)?\(?\s*([\w.]+)\s*(=|<>|!=)\s*'([^']*)'\s*\)?")
ATOM_IN = re.compile(r"([\w.]+)\s+(not\s+)?in\s*\(((?:\s*'[^']*'\s*,?)+)\)")


def _atoms(cond: str, frame: 'Frame') -> list | None:
    """The argument facts of a branch condition (`p_subject = 'work' and p_kind in ('a', 'b')`), each as
    (symbol, op, value); None when the condition is not only such facts (then its negation says nothing)."""
    out = []
    parts = re.split(r'\s+and\s+', cond.strip())
    for p in parts:
        p = p.strip()
        m = ATOM_EQ.fullmatch(p)
        if m:
            sym = resolve(m.group(2), frame)
            positive = (m.group(3) == '=') != bool(m.group(1))
            out.append((sym, 'eq' if positive else 'ne', m.group(4)))
            continue
        m = ATOM_IN.fullmatch(p)
        if m and not m.group(2):
            vals = frozenset(v.strip().strip("'") for v in m.group(3).split(',') if v.strip())
            out.append((resolve(m.group(1), frame), 'in', vals))
            continue
        if len(parts) == 1:
            return None
        break
    # only facts about the entry point's own arguments are kept: any other value is not followed across branches
    out = [a for a in out if a[0].startswith('$')]
    return out


def _negate(atoms: list | None) -> list | None:
    if not atoms or len(atoms) != 1:
        return None
    sym, op, val = atoms[0]
    return [(sym, 'ne', val)] if op == 'eq' else [(sym, 'eq', val)] if op == 'ne' else None


TABLE_NAME = r'(?:public\.|kalmex_private\.)?(\w+)'
LOCK_CLAUSE = re.compile(r'\bfor\s+(no\s+key\s+update|update|key\s+share|share)\b(\s+of\s+[\w\s,]+?)?'
                         r'(\s+skip\s+locked|\s+nowait)?(?=\s|\)|$)', re.I)
CHAT_KEY = re.compile(r'[\w.]+\s*::\s*text', re.I)   # one id cast to text: a chat's lock (other keys name a prefix)
UNQUALIFIED = re.compile(r'(?<![\w.$])([a-z_]\w*)\s*\(', re.I)
CHAT_FROM_COLUMN = re.compile(r'(?:select\s+(?:\w+\.)?conversation_id\s+into\s+(\w+)|(\w+)\s*:=\s*(?:\w+\.)?conversation_id\b)',
                              re.I)
DYNAMIC = re.compile(r"(?:return\s+query\s+)?execute\s+(?:format\s*\(\s*)?(?:'((?:[^']|'')*)')?", re.I)
ADVISORY = re.compile(r'pg_(try_)?advisory_xact_lock\s*\(\s*hashtextextended\s*\(\s*(.*?)\s*,\s*0\s*\)\s*\)', re.I)
CALL = re.compile(r'\b(kalmex_private|public)\.(\w+)\s*\(', re.I)
NEW_CHAT = re.compile(r'(?<![\w.])(\w+)\s*:=\s*new\.(conversation_id|chat_id)\b', re.I)
INSERT_VALUES = re.compile(r'(?:\s+as\s+\w+)?\s*\(([^)]*)\)\s*values\s*\(', re.I)
INSERT = re.compile(r'\binsert\s+into\s+' + TABLE_NAME, re.I)
UPDATE = re.compile(r'(?<![\w.])update\s+' + TABLE_NAME + r'(?:\s+(?:as\s+)?(\w+))?\s+set\b', re.I)
DELETE = re.compile(r'\bdelete\s+from\s+' + TABLE_NAME, re.I)
FROM = re.compile(r'\b(?:from|join)\s+' + TABLE_NAME +
                  r'(?:\s+(?:as\s+)?(?!where\b|for\b|on\b|join\b|left\b|inner\b|order\b|limit\b|group\b)(\w+))?', re.I)
RETURNS_ROW = ('request_for_write', 'request_for_front')


class _Hit:
    """A call found without its schema, shaped like a CALL match."""

    def __init__(self, schema: str, name: str, end: int):
        self._g = (None, schema, name)
        self._end = end

    def group(self, i: int):
        return self._g[i]

    def end(self) -> int:
        return self._end


class Walk:
    _loops = 0                   # loops seen, so each loop not bound to one chat counts as its own chats

    def __init__(self, schema: Schema, key: str):
        self.schema = schema
        self.key = key
        self.problems: list[str] = []
        self.live_problems: list[str] = []     # the class "live, leaf, last" (reported for every public function)
        self.trace: list[str] = []
        self.writes = False
        self.deferred: list[str] = []           # trigger functions that run at commit, in the order first queued
        self.at_commit = False

    def flag(self, msg: str, chain: tuple, text: str = '', live: bool = False):
        where = ' > '.join(p.split('/')[0].split('.')[-1] for p in chain)
        line = f'{self.key}: {msg} at {where}' + (f': {text[:110]}' if text else '')
        if line not in self.problems:
            self.problems.append(line)
        if live and line not in self.live_problems:
            self.live_problems.append(line)

    def live_rule(self, states: list, kind: str, m, chain: tuple, text: str):
        """The class "live, leaf, last": holding the business's note lock, nothing but the notes and their marks."""
        if not any(st.live for st in states) or kind == 'live':
            return                      # (another business's note lock: in business order, by the same writer)
        if kind in ('insert', 'update', 'delete'):
            if m.group(1).lower() in LIVE_TABLES:
                return
            what = f'a write of {m.group(1).lower()}'
        elif kind == 'lock':
            what = 'a row lock'
        elif kind in ('chat', 'advisory'):
            what = 'another advisory lock'
        else:
            return
        self.flag(f"{what} after the business's note lock (live, leaf, last)", chain, text, live=True)

    def note(self, depth: int, line: str):
        line = '  ' * (depth + 1) + line
        if len(self.trace) < 20000:
            self.trace.append(line)

    def access(self, states: list, table: str, mode: str, nonwait: bool, ids: set, chain: tuple, text: str,
               depth: int) -> list:
        cls = TABLE_CLASS[table]
        if table in CHAT_TABLES:
            self.writes = True
        out = []
        for st in states:
            reentrant = bool(set(ids) & st.held)
            waits = not nonwait and mode != 'insert' and not reentrant
            if cls == AFTER:
                if not st.chats and mode in ('insert', 'upsert', 'update-dml', 'delete'):
                    self.flag(f'{table} written without the chat\'s lock (rule 5)', chain, text)
            elif waits and st.chats and cls in (ITEM, REQUEST):
                self.flag(f'waits for a {cls} row of {table} after the chat\'s lock (rule 5)', chain, text)
            elif waits and st.chats and cls == OWNED and not (
                    _turn_owner_held(ids, st.held, text, mode in ('update-dml', 'delete')) if table == TURNS
                    else _owner_ok(ids, st.held, st.owner_held, text)):
                self.flag(f'waits for a row of {table} after the chat\'s lock, its own item or request not held '
                          f'(rule 3, 5)', chain, text)
            if waits and cls == ITEM and st.request_locked:
                self.flag('waits for an item after a request was locked (rule 1, 2)', chain, text)
            if waits and table == TURNS and not _turn_owner_held(ids, st.held, text,
                                                                 mode in ('update-dml', 'delete')):
                self.flag('locks a turn of a request without holding that request first (rule 3a)', chain, text)
            out.append(st.with_(
                held=st.held | frozenset(ids),
                request_locked=st.request_locked or (cls == REQUEST and mode not in ('insert', 'key share', 'share')),
                owner_held=st.owner_held or (cls in (ITEM, REQUEST) and mode not in ('key share', 'share'))))
        held_note = ' (held)' if states and set(ids) & states[0].held else ''
        self.note(depth, f'{mode.upper()} {table} [{cls}]' + (' NOWAIT/SKIP' if nonwait else '') + held_note +
                  f' {sorted(ids)}')
        return merge_all(out)

    def stmt(self, text: str, frame: 'Frame', states: list, chain: tuple, depth: int, rnd: int, bound: bool):
        """Returns (states after it, states that returned)."""
        found = []
        for m in CHAT_FROM_COLUMN.finditer(text):
            frame.vars[m.group(1) or m.group(2)] = ('chat', 'own')
        for m in NEW_CHAT.finditer(text):
            # a trigger's chat taken from the row its insert names (followed by name): an argument of the entry point is
            # one chat in every round; a conversation_id read from a row is the call's own chat (as chat_of reads it);
            # any other value is another chat; an insert that names columns but no chat column gives a chat the check
            # cannot follow, so it is counted as another chat (the check errs on the side of a wait)
            col, var = m.group(2).lower(), m.group(1)
            if col in frame.new:
                val = frame.new[col]
                frame.chat_args.discard(var)
                if val.startswith('$'):
                    frame.vars[var] = ('chat', 'own')
                    frame.chat_args.add(var)
                elif 'conversation_id' in val:
                    frame.vars[var] = ('chat', 'own')
                else:
                    frame.vars[var] = ('chat', 'other:' + val)
            elif frame.new and not ({'conversation_id', 'chat_id'} & set(frame.new)):
                frame.chat_args.discard(var)
                frame.vars[var] = ('chat', 'other:unnamed@' + str(frame.uid))
        dm = DYNAMIC.match(text)
        if dm:
            self.dynamic(dm, chain, text)
        for m in ADVISORY.finditer(text):
            if CHAT_KEY.fullmatch(m.group(2).strip()):
                found.append((m.start(), 'chat', m))
            elif LIVE_KEY.search(m.group(2)):
                found.append((m.start(), 'live', m))
            else:
                found.append((m.start(), 'advisory', m))
        if frame.fn is not None:
            for m in UNQUALIFIED.finditer(text):
                hit = self.unqualified(m, frame)
                if hit is not None:
                    end = _close_paren(text, m.end() - 1)
                    found.append((end if end > 0 else m.start(), 'call', hit))
        for m in LOCK_CLAUSE.finditer(text):
            found.append((m.start(), 'lock', m))
        for m in INSERT.finditer(text):
            found.append((m.start(), 'insert', m))
        for m in UPDATE.finditer(text):
            found.append((m.start(), 'update', m))
        for m in DELETE.finditer(text):
            found.append((m.start(), 'delete', m))
        for m in CALL.finditer(text):
            end = _close_paren(text, m.end() - 1)
            found.append((end if end > 0 else m.start(), 'call', m))   # a call runs when its arguments are read
        found.sort(key=lambda x: x[0])
        returned_row = None
        for pos, kind, m in found:
            if not states:
                return [], []
            self.live_rule(states, kind, m, chain, text)
            if kind == 'live':
                if not self.at_commit:
                    self.flag("the business's note lock taken before the commit (only a deferred trigger takes it: "
                              'live, leaf, last)', chain, text, live=True)
                self.note(depth, 'NOTE LOCK (live)')
                states = [st.with_(live=True) for st in states]
                continue
            if kind == 'advisory':
                continue
            if kind == 'chat':
                # a chat named by an argument of the entry point is the same chat in every round of a loop
                chat = (0 if bound or self.chat_is_argument(m.group(2), frame) else rnd, self.chat_of(m.group(2), frame))
                for st in states:
                    if not m.group(1) and st.chats and chat not in st.chats:
                        self.flag('a second chat\'s lock waited for in one transaction (rule 4)', chain, text)
                self.note(depth, ('TRY ' if m.group(1) else '') + 'CHAT LOCK' + (f' {chat}' if chat != (0, 'own') else ''))
                self.writes = True
                states = [st.with_(chats=st.chats | {chat}) for st in states]
            elif kind == 'lock':
                states = self.lock(text, m, frame, states, chain, depth)
            elif kind in ('insert', 'update', 'delete'):
                states = self.dml(text, m, kind, frame, states, chain, depth, rnd, bound)
            else:
                states, row = self.call(text, m, frame, states, chain, depth, rnd, bound)
                returned_row = row or returned_row
        if not any(k == 'lock' for _, k, _ in found):
            self.bind(text, frame, None)
        asg = re.match(r'(\w+)\s*:=\s*(?:kalmex_private|public)\.(\w+)\s*\(', text)
        if asg:
            if asg.group(2) in RETURNS_ROW:
                args = _split_top(text[asg.end():_close_paren(text, asg.end() - 1)])
                if len(args) >= 2:
                    frame.vars[asg.group(1)] = ('request', _canon(resolve(args[1], frame)))
            elif returned_row:
                frame.vars[asg.group(1)] = returned_row
        rm = re.match(r'return\s+(\w+)\s*$', text)
        if rm and rm.group(1) in frame.vars:
            frame.returns = frame.vars[rm.group(1)]
        if re.match(r'return\b', text):
            return [], states
        if re.match(r'raise\s+exception\b', text):
            return [], []
        return states, []

    @staticmethod
    def chat_is_argument(key: str, frame: 'Frame') -> bool:
        """The chat's lock names an argument of the entry point (followed by name), or a trigger's chat variable filled
        from one."""
        e = _norm(key)
        if re.fullmatch(r'\w+', e) and e in frame.chat_args:
            return True
        return resolve(e, frame).startswith('$')

    @staticmethod
    def chat_of(key: str, frame: 'Frame') -> str:
        """Which chat a chat's lock names: the call's own chat when its id comes from a parameter or a conversation_id
        (a column, or a variable filled from one); any other id is another chat."""
        e = _norm(key)
        name = re.fullmatch(r'\w+', e)
        if name and frame.vars.get(e, ('',))[0] == 'chat':
            return frame.vars[e][1]
        r = resolve(e, frame)
        if r.startswith('$') or 'conversation_id' in r:
            return 'own'
        return 'other:' + r

    def unqualified(self, m, frame: 'Frame'):
        """An unqualified call, resolved through the calling function's search path (public, kalmex_private)."""
        name = m.group(1).lower()
        if name in SKIP_CALLS or name.startswith('pg_'):
            return None
        for schema in frame.fn.search_path:
            if schema in ('public', 'kalmex_private') and any(k.startswith(f'{schema}.{name}/') for k in self.schema.fns):
                return _Hit(schema, name, m.end())
        return None

    def dynamic(self, dm, chain: tuple, text: str):
        """Dynamic SQL: classed when its text is a literal that names no chat table and no lock; otherwise the check
        cannot follow it, so it fails."""
        lit = dm.group(1)
        if lit is None:
            self.flag('dynamic SQL the check cannot class (execute of a computed text)', chain, text)
            return
        sql = lit.replace("''", "'").lower()
        names = {x.group(1).lower() for rx in (FROM, INSERT, UPDATE, DELETE) for x in rx.finditer(sql)}
        if names & set(TABLE_CLASS) or LOCK_CLAUSE.search(sql) or 'advisory' in sql:
            self.flag('dynamic SQL on a chat table or a lock: the check cannot follow its rows', chain, text)

    def bind(self, text: str, frame: 'Frame', ids):
        mm = re.match(r'(?:select|perform)\s+[\w.*]+\s+into\s+(\w+)\s+from\s+' + TABLE_NAME + r'\b', text)
        if not mm or mm.group(2).lower() not in ('kalmex_work_items', 'kalmex_requests'):
            return
        table = mm.group(2).lower()
        if ids is None:
            ids = identities(table, text[mm.end():], frame)
        for i in sorted(ids, key=lambda i: (i.count('?'), i.count('@'), i)):     # the row followed by name first
            if i.startswith('I['):
                frame.vars[mm.group(1)] = ('item', i[2:-1])
                return
            if i.startswith('R['):
                frame.vars[mm.group(1)] = ('request', i[2:-1])
                return

    def lock(self, text, m, frame, states, chain, depth):
        before = text[:m.start()]
        # a locking clause locks the tables of its own query level only (not a subquery's in its where)
        level = before.count('(') - before.count(')')
        tables = [(fm.group(1).lower(), (fm.group(2) or '').lower(), fm.start()) for fm in FROM.finditer(before)
                  if before[:fm.start()].count('(') - before[:fm.start()].count(')') == level]
        of = (m.group(2) or '').strip()
        hit = None
        if of:
            alias = of.split()[1].split(',')[0].strip().lower()
            hit = next((x for x in tables if x[1] == alias or x[0] == alias), None)
        elif tables:
            hit = tables[-1]
        if hit is None or hit[0] not in TABLE_CLASS:
            return states
        target, own, start = hit
        ids = _old_chat_only(target, identities(target, text[start:m.start()], frame, own), text)
        loopvar = re.match(r'for\s+(\w+)\s+in\s+select\b', text)
        if loopvar and loopvar.group(1) in frame.vars:
            kind, ident = frame.vars[loopvar.group(1)]
            ids.add(('I[' if target == 'kalmex_work_items' else 'R[') + ident + ']')
        if target == 'kalmex_requests' and REQUESTS_OF_TURNS.search(before):   # with a named one or not
            ids.add(TURN_SET)
        into = INTO_ARRAY.match(text)
        if target == TURNS and into:
            ids.add(f'T[{into.group(1)}@{frame.uid}]')
        if target == 'kalmex_requests' and into:            # the requests this locked, kept in an array
            ids.add(f'RA[{into.group(1)}@{frame.uid}]')
        if target == TURNS:                                 # the turns limited to the ids of an array
            ids.update(f'TA[{a}@{frame.uid}]' for a in ANY_ARRAY.findall(text[start:m.start()]))
        mode = ' '.join(m.group(1).lower().split())
        states = self.access(states, target, mode, bool(m.group(3)), ids, chain, text, depth)
        self.bind(text, frame, ids)
        return states

    def dml(self, text, m, kind, frame, states, chain, depth, rnd, bound):
        table = m.group(1).lower()
        rest = text[m.end():]
        if table in TABLE_CLASS:
            if kind == 'insert':
                upsert = bool(re.search(r'on\s+conflict\b.*?\bdo\s+update', rest))
                mode, ids, nonwait = ('upsert' if upsert else 'insert'), set(), False
                if upsert:
                    cm = re.match(r'(?:\s+as\s+\w+)?\s*\(([^)]*)\)\s*values\s*\(', rest)
                    vm = re.search(r'on\s+conflict\s*\(([^)]*)\)', rest)
                    if cm and vm:
                        vopen = rest.find('(', rest.find('values', cm.start()))
                        vals = _split_top(rest[vopen + 1:_close_paren(rest, vopen)])
                        cols = [c.strip() for c in cm.group(1).split(',')]
                        conflict = [c.strip() for c in vm.group(1).split(',')]
                        pairs = ' and '.join(f'{c} = {vals[cols.index(c)]}' for c in conflict
                                             if c in cols and cols.index(c) < len(vals))
                        ids = identities(table, pairs, frame)
            else:
                wm = re.search(r'\bwhere\b(.*)', rest)
                own = (m.group(2) or '') if kind == 'update' else ''
                ids = identities(table, wm.group(1) if wm else '', frame, own)
                if table == TURNS and wm:
                    ids.update(f'T[{a}@{frame.uid}]' for a in ANY_ARRAY.findall(wm.group(1)))
                    ids = _old_chat_only(table, ids, text)
                mode = 'update-dml' if kind == 'update' else 'delete'
                nonwait = bool(re.search(r'skip\s+locked|nowait', rest))
            states = self.access(states, table, mode, nonwait, ids, chain, text, depth)
            rm = re.search(r'\breturning\s+\*\s+into\s+(\w+)', rest)
            if rm and table in ('kalmex_work_items', 'kalmex_requests'):
                for i in sorted(ids, key=lambda i: (i.count('?'), i.count('@'), i)):
                    frame.vars[rm.group(1)] = ('item' if i.startswith('I[') else 'request', i[2:-1])
                    break
        if True:     # the triggers of every table written, a chat table or not (they may write one)
            for when, events, tfn, cond, at_commit in self.triggers(table, kind):
                if _cannot_fire(cond, kind, rest):
                    continue
                tf = self.schema.find(tfn, 0)
                if at_commit:
                    # a deferred constraint trigger runs at commit: walked once at the end of the entry point
                    if tf and tf.key not in self.deferred:
                        self.note(depth, f'AT COMMIT {tfn}')
                        self.deferred.append(tf.key)
                    continue
                if tf and tf.key not in chain and states:
                    self.note(depth, f'TRIGGER {tfn}')
                    sub = Frame(tf, [], None)
                    if kind == 'insert':
                        sub.new = self.inserted(rest, frame)
                    e, r = self.items(parse_body(tf.body), sub, states, chain + (tf.key,), depth + 1, rnd, bound)
                    # a trigger with a `when` condition or on named columns may not fire: both ways go on
                    states = merge_all(e + r + (states if when else []))
        return states

    @staticmethod
    def inserted(rest: str, frame: 'Frame') -> dict:
        """The columns of an `insert into t (cols) values (vals)` and their values, followed by name."""
        cm = INSERT_VALUES.match(rest)
        if not cm:
            return {}
        vopen = cm.end() - 1
        close = _close_paren(rest, vopen)
        if close < 0:
            return {}
        cols = [c.strip().lower() for c in cm.group(1).split(',')]
        vals = _split_top(rest[vopen + 1:close])
        return {c: resolve(v, frame) for c, v in zip(cols, vals) if v.strip()}

    def triggers(self, table, kind):
        out = []
        for (t, name), (timing, events, fn, conditional, cond, at_commit) in sorted(
                self.schema.triggers.items(), key=lambda kv: (kv[1][0] != 'before', kv[0][1])):
            if t == table and re.search(r'\b' + kind + r'\b', events):
                out.append((conditional or bool(re.search(r'\bupdate\s+of\b', events)), events, fn, cond, at_commit))
        return out

    def call(self, text, m, frame, states, chain, depth, rnd, bound):
        name = f'{m.group(1).lower()}.{m.group(2).lower()}'
        short = m.group(2).lower()
        if short in SKIP_CALLS or short.startswith('pg_'):
            return states, None
        end = _close_paren(text, m.end() - 1)
        args = _split_top(text[m.end():end]) if end > m.end() else []
        fn = self.schema.find(name, len(args))
        if fn is None or fn.key in chain:
            return states, None
        self.note(depth, f'CALL {fn.key}')
        sub = Frame(fn, args, frame)
        e, r = self.items(parse_body(fn.body), sub, states, chain + (fn.key,), depth + 1, rnd, bound)
        return merge_all(e + r), sub.returns

    def items(self, items: list, frame: 'Frame', states: list, chain: tuple, depth: int, rnd: int, bound: bool):
        """Returns (states at the end, states of the paths that returned)."""
        returned = []
        for it in items:
            if not states:
                break
            if it[0] == 'stmt':
                states, r = self.stmt(it[1], frame, states, chain, depth, rnd, bound)
                returned += r
            elif it[0] == 'if':
                ends, taken = [], []
                conds = it[3]
                for k, branch in enumerate(it[1]):
                    facts = _atoms(conds[k], frame) if k < len(conds) else []
                    add = list(facts or [])
                    for j in range(min(k, len(conds))):
                        add += _negate(_atoms(conds[j], frame)) or []
                    bstates = [s.with_(assume=s.assume | frozenset(add)) for s in states]
                    bstates = [s for s in bstates if _consistent(s.assume)]
                    if not bstates:
                        continue
                    self.note(depth, f'BRANCH {k + 1}')
                    e, r = self.items(branch, frame, bstates, chain, depth + 1, rnd, bound)
                    ends += e
                    returned += r
                if not it[2][0]:
                    add = []
                    for j in range(len(conds)):
                        add += _negate(_atoms(conds[j], frame)) or []
                    rest = [s.with_(assume=s.assume | frozenset(add)) for s in states]
                    ends += [s for s in rest if _consistent(s.assume)]
                states = merge_all(ends)
            else:
                header, body = it[1], it[2]
                loop_bound = bound or bool(re.search(r'conversation_id\s*=\s*(p_\w+|v_\w+|new\.conversation_id)',
                                                     header))
                mvar = re.match(r'for\s+(\w+)\s+in\b', header)
                ends = list(states)
                # a second round where a later round can reach another row or chat than the first: in the entry point
                # and the function it calls; a loop deeper down runs once (its rows are the caller's)
                Walk._loops += 1
                loop_id = Walk._loops
                for r_ in ((1, 2) if depth <= 2 else (1,)):
                    # each round of a loop not bound to one chat may be another chat, and so may each such loop
                    rr = rnd if loop_bound else f'{rnd}/{loop_id}.{r_}'
                    if mvar:
                        tm = re.search(r'from\s+' + TABLE_NAME, header)
                        t = tm.group(1).lower() if tm else ''
                        kind = 'item' if t == 'kalmex_work_items' else 'request' if t == 'kalmex_requests' else 'row'
                        frame.vars[mvar.group(1)] = (kind, f'{mvar.group(1)}@{frame.uid}r{r_}')
                    self.note(depth, f'LOOP ROUND {r_}')
                    s, r = self.stmt(header, frame, states, chain, depth + 1, rr, loop_bound) if header else (states, [])
                    returned += r
                    e, r = self.items(body, frame, s, chain, depth + 1, rr, loop_bound)
                    returned += r
                    states = e or states
                    ends += states
                states = merge_all(ends)
        return merge_all(states), merge_all(returned)


def walk(schema: Schema, key: str) -> Walk:
    w = Walk(schema, key)
    fn = schema.fns[key]
    ends, returned = w.items(parse_body(fn.body), Frame(fn, [], None), [State()], (key,), 0, 0, False)
    # the commit: the deferred constraint triggers its writes queued, in that order, each once, with every lock the
    # transaction holds (a trigger that the walk of a deferred trigger queues runs after them)
    states = merge_all(ends + returned)
    w.at_commit = True
    done = 0
    while done < len(w.deferred) and states:
        tf = schema.fns[w.deferred[done]]
        done += 1
        w.note(0, f'COMMIT: TRIGGER {tf.key}')
        e, r = w.items(parse_body(tf.body), Frame(tf, [], None), states, (key, tf.key), 1, 0, False)
        states = merge_all(e + r) or states
    return w


# ---------------------------------------------------------------- the rule over every entry point

def _all_statements(items: list):
    for it in items:
        if it[0] == 'stmt':
            yield it[1]
        elif it[0] == 'loop':
            if it[1]:
                yield it[1]
            yield from _all_statements(it[2])
        else:
            for b in it[1]:
                yield from _all_statements(b)


def for_update_lines(schema: Schema) -> list[str]:
    out = []
    for key, fn in sorted(schema.fns.items()):
        for stmt in _all_statements(parse_body(fn.body)):
            for m in re.finditer(r'\bfor\s+update\b(\s+of\s+(\w+))?', stmt):
                tables = [(fm.group(1).lower(), (fm.group(2) or '').lower()) for fm in FROM.finditer(stmt[:m.start()])]
                if not tables:
                    continue
                if m.group(2):
                    t = next((t for t, a in tables if a == m.group(2) or t == m.group(2)), None)
                else:
                    t = tables[-1][0]
                if t in ('kalmex_requests', 'kalmex_work_items'):
                    out.append(f'{key} ({fn.file}): `for update` on {t} (rule 6: for no key update): '
                               f'{" ".join(stmt.split())[:110]}')
    return out


def entry_points(schema: Schema) -> dict[str, Walk]:
    out = {}
    for key in sorted(schema.fns):
        if key.startswith('public.'):
            w = walk(schema, key)
            if w.writes:
                out[key] = w
    return out


def check(folder: Path = MIGRATIONS) -> tuple[list[str], dict[str, Walk]]:
    schema = read_schema(folder)
    walks = {key: walk(schema, key) for key in sorted(schema.fns) if key.startswith('public.')}
    entries = {key: w for key, w in walks.items() if w.writes}
    problems: list[str] = []
    # the class "live, leaf, last" holds for every public function (a team change, a settings write) and for the
    # excepted chat delete too
    for key, w in walks.items():
        problems += [p for p in w.live_problems if key not in entries or key in EXCEPTIONS]
    for key, w in entries.items():
        if key in EXCEPTIONS:
            continue
        problems += w.problems
        if key not in PATHS:
            problems.append(f'{key}: writes a chat table and is not classed in PATHS (a new path is classed first)')
    for key in PATHS:
        if key not in entries:
            problems.append(f'{key}: in PATHS but writes no chat table (or does not exist): remove it')
    problems += for_update_lines(schema)
    return problems, entries


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--migrations', default=str(MIGRATIONS))
    ap.add_argument('--map', action='append', default=[])
    ap.add_argument('--entries', action='store_true')
    a = ap.parse_args(argv)
    folder = Path(a.migrations)
    if a.map:
        schema = read_schema(folder)
        for k in a.map:
            w = walk(schema, k)
            print(f'### {k}  ({schema.fns[k].file})')
            print('\n'.join(w.trace))
            print('\n'.join('  ! ' + p for p in w.problems))
            print()
        return 0
    problems, entries = check(folder)
    if a.entries:
        for k in entries:
            print(f'{k:50} {PATHS.get(k, "NOT CLASSED")}')
    print(f'lock order: {len(entries)} chat-writing entry points, {len(EXCEPTIONS)} exceptions, '
          f'{len(problems)} violations')
    for p in problems:
        print('  ' + p)
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
