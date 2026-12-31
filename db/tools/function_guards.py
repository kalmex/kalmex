"""Writes the generated function-guard migrations, one file per part (PARTS below).

    python -m db.tools.function_guards --dsn postgresql://postgres@127.0.0.1:55432/build            # part 1
    python -m db.tools.function_guards --part 3 --dsn postgresql://postgres@127.0.0.1:55432/build   # part 3

Part 1: supabase/migrations/20261023000300_workspace_function_guards.sql. Part 2:
the settings and key vault functions. Part 3:
supabase/migrations/20261024140100_chat_history_function_guards.sql, from a database with every
migration up to 20261024140000_chat_history.sql: it guards every function added since the earlier parts
(the same rules as below) and re-creates the guard of every function that takes a chat, a review or a
saved result (CHAT_ACCESS) with the per-person check kalmex_private.require_chat_access: a person may
read only their own and shared chats, and write only in their own.

The database functions of the single-business era take the business as a parameter (p_user,
p_user_id or uid) and trusted whoever called them: only the service key could. With the person's
own token calling them, each one must first check that the caller belongs to that workspace, and
that every row the call names belongs to that workspace too. This script reads the functions from a
database built with every earlier migration and writes one migration that, per function:

  - moves the original into the private schema kalmex_private (not reachable through the REST API),
  - puts a guard of the same name and signature in public, which runs
    kalmex_private.require_workspace_access(<the workspace the call names>), then checks every
    row id argument (ID_ARGS: a lead, a job, a chat, a turn, a spending operation ...) with
    kalmex_private.require_ids_in_workspace: a row with that id in another workspace refuses the
    whole call; and only then runs the original,
  - lets the signed-in role call only the guard, and only for functions that are not server-only:
    the ledger functions (LEDGER_FUNCTIONS in backend/services/service_key_allowlist.py: spending,
    receipts, guide history, mission progress, cost recovery) are callable by the service role only.

Every uuid argument of a guarded function, and every text argument whose name says it is an id or
key, must be classified here: a row id (ID_ARGS) or not a row id (NOT_ROW_IDS, with the reason).
An unclassified argument stops the generator, so a new function cannot slip through unchecked.

The workspace a call names is its p_user / p_user_id / uid argument, or for spending-session
functions the workspace of the p_session row. Functions of the job worker (a p_worker argument),
maintenance functions without a workspace and trigger functions stay service-role only. Output is
deterministic; rerun after changing the rules and review the diff.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from db.tools import old_steps  # noqa: E402

DIRECT = ('p_user', 'p_user_id', 'uid', 'p_workspace')
SUGGESTION_ANCHOR = (
    "coalesce(kalmex_private.requested_workspace(), (select user_id "
    "from public.kalmex_profile_suggestions where id = p_suggestion))"
)
# Of the functions and tables that left the database only the older guard files speak. What it takes to write those files
# again stands beside this file; the published source has neither.
LEFT = json.loads(path.read_text(encoding='utf-8')) if (path := Path(__file__).with_name('names_that_left.json')).is_file() else {}
SESSION_ANCHOR = LEFT.get('session_anchor')
# pure helpers without table access that any role may keep calling
PURE: set[str] = set()


def ledger_functions() -> frozenset:
    """The server-only ledger functions, from the backend's reviewed list (one source for both)."""
    import importlib.util
    path = ROOT / 'backend' / 'services' / 'service_key_allowlist.py'
    spec = importlib.util.spec_from_file_location('kalmex_service_key_allowlist', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return frozenset(module.LEDGER_FUNCTIONS)


def work_functions() -> frozenset:
    """Reproduce older SQL guards without granting the current backend any of the old calls."""
    import importlib.util
    path = ROOT / 'backend' / 'services' / 'service_key_allowlist.py'
    spec = importlib.util.spec_from_file_location('kalmex_service_key_allowlist', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return frozenset(getattr(module, 'WORK_FUNCTIONS', ())) | frozenset({
        'kalmex_work_plan_propose_v2', 'kalmex_work_update', 'kalmex_work_reserve_v2', 'kalmex_work_settle',
    }) | frozenset(LEFT.get('work', ()))


def server_only_functions() -> frozenset:
    """Every function only the service role may call: the ledger and SERVER_ONLY_FUNCTIONS (a function
    only a verified callback or a job calls)."""
    import importlib.util
    path = ROOT / 'backend' / 'services' / 'service_key_allowlist.py'
    spec = importlib.util.spec_from_file_location('kalmex_service_key_allowlist', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return (frozenset(module.LEDGER_FUNCTIONS) | frozenset(module.SERVER_ONLY_FUNCTIONS)
            | frozenset(getattr(module, 'VAULT_FUNCTIONS', ())) | frozenset(getattr(module, 'WORKER_FUNCTIONS', ()))
            | frozenset(getattr(module, 'CONNECTION_FUNCTIONS', ())) | frozenset(getattr(module, 'APPROVAL_FUNCTIONS', ()))
            | frozenset(getattr(module, 'FORGET_FUNCTIONS', ()))
            | work_functions()
            | {'kalmex_work_plan_propose', 'kalmex_work_sweep', 'kalmex_work_sweep_v2'}
            # the password sign-in count, called by the sign-in route with the server role only
            | frozenset(getattr(module, 'LOGIN_FUNCTIONS', ()))
            # the test site's access password count, called by the gate check only
            | frozenset(getattr(module, 'GATE_FUNCTIONS', ()))
            # A restrictive SQL classification, not a new backend service-key capability. Research is written
            # through the existing server-only outcome writer; its own function must never grant people writes.
            | frozenset({'kalmex_research_save', 'kalmex_security_rate_hit', 'kalmex_operator_audit'}))


def server_only_when_written() -> frozenset:
    """The server's own functions as the guard files were written: today's, and those that left the database since (their
    list is kept beside this file; a copy of the source without the older guard files has none)."""
    return server_only_functions() | frozenset(LEFT.get('names', ()))


# (function, argument) -> the table and column whose rows that id names. The guard refuses the call
# when a row with that id exists in another workspace (a new id, not stored yet, passes).
ID_ARGS: dict[tuple[str, str], tuple[str, str]] = {
    ('kalmex_profile_decide', 'p_suggestion'): ('kalmex_profile_suggestions', 'id'),
    ('kalmex_research_save', 'p_conversation'): ('kalmex_chat_sessions', 'id'),
    ('kalmex_deck_change', 'p_deck'): ('kalmex_decks', 'id'),
    ('kalmex_chat_rename', 'p_chat'): ('kalmex_chat_directory', 'id'),
    ('kalmex_research_keep', 'p_conversation'): ('kalmex_chat_sessions', 'id'),
    ('kalmex_research_keep', 'p_request'): ('kalmex_requests', 'id'),
    ('kalmex_model_visible_ids', 'p_ids'): ('kalmex_requests', 'id'),
    ('kalmex_chat_rows_for_model', 'p_chat'): ('kalmex_chat_sessions', 'id'),
    ('kalmex_chat_context', 'p_chat'): ('kalmex_chat_sessions', 'id'),
    ('kalmex_chat_trash', 'p_chat'): ('kalmex_chat_directory', 'id'),
    ('kalmex_chat_restore', 'p_chat'): ('kalmex_chat_directory', 'id'),
    ('kalmex_outbox_claim', 'p_outbox'): ('kalmex_outbox', 'id'),
    ('kalmex_chat_erase', 'p_chat'): ('kalmex_chat_directory', 'id'),
    # chats and saved results
    ('kalmex_chat_release_turns', 'p_conversation'): ('kalmex_chat_sessions', 'id'),
    ('kalmex_chat_result_share', 'p_result'): ('kalmex_chat_results', 'id'),
    ('kalmex_chat_share', 'p_chat'): ('kalmex_chat_directory', 'id'),
}
# a second table some ids also name (the same id is the key of a related row)
ID_ARGS_ALSO: dict[tuple[str, str], tuple[str, str]] = {}
# the usage ledger: a reservation names a new ledger row, a settlement an existing one
ID_ARGS[('reserve_kalmex_usage', 'p_id')] = ('kalmex_usage_ledger', 'id')
ID_ARGS[('settle_kalmex_usage', 'p_id')] = ('kalmex_usage_ledger', 'id')
# the connection framework (migration 20261026180000): the connection and the sign-in
# attempt a call names. kalmex_connection_complete may name a NEW connection id (a first connect), so it
# is not in EXISTING; every other one must name a connection of the caller's business.
CONNECTION_FNS = ('kalmex_connection_begin', 'kalmex_connection_complete', 'kalmex_connection_remove',
                  'kalmex_connection_rename', 'kalmex_connection_lease', 'kalmex_connection_store_access',
                  'kalmex_connection_set_status', 'kalmex_connection_shared',
                  # (migration 20261026210000): may this person change it, asked before a revoke
                  'kalmex_connection_may_change',
                  # migration 20261207120000: a permission the provider refused for one
                  # service leaves the connection's granted scopes (server only)
                  'kalmex_connection_scope_lost')
for _fn in CONNECTION_FNS:
    ID_ARGS[(_fn, 'p_connection')] = ('kalmex_connections', 'id')
ID_ARGS[('kalmex_connection_complete', 'p_attempt')] = ('kalmex_connection_attempts', 'id')
ID_ARGS[('kalmex_recover_document', 'p_document')] = ('kalmex_conversation_sources', 'id')
ID_ARGS[('kalmex_picture_transcription_put', 'p_attachment')] = ('kalmex_conversation_sources', 'id')
# inline approvals in the chat (migration 20261027100000): the thread and the message an
# action is proposed in, and the approval a decision or a result names
ID_ARGS[('kalmex_chat_approval_propose_v2', 'p_conversation')] = ('kalmex_chat_sessions', 'id')
ID_ARGS[('kalmex_chat_approval_propose_v2', 'p_turn')] = ('kalmex_chat_turns', 'id')
ID_ARGS[('kalmex_chat_approval_decide', 'p_approval')] = ('kalmex_chat_approvals', 'id')
ID_ARGS[('kalmex_chat_approval_decide', 'p_conversation')] = ('kalmex_chat_sessions', 'id')
ID_ARGS[('kalmex_chat_approval_finish', 'p_approval')] = ('kalmex_chat_approvals', 'id')
# the agent runtime (migration 20261029200000): a receipt names its thread and, when it has
# them, the message, the background job and the approval of its outcome
ID_ARGS[('kalmex_agent_receipt_record', 'p_conversation')] = ('kalmex_chat_sessions', 'id')
ID_ARGS[('kalmex_agent_receipt_record', 'p_turn')] = ('kalmex_chat_turns', 'id')
ID_ARGS[('kalmex_agent_receipt_record', 'p_job')] = ('kalmex_jobs', 'id')
ID_ARGS[('kalmex_agent_receipt_record', 'p_approval')] = ('kalmex_chat_approvals', 'id')
# facts, corrections and forgetting (migration 20261110120000): the
# message a fact is kept from, and the facts a person forgets, corrects or confirms
ID_ARGS[('kalmex_fact_remember', 'p_turn')] = ('kalmex_chat_turns', 'id')
ID_ARGS[('kalmex_fact_remember_v2', 'p_turn')] = ('kalmex_chat_turns', 'id')
ID_ARGS[('kalmex_fact_forget_soft', 'p_facts')] = ('kalmex_stated_facts', 'id')
ID_ARGS[('kalmex_fact_forget_soft', 'p_request')] = ('kalmex_requests', 'id')
ID_ARGS[('kalmex_fact_restore', 'p_replace')] = ('kalmex_stated_facts', 'id')
# how many sent mails and saved files used the facts a person is about to forget (their own, completed)
ID_ARGS[('kalmex_fact_copy_counts', 'p_facts')] = ('kalmex_stated_facts', 'id')
for _fn in ('kalmex_fact_correct', 'kalmex_fact_confirm', 'kalmex_fact_forget_begin',
            'kalmex_fact_undo', 'kalmex_fact_restore'):
    ID_ARGS[(_fn, 'p_fact')] = ('kalmex_stated_facts', 'id')
# the request record (migration 20261114120000): a request names its chat; a new request's
# id is also its turn's id (a new id: in use in another business is refused); everything else names a request, a
# work item, a step, a job, a card or a plan version that must exist in the caller's business
ID_ARGS[('kalmex_request_begin', 'p_conversation')] = ('kalmex_chat_sessions', 'id')
ID_ARGS[('kalmex_request_begin', 'p_request')] = ('kalmex_requests', 'id')
ID_ARGS_ALSO[('kalmex_request_begin', 'p_request')] = ('kalmex_chat_turns', 'id')
ID_ARGS[('kalmex_request_begin', 'p_origin_ref')] = ('kalmex_requests', 'id')
for _fn in ('kalmex_request_answer', 'kalmex_request_outcome', 'kalmex_request_fail', 'kalmex_request_live',
            'kalmex_request_receipt_record', 'kalmex_request_outcome_v4', 'kalmex_request_event_v2', 'kalmex_request_note_v2'):
    ID_ARGS[(_fn, 'p_request')] = ('kalmex_requests', 'id')
ID_ARGS[('kalmex_request_event_v2', 'p_conversation')] = ('kalmex_chat_sessions', 'id')
# the one begin trip names its chat, its request (with the request's turn) and the request a form or a retry
# answers; the release names its chat and request; routing names its request
ID_ARGS[('kalmex_front_begin', 'p_conversation')] = ('kalmex_chat_sessions', 'id')
ID_ARGS[('kalmex_front_begin', 'p_request')] = ('kalmex_requests', 'id')
ID_ARGS_ALSO[('kalmex_front_begin', 'p_request')] = ('kalmex_chat_turns', 'id')
ID_ARGS[('kalmex_front_begin', 'p_origin_ref')] = ('kalmex_requests', 'id')
ID_ARGS[('kalmex_front_release', 'p_conversation')] = ('kalmex_chat_sessions', 'id')
ID_ARGS[('kalmex_front_release', 'p_request')] = ('kalmex_requests', 'id')
ID_ARGS[('kalmex_front_beat', 'p_request')] = ('kalmex_requests', 'id')
ID_ARGS[('kalmex_request_routing_add', 'p_request')] = ('kalmex_requests', 'id')
ID_ARGS[('kalmex_request_receipt_record', 'p_conversation')] = ('kalmex_chat_sessions', 'id')
ID_ARGS[('kalmex_request_receipt_record', 'p_work_item')] = ('kalmex_work_items', 'id')
ID_ARGS[('kalmex_request_receipt_record', 'p_step')] = ('kalmex_work_steps', 'id')
ID_ARGS[('kalmex_request_receipt_record', 'p_job')] = ('kalmex_jobs', 'id')
ID_ARGS[('kalmex_request_receipt_record', 'p_approval')] = ('kalmex_chat_approvals', 'id')
for _fn in ('kalmex_work_update', 'kalmex_work_plan_propose', 'kalmex_work_plan_propose_v2'):
    ID_ARGS[(_fn, 'p_work_item')] = ('kalmex_work_items', 'id')
# the planner (migration 20261115120000): every work function names an existing work item, a settlement its ledger row
for _fn in ('kalmex_work_reserve_v2', 'kalmex_work_settle'):
    ID_ARGS[(_fn, 'p_work_item')] = ('kalmex_work_items', 'id')
ID_ARGS[('kalmex_work_settle', 'p_ledger_id')] = ('kalmex_usage_ledger', 'id')
# the 5-argument plan propose names the item's own request (an existing row of the business)
for _fn in ('kalmex_work_plan_propose', 'kalmex_work_plan_propose_v2'):
    ID_ARGS[(_fn, 'p_request')] = ('kalmex_requests', 'id')
# the output writer with the stop rule names its request
ID_ARGS[('kalmex_request_output_put', 'p_request')] = ('kalmex_requests', 'id')
# the resolver's one read names the chat it resolves for (an existing chat of the business)
ID_ARGS[('kalmex_model_choice_inputs', 'p_chat')] = ('kalmex_chat_directory', 'id')
ID_ARGS[('kalmex_pick_model', 'p_chat')] = ('kalmex_chat_directory', 'id')
ID_ARGS[('kalmex_open_items_delivery', 'p_chat')] = ('kalmex_chat_directory', 'id')
ID_ARGS[('kalmex_open_items_delivery', 'p_request')] = ('kalmex_requests', 'id')

ID_ARGS[('kalmex_open_item_rows', 'p_chat')] = ('kalmex_chat_directory', 'id')
ID_ARGS[('kalmex_open_item_claim', 'p_chat')] = ('kalmex_chat_directory', 'id')
ID_ARGS[('kalmex_open_item_claim', 'p_request')] = ('kalmex_requests', 'id')
ID_ARGS[('kalmex_open_item_lookup', 'p_request')] = ('kalmex_requests', 'id')

# Id arguments that name a row which must already exist (not a new id the call creates). For these the
# guard also refuses an id that exists nowhere in the caller's business, with the same answer as an id
# of another business ("not found in this business"), so the answer never tells the two apart. For a
# new id (a turn, an event, a spending operation the call creates) an id in use elsewhere is refused
# too; a fresh one is accepted.
EXISTING: set[tuple[str, str]] = {
    ('kalmex_profile_decide', 'p_suggestion'),
    ('kalmex_research_save', 'p_conversation'),
    ('kalmex_recover_document', 'p_document'),
    ('kalmex_deck_change', 'p_deck'),
    ('kalmex_chat_rename', 'p_chat'),
    ('settle_kalmex_usage', 'p_id'),
    ('kalmex_chat_release_turns', 'p_conversation'), ('kalmex_chat_result_share', 'p_result'), ('kalmex_chat_share', 'p_chat'),
    # a reconnect, a removal, a rename, a lease, a stored token and a state name an existing
    # connection (a new sign-in passes no connection: a null id is no lookup); the completion's attempt exists
    ('kalmex_connection_begin', 'p_connection'), ('kalmex_connection_remove', 'p_connection'),
    ('kalmex_connection_rename', 'p_connection'), ('kalmex_connection_lease', 'p_connection'),
    ('kalmex_connection_store_access', 'p_connection'), ('kalmex_connection_set_status', 'p_connection'),
    ('kalmex_connection_shared', 'p_connection'), ('kalmex_connection_complete', 'p_attempt'),
    ('kalmex_connection_may_change', 'p_connection'), ('kalmex_connection_scope_lost', 'p_connection'),
    # an action is proposed in an existing thread (and message, when one is named; a null
    # message is no lookup), and a decision or a result names an existing approval
    ('kalmex_chat_approval_propose_v2', 'p_conversation'), ('kalmex_chat_approval_propose_v2', 'p_turn'),
    ('kalmex_chat_approval_decide', 'p_approval'), ('kalmex_chat_approval_finish', 'p_approval'),
    ('kalmex_chat_approval_decide', 'p_conversation'),
    # every id a receipt names must exist (a null message, job or approval is no lookup)
    ('kalmex_agent_receipt_record', 'p_conversation'), ('kalmex_agent_receipt_record', 'p_turn'),
    ('kalmex_agent_receipt_record', 'p_job'), ('kalmex_agent_receipt_record', 'p_approval'),
    # a fact is kept from an existing message; a correction and a confirmation name an existing fact
    ('kalmex_fact_remember', 'p_turn'), ('kalmex_fact_remember_v2', 'p_turn'),
    ('kalmex_fact_copy_counts', 'p_facts'), ('kalmex_fact_correct', 'p_fact'), ('kalmex_fact_confirm', 'p_fact'),
    # a staged forget begins on an existing fact, as every other forget (a fact gone answers
    # at the guard, never from the body with the guard's own words)
    ('kalmex_fact_forget_begin', 'p_fact'),
    # an Undo names an existing fact
    ('kalmex_fact_undo', 'p_fact'), ('kalmex_fact_restore', 'p_fact'), ('kalmex_fact_forget_soft', 'p_facts'),
    ('kalmex_mind_facts_back', 'p_facts'),
    # the request record: everything but a new request's own id names an existing row (a null origin, work item,
    # step, job or card of a receipt is no lookup)
    ('kalmex_request_begin', 'p_conversation'), ('kalmex_request_begin', 'p_origin_ref'),
    ('kalmex_request_answer', 'p_request'), ('kalmex_request_outcome', 'p_request'), ('kalmex_request_fail', 'p_request'),
    ('kalmex_request_outcome_v4', 'p_request'), ('kalmex_request_live', 'p_request'), ('kalmex_request_note_v2', 'p_request'),
    ('kalmex_request_event_v2', 'p_conversation'), ('kalmex_request_event_v2', 'p_request'),
    ('kalmex_request_receipt_record', 'p_conversation'), ('kalmex_request_receipt_record', 'p_request'),
    ('kalmex_request_receipt_record', 'p_work_item'), ('kalmex_request_receipt_record', 'p_step'),
    ('kalmex_request_receipt_record', 'p_job'), ('kalmex_request_receipt_record', 'p_approval'),
    # every work function names an existing work item, request or ledger row
    ('kalmex_work_update', 'p_work_item'), ('kalmex_work_plan_propose', 'p_work_item'),
    ('kalmex_work_settle', 'p_work_item'), ('kalmex_work_settle', 'p_ledger_id'),
    ('kalmex_work_plan_propose', 'p_request'), ('kalmex_work_plan_propose_v2', 'p_request'),
    ('kalmex_work_plan_propose_v2', 'p_work_item'), ('kalmex_work_reserve_v2', 'p_work_item'),
    ('kalmex_request_output_put', 'p_request'),
    ('kalmex_model_choice_inputs', 'p_chat'),
    ('kalmex_pick_model', 'p_chat'),
}
# where an existing row may live, when it can be more than the one table of ID_ARGS
EXISTING_IN: dict[tuple[str, str], list[tuple[str, str]]] = {}

# Ids inside JSON arguments. Every jsonb argument of every callable
# function is declared here. JSON_IDS names each path whose id the function looks a row up by, with
# the row's table and column and its kind: 'existing' (the row must exist; the negative suite puts
# A's real row there, one path at a time inside B's valid call, and expects exactly the answer an id
# that exists nowhere gets) or 'new' (an id the call may create, like a new work item: A's id must be
# refused as "not found in this business"); either way nothing of A may change. JSON_NO_IDS
# says why an argument carries no looked-up id; JSON_NOT_LOOKED_UP says why an id-like key that a
# function body reads (a key ending in "id" or "ids") is no lookup; JSON_WORKER lists the functions
# reachable only with a job's worker token (the job binds the business; jobs belong to the job worker). The suite
# fails on an undeclared argument and on an id-like key in a body that nothing here names.
JSON_IDS: dict[tuple[str, str], dict[str, tuple[str, str, str]]] = {
    # the fact a newly kept one replaces must be the business's own
    ('kalmex_fact_remember', 'p_facts'): {'[].replaces': ('kalmex_stated_facts', 'id', 'existing')},
    ('kalmex_fact_remember_v2', 'p_facts'): {'[].replaces': ('kalmex_stated_facts', 'id', 'existing')},
    # one request of the log (job type, model, tokens, cost) stored as the row, with the background
    # job of the one brain it belongs to; the job must be the business's own (a same-business reference)
    ('kalmex_ai_request_record', 'p_entry'): {'job_id': ('kalmex_jobs', 'id', 'existing')},
    # the request record: a work answer names its request's work item; a delegate outcome may name the new work
    # item and its new handle job; an output names a new id, its request's work item, a saved result of the chat and
    # an earlier output it replaces
    ('kalmex_request_answer', 'p_answer'): {'work_item_id': ('kalmex_work_items', 'id', 'existing')},
    ('kalmex_request_outcome', 'p_outcome'): {'work.id': ('kalmex_work_items', 'id', 'new'),
                                              'work.job_id': ('kalmex_jobs', 'id', 'new')},
    # the leased outcome that stamps a work's models names the same rows
    ('kalmex_request_outcome_v4', 'p_outcome'): {'work.id': ('kalmex_work_items', 'id', 'new'),
                                                 'work.job_id': ('kalmex_jobs', 'id', 'new')},
    # the same output with the stop rule
    ('kalmex_request_output_put', 'p_output'): {'id': ('kalmex_request_outputs', 'id', 'new'),
                                                'work_item_id': ('kalmex_work_items', 'id', 'existing'),
                                                'result_id': ('kalmex_chat_results', 'id', 'existing'),
                                                'revision_of': ('kalmex_request_outputs', 'id', 'existing')},
    # the engine's move to an outward action's card names the card
    ('kalmex_work_update', 'p_change'): {'approval_id': ('kalmex_chat_approvals', 'id', 'existing')},
    # the one begin trip reserves the first call's ledger row under its new id
    ('kalmex_front_begin', 'p_call'): {'call_id': ('kalmex_usage_ledger', 'id', 'new')},
}
JSON_NO_IDS: dict[tuple[str, str], str] = {
    ('kalmex_request_outcome_v4', 'p_dropped'): 'catalogue model names, routing layers and reason codes',
    ('kalmex_request_note_v2', 'p_data'): "the note's own typed fields (a slip record or a price mark), stored as its data; "
                                          'no business row is looked up',
    ('kalmex_request_event_v2', 'p_data'): "the event's own typed fields, stored as its data; no business row is looked up",
    ('kalmex_profile_save', 'p_patch'): 'Profile values only; no row lookups.',
    ('kalmex_create_workspace_with_settings', 'p_settings'): 'starting settings of the business the call makes '
                                                             '(time zone, currency, language, country); no row ids',
    ('kalmex_research_save', 'p_sources'): 'Search snippets, source URLs, provider and timestamps; no row lookups.',
    ('kalmex_deck_change', 'p_layout'): 'Fixed catalog keys and local widget labels, no business row ids.',
    ('compare_kalmex_owner_settings', 'p_previous'): 'settings values, compared with the own settings row',
    ('compare_kalmex_owner_settings', 'p_changed'): 'settings values',
    # feature flags: service-only functions, refused to people
    ('kalmex_flag_save', 'p_flag'): 'flag settings and group keys; no business row is looked up',
    ('kalmex_flag_group_save', 'p_group'): "the group's description and its member business ids, stored as "
                                            "the group's audience, never used to look up a business row",
    # usage ledger (server only)
    ('enqueue_kalmex_scheduled_jobs', 'p_items'): "the dispatcher's schedule items; each names its business, "
                                                  'checked by require_workspace_access before it is queued',
    ('settle_kalmex_usage', 'p_units'): 'token, second and character counts of the charge, stored with it',
    ('settle_kalmex_usage', 'p_receipt'): "the provider's own usage numbers, stored with the charge",
    ('record_kalmex_system_usage', 'p_units'): 'token, second and character counts of a system charge, stored with it',
    # the model router: server-only functions, refused to people
    ('kalmex_ai_models_store', 'p_models'): "the provider's model list (names, dates, capabilities as listed); "
                                            'no business row is looked up',
    # inline approvals: server-only functions, refused to people
    ('kalmex_chat_approval_propose_v2', 'p_payload'): "the action's arguments for its handler, stored as the row's "
                                                      "payload; a forget card's ids are resolved against the author",
    ('kalmex_chat_approval_finish', 'p_result'): "what the one execution returned, stored as the row's result; "
                                                 'no business row is looked up',
    # the agent runtime: server-only functions, refused to people
    ('kalmex_agent_receipt_record', 'p_entry'): "the receipt's part, action, kind, status, summary and detail, stored "
                                                'as the row; no business row is looked up',
    # the request record
    ('kalmex_request_routing_add', 'p_routing'): 'routing keys of the request itself; no row is looked up',
    ('kalmex_request_fail', 'p_failure'): 'a typed failure (code, plain key), the plain words of the turn, timing '
                                          'and the turn figures; no business row is looked up',
    ('kalmex_request_receipt_record', 'p_entry'): "the receipt's part, action, kind, status, summary and detail, "
                                                  'stored as the row, and the told state sent on the stream; no '
                                                  'business row is looked up',
    ('kalmex_work_plan_propose', 'p_plan'): 'a plan version (steps with their counts, the price inputs, what changed, '
                                            'the edit asked for, routing), stored as the row; no business row is '
                                            'looked up',
    # the live channel's watcher (service role only, no business named; WORKER_FUNCTIONS)
    ('kalmex_live_marks', 'p_keys'): '[business, person] pairs of the live lines of the calling backend process; '
                                     'only kalmex_private.live_marks is read by them (the newest note number), no '
                                     'business row is looked up',
}
JSON_NOT_LOOKED_UP: dict[tuple[str, str], str] = {
    ('kalmex_deck_change', 'id'): 'A deck-local widget identifier validated as a short word; never a business row lookup.',
    ('kalmex_ai_request_record', 'person_id'): 'the person whose request it was, from the verified session; '
                                               'stored on the new row, never used to find a business row',
    ('kalmex_ai_request_record', 'provider_request_id'): "the provider's own request id, stored as text",
    ('enqueue_kalmex_scheduled_jobs', 'user_id'): 'the business of each item, checked by require_workspace_access '
                                                  'before anything is queued for it',
}
# Ids a function body reads from a STORED row of the caller's own request (not from an argument) and DOES look up:
# (function, key) -> (table, column, where the id is stored). No function
# does so today. One that comes needs its own case in the negative suite: B's own stored row naming A's real row, B's
# row of another chat, and an id that exists nowhere, each through B's valid call; all three answered alike, nothing of
# A and nothing of the other chat changed. A key here with no such case fails the suite.
JSON_STORED_IDS: dict[tuple[str, str], tuple[str, str, str]] = {}
JSON_WORKER = {'finish_kalmex_job_action'}

# arguments that look like ids but name no row of their own (checked by the body against the row the call names)
NOT_ROW_IDS: dict[tuple[str, str], str] = {
    ('kalmex_deck_change', 'p_operation'): 'save, undo or restore, never a row identifier',
}
# both only narrow a read whose rows the access rule already chose: a chat of another business, or one the person may not read, is no row (never an error that says it exists)
for _fn in ('kalmex_fact_restore', 'kalmex_fact_forget_soft'):
    NOT_ROW_IDS[(_fn, 'p_person')] = 'compared with the authenticated person'
NOT_ROW_IDS[('kalmex_chat_page', 'p_person')] = 'a filter on the author of the rows the caller may read'
NOT_ROW_IDS[('kalmex_chat_read', 'p_chat')] = 'a filter on the rows the caller may read: another business\'s chat is no row'
NOT_ROW_IDS[('kalmex_fact_trail', 'p_reader')] = 'a request or legacy turn, checked for tenant and author in the body'
NOT_ROW_IDS[('kalmex_fact_trail', 'p_facts')] = 'visible fact ids filtered by workspace and reader rights in the body'
NOT_ROW_IDS[('kalmex_fact_read_v3', 'p_ids')] = 'fact ids filtered by the business named and its row rules in the body; another business id reads nothing'
for _fn in ('reserve_kalmex_usage', 'settle_kalmex_usage'):      # who pays, from the signed-in person or the job
    NOT_ROW_IDS[(_fn, 'p_person')] = 'the acting person, compared in the body with the author of the charge\'s cause, never a row looked up'
NOT_ROW_IDS[('kalmex_fact_forget_finish', 'p_forget')] = 'private forget id checked against workspace and signed-in person'
# migration 20261212100000: the forget's own id is private (kalmex_private.forgets takes no API role) and
# every body checks it against the business; the scan's cursor is the last request id of its previous page, only a
# starting point of a read; the proposed rows are checked one by one by the body against the forget's own facts
for _fn in ('kalmex_fact_forget_facts', 'kalmex_forget_scan_page', 'kalmex_forget_scan_page_v2', 'kalmex_forget_hide', 'kalmex_forget_scan_close',
            'kalmex_forget_abort'):
    NOT_ROW_IDS[(_fn, 'p_forget')] = 'private forget id checked against the business (and, for a person, the forgetter) in the body'
NOT_ROW_IDS[('kalmex_forget_scan_page', 'p_after')] = "the scan's cursor: the last request id of its previous page, only where a read starts"
NOT_ROW_IDS[('kalmex_forget_scan_page_v2', 'p_after')] = "the scan's cursor: the last request id of its previous page, only where a read starts"
JSON_NO_IDS[('kalmex_forget_hide', 'p_rows')] = ("the scan's proposed rows ({reader, id, rule}); the body looks each id up in "
                                                  "this business and checks its rule again, a row that fails is dropped")
JSON_NOT_LOOKED_UP[('kalmex_forget_hide', 'id')] = ("matched only against this business's requests (q.user_id = p_user) and the forget's own "
                                                    "facts; an id of another business matches nothing and its row is dropped, nothing is written for it")

# the random id of the backend process asking for the refresh lease, compared with the
# lease the connection row holds; it names no row
for _fn in ('kalmex_connection_lease', 'kalmex_connection_store_access', 'kalmex_connection_set_status'):
    NOT_ROW_IDS[(_fn, 'p_holder')] = 'the random id of the process holding the refresh lease, compared with the row'
# the browser's id of a deciding click (a repeat gets the same answer) and the execution claim
# handed to the one approving decision; both are compared with the approval's own row and name no row
NOT_ROW_IDS[('kalmex_chat_approval_decide', 'p_click')] = "the browser's id of this click, compared with the approval's own row"
NOT_ROW_IDS[('kalmex_chat_approval_finish', 'p_claim')] = 'the execution claim of the approving decision, compared with the row'
# a receipt's outcome key is its own unique name within the business (a second write of the
# same outcome updates it); it names no other row
NOT_ROW_IDS[('reserve_kalmex_usage', 'p_voice_person')] = 'authenticated actor attribution, compared within the reserved business'
NOT_ROW_IDS[('kalmex_picture_transcription_put', 'p_person')] = 'server-named actor checked for membership and authorship'
NOT_ROW_IDS[('kalmex_picture_transcription_put', 'p_key')] = 'image revision identity scoped to the business and actor'
NOT_ROW_IDS[('kalmex_picture_transcription_put', 'p_claim')] = 'lease token compared with the claim of the named revision'
NOT_ROW_IDS[('kalmex_picture_transcription_release', 'p_key')] = 'image revision identity scoped to the business and actor'
NOT_ROW_IDS[('kalmex_picture_transcription_release', 'p_claim')] = 'lease token compared with the claim of the named revision'
NOT_ROW_IDS[('kalmex_agent_receipt_record', 'p_key')] = "the outcome's own key, unique within the business; names no other row"
# the one loop (backend/services/mind, 20270104100000_mind.sql): public functions that hold their own checks
for _fn in ('kalmex_mind_keep', 'kalmex_mind_document'):
    ID_ARGS[(_fn, 'p_request')] = ('kalmex_requests', 'id')
ID_ARGS[('kalmex_mind_document', 'p_id')] = ('kalmex_jobs', 'id')
ID_ARGS[('kalmex_mind_action_takeover', 'p_conversation')] = ('kalmex_chat_sessions', 'id')
for _arg in ('p_question', 'p_request'):
    ID_ARGS[('kalmex_mind_answered', _arg)] = ('kalmex_requests', 'id')
for _fn in ('kalmex_mind_action_event', 'kalmex_mind_action_change', 'kalmex_mind_action_again', 'kalmex_mind_action_undone'):
    ID_ARGS[(_fn, 'p_action')] = ('kalmex_chat_approvals', 'id')
NOT_ROW_IDS[('kalmex_mind_action_event', 'p_event_id')] = "the caller's own id of the event, unique within the chat"
NOT_ROW_IDS[('kalmex_mind_action_change', 'p_key')] = "a field of the action, compared with the action's own choices"
# words, a job's sign-in and the facts an exchange held (one_rule_for_words, job_keys)
ID_ARGS[('kalmex_mind_used', 'p_request')] = ('kalmex_requests', 'id')
ID_ARGS[('kalmex_mind_used', 'p_facts')] = ('kalmex_stated_facts', 'id')
ID_ARGS[('kalmex_mind_job_key', 'p_job')] = ('kalmex_mind_jobs', 'id')
ID_ARGS[('kalmex_mind_job_end', 'p_job')] = ('kalmex_mind_jobs', 'id')
ID_ARGS[('kalmex_mind_job_holds', 'p_job')] = ('kalmex_mind_jobs', 'id')
NOT_ROW_IDS[('kalmex_mind_job_holds', 'p_worker')] = 'the lease of the job this call names, compared with it'
ID_ARGS[('kalmex_mind_job_limit', 'p_action')] = ('kalmex_chat_approvals', 'id')
ID_ARGS[('kalmex_mind_card_closed', 'p_action')] = ('kalmex_chat_approvals', 'id')
ID_ARGS[('kalmex_mind_facts_back', 'p_facts')] = ('kalmex_stated_facts', 'id')
NOT_ROW_IDS[('kalmex_mind_facts_back', 'p_person')] = 'compared with the authenticated person'
ID_ARGS[('kalmex_mind_job_end', 'p_request')] = ('kalmex_requests', 'id')
JSON_NO_IDS[('kalmex_mind_job_end', 'p_answer')] = "the end of a job as the answer of its own message; no row is looked up"
JSON_NO_IDS[('kalmex_mind_job_key', 'p_sealed')] = 'a sealed sign-in, stored as it is; no row is looked up'
JSON_NO_IDS[('kalmex_words_shown', 'p_items')] = ("[{request, text}]: a request the caller may not read gives no text back, "
                                                  'so a guessed id tells nothing')
JSON_NO_IDS[('kalmex_mind_keep', 'p_content')] = "an answer's tool calls or a chat summary, stored as they are; no row is looked up"
JSON_NOT_LOOKED_UP[('kalmex_mind_action_event', 'action_id')] = "must equal the call's own p_action"
JSON_NO_IDS[('kalmex_mind_action_event', 'p_data')] = "the action's card; its action_id must be the action the call names"
# the entry of a task in a person's own calendar (services/task_calendar.py): server only, and each holds its own checks
ID_ARGS[('kalmex_task_entry_add', 'p_task')] = ('tasks', 'id')
ID_ARGS[('kalmex_task_entry_add', 'p_connection')] = ('kalmex_connections', 'id')
for _fn in ('kalmex_task_entry_add', 'kalmex_task_entry_ask', 'kalmex_task_entry_end'):
    NOT_ROW_IDS[(_fn, 'p_person')] = "the person the server names, compared with the account's own person or the entry's"
for _fn in ('kalmex_task_entry_ask', 'kalmex_task_entry_end'):
    NOT_ROW_IDS[(_fn, 'p_task')] = "compared with the entries of the named business (an entry outlives its task); an unknown one and another business's answer alike"
NOT_ROW_IDS[('kalmex_task_entry_end', 'p_connection')] = "kept only when it is this person's own account of this business, the one the entry is in"
JSON_NO_IDS[('kalmex_task_entry_add', 'p_said')] = 'what the task says (title, day, time), compared with the task; no row is looked up'
JSON_NO_IDS[('kalmex_task_entry_end', 'p_wrote')] = 'what the entry says (title, day, time), stored as it is; no row is looked up'
NOT_ROW_IDS[('kalmex_request_receipt_record', 'p_key')] = "the outcome's own key, unique within the business; names no other row"
# the engine's lease token is compared with the current lease of the row the call names (kalmex_private.leases);
# a reservation is the work item's own (a private row)
for _fn in ('kalmex_work_plan_propose', 'kalmex_work_plan_propose_v2', 'kalmex_work_reserve_v2', 'kalmex_work_update',
            'kalmex_work_settle', 'kalmex_request_live', 'kalmex_request_outcome', 'kalmex_request_fail',
            'kalmex_request_outcome_v4'):
    NOT_ROW_IDS[(_fn, 'p_lease')] = 'the lease token, compared with the current lease of the work item or request named'
NOT_ROW_IDS[('kalmex_front_begin', 'p_person')] = ("the person the server role names; compared with the chat's author "
                                                   "and the business's members, never looked up as a row")
NOT_ROW_IDS[('kalmex_front_beat', 'p_lease')] = "the role's lease token, compared with the request's current front lease"
NOT_ROW_IDS[('kalmex_request_note_v2', 'p_lease')] = "the role's lease token, compared with the request's current front lease"
NOT_ROW_IDS[('kalmex_request_note_v2', 'p_event_id')] = ("the caller's own id of this note, kept with the seq it got: asking "
                                                        "again answers that seq; never looked up as a business row")
NOT_ROW_IDS[('kalmex_request_event_v2', 'p_event_id')] = ("the caller's own id of this event, kept with the seq it got: "
                                                         "asking again answers that seq; never looked up as a business row")
NOT_ROW_IDS[('kalmex_work_settle', 'p_reservation')] = "a reservation of the named work item (a private row of it)"
JSON_NO_IDS[('kalmex_work_plan_propose_v2', 'p_plan')] = JSON_NO_IDS[('kalmex_work_plan_propose', 'p_plan')]
ID_ARGS[('kalmex_result_visit', 'p_work')] = ('kalmex_work_items', 'id')
ID_ARGS[('kalmex_actions_registry_v2', 'p_work_ids')] = ('kalmex_work_items', 'id')
JSON_NO_IDS[('kalmex_actions_registry_v2', 'p_error_codes')] = ("the backend's table of known approval error words (code to words); "
                                                                 'compared with stored text, no row is looked up')
for _key in ('id', 'request_id'):
    JSON_NOT_LOOKED_UP[('kalmex_actions_registry_v2', _key)] = ("a key of the waiting list the body built itself from this "
                                                               "business's rows, never a value of the caller")
JSON_NOT_LOOKED_UP[('kalmex_actions_registry_v2', 'work_item_id')] = (
    "the stored payload of this business's approval, joined only to a work of the same business, chat and author")
ID_ARGS[('kalmex_actions_registry_v4', 'p_work_ids')] = ('kalmex_work_items', 'id')
JSON_NO_IDS[('kalmex_actions_registry_v4', 'p_error_codes')] = JSON_NO_IDS[('kalmex_actions_registry_v2', 'p_error_codes')]
for _key in ('id', 'request_id'):
    JSON_NOT_LOOKED_UP[('kalmex_actions_registry_v4', _key)] = ("a key of the waiting list the body built itself from this "
                                                               "business's rows, never a value of the caller")
JSON_NOT_LOOKED_UP[('kalmex_actions_registry_v4', 'work_item_id')] = (
    "the stored payload of this business's approval, joined only to a work of the same business, chat and author")
NOT_ROW_IDS[('kalmex_actions_registry_v4', 'p_keys')] = ("only narrows the rows the caller may read anyway: a key of another "
                                                        "business or of a row that is gone matches nothing")
NOT_ROW_IDS[('kalmex_action_facts', 'p_events')] = ("log lines of this business the caller may read, matched with the business "
                                                   "and the reader's rights in one condition: any other id matches nothing")
JSON_NO_IDS[('kalmex_research_keep', 'p_sources')] = ("the research record's sources: the query and what the search returned, no row ids; "
                                                       "the server's own writer, which names its request and chat in the other arguments")
# the 5-argument public wrapper
# replaces any ledger_id in p_call with its own p_call_id, so the supplied one is never looked up
JSON_NO_IDS[('kalmex_work_reserve_v2', 'p_call')] = 'Call counts and rates. The public wrapper discards the supplied ledger ID.'
JSON_NOT_LOOKED_UP[('kalmex_work_reserve_v2', 'ledger_id')] = ("the wrapper replaces it with the call's own p_call_id; "
                                                               'the supplied one is never looked up')

# the open and the close of a paid call (their own guard section in 20261118120400): the call id is made by the
# caller before anything is written (a new id); the function reads it only through its link to the named work item
for _fn in ('kalmex_work_reserve_v2', 'kalmex_work_settle'):
    NOT_ROW_IDS[(_fn, 'p_call_id')] = "the paid call's own id, made by the caller; checked through its link to the named item"

# the per-person check of every argument that names a chat, a review of chats
# or a saved result. read: the person's own chat or a shared one; write: the person's own chat;
# review / result: the person's own review or saved result. Owners and admins get no extra access.
CHAT_ACCESS: dict[tuple[str, str], str] = {
    ('kalmex_chat_release_turns', 'p_conversation'): 'write',
    ('kalmex_chat_result_share', 'p_result'): 'result',
    ('kalmex_chat_share', 'p_chat'): 'write',
}
# The same per-person check for functions of a later private part (their bodies live in kalmex_private; the
# part's generated guard adds the check). Kept apart: the chat part (part 3) checks that every CHAT_ACCESS
# argument exists in its own database, where these functions do not exist yet.
CHAT_ACCESS_PRIVATE: dict[tuple[str, str], str] = {
    ('kalmex_chat_rename', 'p_chat'): 'write',
    ('kalmex_research_save', 'p_conversation'): 'write',
    # a decision names its thread; only its author decides
    ('kalmex_chat_approval_decide', 'p_conversation'): 'write',
    # Only the chat's author begins a turn in it, also one that waits
    # the v2 begin and snapshot functions (20261128130000) exist only after part 3's database: own the check here
    # only the chat's author begins a request or adds an event in it (the functions that name a request or a work
    # item check the person in their bodies: require_chat_access on the chat of the row they name)
    ('kalmex_request_begin', 'p_conversation'): 'write',
    ('kalmex_request_event_v2', 'p_conversation'): 'write',
    ('kalmex_request_receipt_record', 'p_conversation'): 'write',
    # only the chat's author begins a request through the one trip, or releases it
    ('kalmex_front_begin', 'p_conversation'): 'write',
    ('kalmex_front_release', 'p_conversation'): 'write',
}

HEADER = LEFT.get('heading', '-- Accounts and workspace isolation, part 4 of 4.\n') + """\
-- GENERATED by db/tools/function_guards.py from the functions of the earlier migrations; do not edit
-- by hand, change the generator and rerun it.
--
-- Every database function the signed-in role may call checks workspace membership first. For each
-- function below the original moves to the private schema kalmex_private and a guard with the same
-- name and signature takes its place in public: it runs
-- kalmex_private.require_workspace_access(<workspace named by the call>) and then the original.
-- The service role (job worker) passes the guard without a membership check.
--
-- Every row id the call names (a lead, a job, a chat, a turn, a spending operation ...) must belong to
-- that workspace too: kalmex_private.require_ids_in_workspace refuses the call when a row with that id
-- is stored for another workspace. So B's workspace with A's ids is refused before the body runs. An id
-- that must name an existing row and names none in the workspace gets the same answer
-- (kalmex_private.require_ids_present), so the answer never tells another business's id from no id.
-- The ledger functions (spending, receipts, guide history, mission progress, cost recovery) are
-- callable by the service role only: the backend calls them for the request's own workspace. So is
-- recording a recipient's call permission, which only the phone provider's signed callback may do.
--
-- To change one of these functions later: change kalmex_private.<name> (the body). Replacing the
-- public one would drop its guard; db/tests/test_workspace_row_rules.py fails if any function the
-- signed-in role can call has no guard, and db/tests/test_function_row_ids.py calls every function
-- with another workspace's id in each id argument.

-- ---------------------------------------------------------------- row ids belong to the workspace

create or replace function kalmex_private.require_ids_in_workspace(
  p_workspace uuid, p_table text, p_column text, p_ids text[]) returns void
language plpgsql stable security definer set search_path = '' as $$
declare
  v_other boolean;
  v_type text;
begin
  if p_ids is null or cardinality(p_ids) = 0 then
    return;
  end if;
  select format_type(a.atttypid, null) into v_type from pg_attribute a
  where a.attrelid = format('public.%I', p_table)::regclass and a.attname = p_column and not a.attisdropped;
  if v_type is null then
    raise exception 'unknown id column %.%', p_table, p_column;
  end if;
  if v_type = 'uuid' then
    execute format('select exists (select 1 from public.%I t where t.%I = any($1::uuid[]) and t.user_id is distinct from $2)',
                   p_table, p_column) into v_other using
      array(select x from unnest(p_ids) x where x ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'), p_workspace;
  else
    execute format('select exists (select 1 from public.%I t where t.%I::text = any($1) and t.user_id is distinct from $2)',
                   p_table, p_column) into v_other using p_ids, p_workspace;
  end if;
  if v_other then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
end $$;
revoke all on function kalmex_private.require_ids_in_workspace(uuid, text, text, text[]) from public, anon;
grant execute on function kalmex_private.require_ids_in_workspace(uuid, text, text, text[]) to authenticated, service_role;
comment on function kalmex_private.require_ids_in_workspace(uuid, text, text, text[]) is
  'Refuses (42501) when a row of the table with one of these ids belongs to another workspace. Used by every function guard for its id arguments.';

create or replace function kalmex_private.require_ids_present(
  p_workspace uuid, p_tables text[], p_columns text[], p_ids text[]) returns void
language plpgsql stable security definer set search_path = '' as $$
declare
  v_id text;
  v_found boolean;
  v_type text;
  i int;
begin
  foreach v_id in array coalesce(p_ids, '{}'::text[]) loop
    continue when v_id is null;
    v_found := false;
    for i in 1 .. cardinality(p_tables) loop
      select format_type(a.atttypid, null) into v_type from pg_attribute a
      where a.attrelid = format('public.%I', p_tables[i])::regclass and a.attname = p_columns[i] and not a.attisdropped;
      if v_type = 'uuid' then
        continue when v_id !~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$';
        execute format('select exists (select 1 from public.%I t where t.%I = $1::uuid and t.user_id = $2)',
                       p_tables[i], p_columns[i]) into v_found using v_id, p_workspace;
      else
        execute format('select exists (select 1 from public.%I t where t.%I::text = $1 and t.user_id = $2)',
                       p_tables[i], p_columns[i]) into v_found using v_id, p_workspace;
      end if;
      exit when v_found;
    end loop;
    if not v_found then
      raise exception 'not found in this business' using errcode = '42501';
    end if;
  end loop;
end $$;
revoke all on function kalmex_private.require_ids_present(uuid, text[], text[], text[]) from public, anon;
grant execute on function kalmex_private.require_ids_present(uuid, text[], text[], text[]) to authenticated, service_role;
comment on function kalmex_private.require_ids_present(uuid, text[], text[], text[]) is
  'Refuses (42501, the same answer as for another workspace''s id) when an id that must name an existing row names none in this workspace.';
"""


def anchor(args: list[str]) -> str | None:
    if 'p_worker' in args:
        return None
    for name in DIRECT:
        if name in args:
            return name
    if 'p_session' in args:
        return SESSION_ANCHOR
    if 'p_suggestion' in args:
        return SUGGESTION_ANCHOR
    return None


def build(dsn: str, part: 'Part | None' = None) -> str:
    """The SQL of one generated part (default: part 1). Part 1 guards every function of the
    migrations before it; a later part guards only the functions its own migrations create, and
    re-writes the guards of earlier functions that now need a role (ROLE_GATED)."""
    part = part or PARTS[0]
    if part.chat:
        return build_chat(dsn, part)
    only = part.functions() if part.sources else None
    import psycopg
    with psycopg.connect(dsn) as c:
        rows = c.execute("""
            select p.oid, p.proname, coalesce(p.proargnames, '{}'), p.pronargs,
                   pg_get_function_arguments(p.oid), pg_get_function_identity_arguments(p.oid),
                   pg_get_function_result(p.oid), p.proretset, p.provolatile, p.prorettype = 'trigger'::regtype,
                   array(select format_type(t, null) from unnest(p.proargtypes) t)
            from pg_proc p join pg_namespace n on n.oid = p.pronamespace
            where n.nspname = %s and p.prokind = 'f'
              and not exists (select 1 from pg_depend d where d.objid = p.oid and d.deptype = 'e')
            order by p.proname, p.oid""", ('kalmex_private' if part.private else 'public',)).fetchall()
    ledger = server_only_when_written()
    if (part.number or 0) < 18:
        # the work engine's functions are the server's; the parts before the request record stay exactly as they were
        # generated
        ledger = ledger - work_functions()
    if part.number == 12:
        # These parked writers were service-only when part 12 shipped. Their SQL grants still
        # apply even though the backend no longer calls them or lists them in its live roles.
        ledger = ledger | set(LEFT.get('part_12', ()))
    guarded, service_only, unclassified = [], [], []
    for oid, name, argnames, nargs, args_full, args_ident, result, retset, volatility, trigger, argtypes in rows:
        if trigger or name in PURE:
            continue
        if name in WORKSPACE_API:
            continue
        if only is not None and name not in only:
            continue
        if (name, nargs) in part.keep:
            continue
        inputs = list(argnames[:nargs])
        a = anchor(inputs)
        if a is None and part.private and 'p_workspace' in inputs and 'p_worker' not in inputs:
            a = 'p_workspace'
        if a is None:
            service_only.append((name, args_ident))
            continue
        checks = []
        for arg, typ in zip(inputs, argtypes):
            if arg in DIRECT or arg == a or (arg == 'p_session' and a == SESSION_ANCHOR):
                continue          # the workspace anchor itself
            looks_like_id = typ in ('uuid', 'uuid[]') or (
                typ == 'text' and (arg.endswith(('_id', '_key', '_operation', '_claim', '_token')) or arg in ('p_key', 'p_id')))
            if not looks_like_id:
                continue
            if (name, arg) in NOT_ROW_IDS:
                continue
            if (name, arg) not in ID_ARGS:
                unclassified.append(f'{name}.{arg} ({typ})')
                continue
            value = f'{arg}::text[]' if typ.endswith('[]') else f'array[{arg}::text]'
            for table, column in [ID_ARGS[(name, arg)]] + ([ID_ARGS_ALSO[(name, arg)]] if (name, arg) in ID_ARGS_ALSO else []):
                checks.append(f"perform kalmex_private.require_ids_in_workspace(v_workspace, '{table}', '{column}', {value});")
            if (name, arg) in EXISTING:
                homes = EXISTING_IN.get((name, arg), [ID_ARGS[(name, arg)]])
                tables = ', '.join(f"'{t}'" for t, _ in homes)
                columns = ', '.join(f"'{c}'" for _, c in homes)
                checks.append(f"perform kalmex_private.require_ids_present(v_workspace, array[{tables}], array[{columns}], {value});")
            if part.private and (name, arg) in CHAT_ACCESS_PRIVATE:
                # a later private part's function that names a thread checks the person too
                checks.append(f"perform kalmex_private.require_chat_access(v_workspace, '{CHAT_ACCESS_PRIVATE[(name, arg)]}', {arg});")
        guarded.append((name, inputs, args_full, args_ident, result, retset, volatility, a, checks, name in ledger))
    if unclassified:
        raise SystemExit('unclassified id arguments (add them to ID_ARGS or NOT_ROW_IDS): ' + ', '.join(unclassified))
    present = {r[1] for r in rows}
    # later migrations add their own server functions; a later part guards only its own
    # (the job worker's own functions, WORKER_FUNCTIONS, take no workspace: service role only, not guarded)
    missing = ((ledger & present & (only if only is not None else present)) - {g[0] for g in guarded}
               - {name for name, _ in service_only}
               # a kept signature (its guard was made by an earlier part and stays) is guarded there, not missing
               - {name for name, _ in part.keep if name not in {g[0] for g in guarded}})
    if missing:
        raise SystemExit(f'LEDGER_FUNCTIONS names functions that are not guarded here: {sorted(missing)}')
    if part.sources:
        return part2_sql(part, guarded, service_only, rows)
    out = [HEADER]
    out.append('-- ---------------------------------------------------------------- guarded functions\n')
    for name, inputs, args_full, args_ident, result, retset, volatility, a, checks, server_only in guarded:
        vol = {'i': 'stable', 's': 'stable', 'v': 'volatile'}[volatility]
        call = f'kalmex_private.{name}({", ".join(inputs)})'
        if retset:
            body = f'return query select * from {call};'
        elif result == 'void':
            body = f'perform {call};'
        else:
            body = f'return {call};'
        id_lines = ''.join(f'\n  {c}' for c in checks)
        callers = 'service_role' if server_only else 'authenticated, service_role'
        note = ('-- server only: the service role only (a job, a verified callback, or the backend for the '
                'request\'s own workspace)\n') if server_only else ''
        out.append(f"""{note}alter function public.{name}({args_ident}) set schema kalmex_private;
revoke all on function kalmex_private.{name}({args_ident}) from public, anon, authenticated;
create function public.{name}({args_full})
returns {result}
language plpgsql {vol} security definer set search_path = public, extensions, pg_temp as $guard$
declare
  v_workspace uuid := {a};
begin
  perform kalmex_private.require_workspace_access(v_workspace);{id_lines}
  {body}
end $guard$;
revoke all on function public.{name}({args_ident}) from public, anon, authenticated;
grant execute on function public.{name}({args_ident}) to {callers};
""")
    out.append('-- ---------------------------------------------------------------- service role only\n')
    out.append('-- Job worker and maintenance functions (no workspace argument, or a worker lease): never callable\n'
               '-- with a person\'s token.\n')
    for name, args_ident in service_only:
        out.append(f'revoke all on function public.{name}({args_ident}) from public, anon, authenticated;\n'
                   f'grant execute on function public.{name}({args_ident}) to service_role;\n')
    return '\n'.join(out)


# These declarations participate in the strict workspace checks. Account totals also accept a
# workspace header, so the suites exercise both the scoped and account-wide calls.
USAGE_PERIOD_WORKSPACE_API = {
    'kalmex_usage_bounds', 'kalmex_usage_open_charges', 'kalmex_usage_business_figures_v2', 'kalmex_usage_figures_v2',
}
WORKSPACE_HEADER_ACCOUNT_API = {'kalmex_usage_account_total'}

WORKSPACE_API = {   # these workspace functions check membership and roles themselves
    'kalmex_invite_delivery_save',
    'kalmex_whoami', 'kalmex_list_workspaces', 'kalmex_create_workspace', 'kalmex_use_workspace', 'kalmex_rename_workspace',
    'kalmex_create_first_workspace', 'kalmex_create_workspace_with_settings', 'kalmex_delete_workspace', 'kalmex_deleted_workspaces', 'kalmex_restore_workspace',
    'kalmex_workspace_members', 'kalmex_create_invite', 'kalmex_workspace_invites', 'kalmex_revoke_invite',
    'kalmex_set_member_role', 'kalmex_remove_member', 'kalmex_workspace_owner_emails',
}

# Migration 20261027000000: the functions of a person's OWN account. They name no
# business: each acts only on the signed-in person of a live session (kalmex_private.signed_in_person()),
# or, for kalmex_not_me, only on the person a one-time alert code was sent to. They check that themselves,
# like the other guarded functions, so the suites treat them alike (WORKSPACE_API includes them). The negative
# suite's category 11 calls each one as B with A's account values (ACCOUNT_ID_ARGS) and checks that
# nothing of A shows or changes. The alert job's and the socket watcher's functions are service role only.
ACCOUNT_API = {
    'kalmex_security_account_hit',
    # the caller's own session activity and the one-use admission of its own password session
    'kalmex_session_touch',
    'kalmex_sign_in_state', 'kalmex_save_recovery_codes', 'kalmex_use_recovery_code', 'kalmex_use_recovery_code_counted', 'kalmex_my_sign_ins',
    'kalmex_end_sign_in', 'kalmex_register_device', 'kalmex_not_me',
    # The removed mail's role line
    'kalmex_notice_context',
    # the mails about a recovery code the caller just used; and whether a new account may be made at all
    'kalmex_queue_recovery_alert', 'kalmex_sign_up_open',
}
ACCOUNT_SERVER_ONLY = {'kalmex_live_sign_ins',
                       # which sign-ins are told, the 24 hour limit and the mail: never by a person's own token
                       'kalmex_sign_ins_to_tell', 'kalmex_alert_throttle_take', 'kalmex_queue_sign_in_alert',
                       'kalmex_account_mail_take', 'kalmex_account_mail_link',
                       'kalmex_account_mail_done'}
# (function, argument) -> which of A's account values the negative suite puts there (category 11)
ACCOUNT_ID_ARGS: dict[tuple[str, str], str] = {
    ('kalmex_end_sign_in', 'p_sign_in'): 'session',
    ('kalmex_use_recovery_code', 'p_hash'): 'recovery_code_hash',
    ('kalmex_use_recovery_code_counted', 'p_hash'): 'recovery_code_hash',
    ('kalmex_register_device', 'p_key_hash'): 'device_key_hash',
    ('kalmex_not_me', 'p_code_hash'): 'guessed_alert_code_hash',   # the code is the proof: a guess changes nothing
    ('kalmex_sign_in_state', 'p_workspace'): 'workspace',
    ('kalmex_notice_context', 'p_workspace'): 'workspace',
    ('kalmex_queue_recovery_alert', 'p_workspace'): 'workspace',
}
WORKSPACE_API |= ACCOUNT_API


ID_ARGS[('kalmex_work_settled_charges', 'p_requests')] = ('kalmex_chat_turns', 'id')


def _read_again(value):
    """A rule as it stands in the lists above: json has no tuple."""
    if isinstance(value, dict):
        return {k: _read_again(v) for k, v in value.items()}
    return tuple(map(_read_again, value)) if isinstance(value, list) else value


for _name, _older in LEFT.get('rules', {}).items():
    if isinstance(_older, dict):
        globals()[_name].update({tuple(k.split(' ')) if ' ' in k else k: _read_again(v) for k, v in _older.items()})
    else:
        globals()[_name].update(tuple(k.split(' ')) if ' ' in k else k for k in _older)


# ------------------------------------------------------------------ later parts

class Part:
    """One generated guard migration. Part 1 covers every function of the migrations before it. A
    later part covers the functions created by its own source migrations (later sessions add a Part
    for their migrations and rerun the generator), plus ROLE_GATED: earlier functions whose guard
    now also needs a role."""

    def __init__(self, out: str, until: str, sources: tuple = (), role_gated: dict | None = None, title: str = '',
                 contract: str = '', chat: bool = False, private: bool = False, number: int | None = None,
                 prefix: str = '', review: bool = False, keep: frozenset = frozenset(), shown: int | None = None):
        # keep: (function, number of arguments) whose body the source replaces with the same signature; their
        # guard of an earlier part stays (a second guard of the same signature cannot be made)
        self.keep = frozenset(keep)
        # review: the part and its sources wait for the owner's review in supabase/review/ (applied
        # only on test databases with KALMEX_APPLY_REVIEW=1, db/migrate.py); the guards are generated the same way
        self.review = review
        self.folder = ROOT / 'supabase' / ('review' if review else 'migrations')
        self.out = self.folder / out
        # the part's number in its file and on the command line, given with the part (number=): fixed once the
        # file exists (a migration is add-only), so a part added between two others takes the
        # next free number, never a place in the list
        self.number = number
        # shown (after a merge of two branches): the number written in the part's file when it differs from `number`,
        # the part's one identity (two lines gave the same numbers before they met; their files never change)
        self.shown = number if shown is None else shown
        # the chat part: every function added since the earlier parts, and the per-person check
        # (CHAT_ACCESS) added to the guards of the earlier chat functions (build_chat)
        self.chat = chat
        self.until = until
        self.sources = tuple(sources)
        self.role_gated = dict(role_gated or {})
        # the older files keep the heading they were written with; it stands beside this file (LEFT)
        self.title = LEFT.get('headings', {}).get(out, {}).get('title', title)
        # the expand-then-contract guard's contract mark: what this part
        # narrows and why; a person reviews it before the first deploy
        self.contract = LEFT.get('headings', {}).get(out, {}).get('contract', contract)
        # private: the source migrations create the bodies in kalmex_private, and the
        # guards of this part are NEW public functions of the same name. Nothing is moved or replaced, so
        # the expand-then-contract guard finds only additions (no mark is needed).
        self.private = private
        # prefix: only the source's functions whose names start with it get a guard; the others
        # are the source's private helpers (never callable with a person's token, revoked from them)
        self.prefix = prefix

    def functions(self) -> set:
        kind = 'private' if self.private else 'made'
        names = {n for source in self.sources for n in old_steps.functions(self.folder / source)[kind]}
        return {n for n in names if n.startswith(self.prefix)} - WORKSPACE_API


PARTS = [
    Part('20261023000300_workspace_function_guards.sql', '20261023000200', number=1),
    Part('20261024000100_settings_function_guards.sql', '20261024000000', number=2,
         sources=('20261024000000_workspace_settings_and_vault.sql',),
         # changing the e-mail reply mode is a workspace setting
         role_gated={'email_reply_set_mode': 'admin'},
         title='Guards for the settings and key vault functions.',
         contract='no release has shipped yet; email_reply_set_mode now needs the admin role (a member is refused), '
                  'and the vault functions these guards wrap were created by 20261024000000 in the same release'),
    Part('20261024140100_chat_history_function_guards.sql', '20261024140000', number=3,
         sources=('20261024140000_chat_history.sql',), chat=True,
         title='Chat history, part 2 of 2.',
         contract='no release has shipped yet; the guards of the chat functions that take a chat, a review or a '
                  'saved result now also check the person (another member of the business is refused), and the four '
                  'new chat functions they wrap were created by 20261024140000 in the same release'),
    Part('20261026120100_ai_model_router_function_guards.sql', '20261026120000', number=4,
         sources=('20261026120000_ai_model_router.sql',), private=True,
         title='Guards for the model router functions (request log, model lists, moves).'),
    # No contract or reviewed mark: the migration guard holds the
    # file until a review before the first deploy.
    Part('20261026000900_s11_function_guards.sql', '20261026000300', number=5,
         sources=('20261026000000_s11_background_jobs.sql', '20261026000100_s11_usage_ledger.sql',
                  '20261026000200_s11_rate_limits.sql', '20261026000300_s11_worker_heartbeat_and_system_spend.sql'),
         title='Guards of the new callable functions.'),
    Part('20261026180100_connection_framework_function_guards.sql', '20261026180000', number=6,
         sources=('20261026180000_connection_framework.sql',), private=True,
         title='Guards for the connection framework functions.'),
    Part('20261026210100_connection_change_check_function_guards.sql', '20261026210000', number=7,
         sources=('20261026210000_connection_change_check.sql',), private=True,
         title='The guard of the role check a disconnect asks before the provider revoke.'),
    # the chat approvals part sits in time order between parts 7 and 8, but takes the next free number (10): parts 8
    # and 9 were written first (decks and router), and their files never change
    Part('20261027100100_chat_approvals_function_guards.sql', '20261027100000', number=10,
         sources=('20261027100000_chat_stream_and_approvals.sql',), private=True,
         title='Guards for the inline approval functions of the chat.'),
    Part('20261028002700_saved_deck_function_guards.sql', '20261028002600', number=8,
         sources=('20261028002600_saved_decks.sql',), private=True,
         title='Workspace guards for saved decks.'),
    Part('20261029120100_smart_router_function_guards.sql', '20261029120000', number=9,
         sources=('20261029120000_smart_router.sql',), private=True,
         title='The guards of the smart router card and decision writers.'),
    Part('20261102002800_metric_count_function_guards.sql', '20261102002700', number=11,
         sources=('20261102002700_metric_counts.sql',), private=True,
         title='Guarded count-only business metrics.'),
    Part('20261029200100_agent_runtime_function_guards.sql', '20261029200000', number=12,
         sources=('20261029200000_agent_runtime.sql',), private=True,
         title='Guards for the agent runtime functions (receipts, schedules).'),
    # the analytics part sits in time order before the agent runtime's, but takes the next free number (13): parts 11
    # and 12 were merged first, and their files never change
    Part('20261029160100_s34_function_guards.sql', '20261029160000', number=13,
         sources=('20261029160000_s34_recovery_analytics.sql',), private=True,
         title='Recovery and consent-based analytics.'),
    # the research part takes the next free number (14): analytics merged first with 13, and its file never changes
    Part('20261029220100_research_function_guards.sql', '20261029220000', number=14,
         sources=('20261029220000_research_records.sql',), private=True,
         title='Workspace and person guards for research records.'),
    # the facts part takes the next free number (15) after research's 14; only the kalmex_ functions of its source are
    # callable (its fact_ helpers stay private)
    Part('20261110120100_stated_facts_function_guards.sql', '20261110120000', number=15,
         sources=('20261110120000_stated_facts.sql',), private=True, prefix='kalmex_',
         title='Guards for the fact functions (remember, forget, correct, confirm).'),
    # the chat context's part takes the next free number (16)
    Part('20261111120100_chat_context_function_guards.sql', '20261111120000', number=16,
         sources=('20261111120000_chat_context.sql',), private=True,
         title='The guard of the turn admission that lets a second message wait.'),
    # receipt truth takes the next free number (17); only the kalmex_ function of its source is callable
    # (usage_tag_ref is the read rule's private helper)
    Part('20261114100100_usage_totals_function_guards.sql', '20261114100000', number=17,
         sources=('20261114100000_usage_ledger_read_by_cause.sql',), private=True, prefix='kalmex_',
         title='The guard of the business usage totals for owners and admins.'),
    # the request record takes the next free number (18); only the kalmex_ functions of its
    # source are callable (its other functions are private helpers and triggers)
    Part('20261114120200_request_record_function_guards.sql', '20261114120100', number=18,
         sources=('20261114120000_request_record.sql',), private=True, prefix='kalmex_',
         title='The guards of the request record functions (begin, outcome, answer, fail, live, event, work update, '
               'stop, steer, receipt, output).'),
    # the plan versions of long work: propose is the server's, decide the person's
    Part('20261114120400_work_plans_function_guards.sql', '20261114120300', number=19,
         sources=('20261114120300_work_plans.sql',), private=True, prefix='kalmex_',
         title="The guards of the plan version functions (propose, the server's; decide, the person's)."),
    # the planner takes the next free number (20). Its source also replaces the bodies of request record functions whose
    # guards the request record's part made and that keep their signature (`keep`): those guards stay as they are
    Part('20261115120100_planner_function_guards.sql', '20261115120000', number=20,
         sources=('20261115120000_planner.sql',), private=True, prefix='kalmex_',
         keep=frozenset({('kalmex_request_answer', 3), ('kalmex_work_update', 3), ('kalmex_work_overview', 1),
                         ('kalmex_work_stop_ref', 2)}),
         title="The guards of the planner functions (leases, the engine's update, reservations and their "
               "settlement, outward actions, the work's answer, wake, pause, resume, edit, a form's answer, the "
               'work settings).'),
    # the conversation role takes 22
    # its first source adds new overloads of the request record's writer functions that name the role's lease
    # (guarded here); no function of the request record is replaced, so part 18 stays as it is. kalmex_front_begin is
    # a work function (service_key_allowlist.WORK_FUNCTIONS): its guard is granted to the service role only. `keep`:
    # the request record's own signatures of the three names its overloads share, guarded by part 18 and untouched
    Part('20261118120100_conversation_writer_function_guards.sql', '20261118120000', number=22,
         sources=('20261118115900_request_record_leases.sql', '20261118120000_conversation_writer.sql'), private=True,
         prefix='kalmex_',
         keep=frozenset({('kalmex_request_outcome', 3), ('kalmex_request_fail', 3), ('kalmex_request_live', 5)}),
         title='The guards of the one begin trip, its release, and the routing and timing additions.'),
    # the plan propose takes the next free number (23): the guard of the 5-argument plan propose (a work function, the
    # service role only). `keep`: the planner's 4-argument propose (part 19) and the begin trip (part 22), whose
    # guards stay as they are (the trip's body is re-created with the same ten arguments)
    Part('20261118120700_conversation_control_function_guards.sql', '20261118120600', number=23,
         sources=('20261118120600_conversation_control.sql',), private=True, prefix='kalmex_',
         keep=frozenset({('kalmex_work_plan_propose', 4), ('kalmex_front_begin', 10)}),
         title='The guard of the plan propose that holds a delegate of a call that held outside content for the '
               'card of the person.'),
    # the tap takes the next free number (24): the guard of the tap that is born whole (the person's token and
    # the service role, like the leased writer overloads). `keep`: the begin trip (part 22), whose body the source
    # re-creates with the same ten arguments; front_form_open is a private helper (no kalmex_ prefix, no guard)
    Part('20261118120900_conversation_tap_function_guards.sql', '20261118120800', number=24,
         sources=('20261118120800_conversation_tap.sql',), private=True, prefix='kalmex_',
         keep=frozenset({('kalmex_front_begin', 10)}),
         title='The guard of the tap that is born whole (its action and its answer in one transaction).'),
    Part('20261118120300_brain_stats_function_guards.sql', '20261118120200', number=21, sources=('20261118120200_brain_stats.sql',), private=True, prefix='kalmex_', title=''
                                                                                                                                                                           'Conversation '
                                                                                                                                                                           'statistics.'),
    # the main branch's three parts below were numbered 21, 22 and 23 there while another branch took 21 to 24; both
    # lines' files exist and never change (add-only), so after the merge of the two lines
    # the main branch's parts take the next free numbers (25, 26, 27) and `shown` keeps the number their files were written
    # with, so the generator still writes each file byte for byte. Rerun them with --part 25, 26 or 27
    Part('20261121100100_birthdays_function_guards.sql', '20261121100000', number=25, shown=21,
         sources=('20261121100000_birthdays.sql',), private=True, prefix='kalmex_',
         title='Workspace guard for birthdays shared with the team.'),
    Part('20261121130100_business_profile_function_guards.sql', '20261121130000', number=26, shown=22,
         sources=('20261121130000_business_profile.sql',), private=True, prefix='kalmex_',
         title='The workspace guards for profile writes and suggestions.'),
    Part('20261122130100_region_calendar_function_guards.sql', '20261122130000', number=27, shown=23,
         sources=('20261122130000_region_calendar.sql',), private=True, prefix='kalmex_',
         title='Guarded count-only metrics for the regional calendar.'),
    # the registry note takes the next free number (28): the guard of a system note on a request (the slip record
    # of a lookup, the price mark of a reply), called with the person's token like the leased writer overloads
    Part('20261124120100_registry_notes_function_guards.sql', '20261124120000', number=28,
         sources=('20261124120000_registry_notes.sql',), private=True, prefix='kalmex_',
         title='The guard of a system note on a request, written by its writer under its lease, and of the open '
               'charges of a period (owners and admins).'),
    Part('20261126120100_registry_work_function_guards.sql', '20261126120050', number=35, shown=31,
         sources=('20261126120050_registry_work_read.sql',), private=True, prefix='kalmex_work_registry',
         title='The workspace guard for the Work registry.'),
    Part('20261126120300_spend_cap_save_function_guards.sql', '20261126120200', number=33, shown=30,
         sources=('20261126120200_spend_cap_save.sql',), private=True, prefix='kalmex_save_spend_cap',
         title='The workspace guard for saving the spend cap.'),
    # the stop rule takes the next free number (29): the guards of the output writer with the stop rule and
    # of the save of a document a work made (under the work's lease, called with the person's token in a request like
    # the leased note writer, never through the service key's lists)
    Part('20261126170100_work_stop_no_writes_function_guards.sql', '20261126170000', number=29,
         sources=('20261126170000_work_stop_no_writes.sql',), private=True, prefix='kalmex_',
         title='The guards of the output writer that adds nothing to a request whose work was asked to stop, and of '
               'the one save of a document a work made, under its lease.'),
    # the claim after stop takes the next free number (30): the guard of the outward action's claim that the
    # database refuses after a stop, a work function (service_key_allowlist.WORK_FUNCTIONS): the service role only
    Part('20261127120100_work_action_claim_v2_function_guards.sql', '20261127120000', number=30,
         sources=('20261127120000_work_action_claim_v2.sql',), private=True, prefix='kalmex_',
         title='The guard of the claim of an outward action that the database refuses after a stop and with a lease '
               'whose time ran out (the service role only).'),
    # the forget (merged after them): the next free number is 31; its file keeps the part number it was written with
    Part('20261125160100_forget_f1_function_guards.sql', '20261125160000', number=31, shown=29,
         sources=('20261125160000_forget_f1.sql',), private=True, prefix='kalmex_',
         # the source adds a two-argument card beside the untouched four-argument one, whose part 15 guard stays
         keep=frozenset({('kalmex_fact_forget_card', 4)}),
         title='Guarded forget begin, finish, approved card and explicit fact trail.'),
    Part('20261127140300_work_settled_control_function_guards.sql', '20261127140200', number=34,
         sources=('20261127140000_work_settled_answers.sql', '20261127140200_work_settled_controls.sql'),
         private=True, prefix='kalmex_', title='Guarded settled work answers, controls and reads.'),
    Part('20261127150100_system_check_worker_guard.sql', '20261127150000', number=32,
         sources=('20261127150000_system_check_worker.sql',), private=True,
         title='Business guard for the worker liveness boolean.'),
    # the business pause takes the next free number (36): the guards of the hold of a work item for the business's
    # pause (under the item's lease, called with the person's token in a request like the leased note writer, never
    # through the service key's lists) and of Pause all / Resume all (an owner or admin, the person's own token)
    Part('20261127160100_settings_live_readers_function_guards.sql', '20261127160000', number=36,
         sources=('20261127160000_settings_live_readers.sql',), private=True, prefix='kalmex_',
         title="The guards of the hold of work for the business's pause (under its lease) and of Pause all and "
               'Resume all (an owner or admin).'),
    # the author's resume takes the next free number (37): the guard of the author's resume that clears the
    # business's pause reason too (the person's own token, as the resume it replaces)
    Part('20261128120100_work_resume_v2_function_guards.sql', '20261128120000', number=37,
         sources=('20261128120000_work_resume_v2.sql',), private=True, prefix='kalmex_',
         title="The guard of the author's resume of paused work that clears its pause reason (month budget or Pause "
               'all).'),
    # the model setting read takes the next free number (38): the guard of the resolver's one read of the model setting
    # (the person's own token, every member of the business)
    Part('20261128140100_model_settings_function_guards.sql', '20261128140000', number=38,
         sources=('20261128140000_model_settings.sql',), private=True, prefix='kalmex_',
         title="The guard of the resolver's one read of the model setting."),
    # the work hand-off takes the next free number (39) after the merges with the main branch; `shown` keeps the number
    # its file was written with (32), so the file stays byte-identical
    Part('20261127180100_work_checkpoint_save_function_guards.sql', '20261127180000', number=39, shown=32,
         sources=('20261127180000_work_checkpoint_save.sql',), private=True, prefix='kalmex_',
         title='The guard of the leased checkpoint writer.'),
    # the work models outcome takes the next free number (40): the guard of the leased outcome that stamps a work's
    # models
    Part('20261128170100_work_models_by_the_database_function_guards.sql', '20261128170000', number=40,
         sources=('20261128170000_work_models_by_the_database.sql',), private=True, prefix='kalmex_',
         title='The guard of the leased outcome that stamps the models of a work.'),
    # the step reads take the next free number (41): the guard of the leased writer of a step's reads
    Part('20261128180100_work_step_reads_function_guards.sql', '20261128180000', number=41,
         sources=('20261128180000_work_step_reads.sql',), private=True, prefix='kalmex_',
         title='The guard of the leased writer of the reads of a step of work.'),
    # the model mover takes the next free number (42, after the step reads took 41): the guard of the
    # mover off retired models (the person's own token in the request that stores the provider lists, or the daily
    # job's; it moves only what the database itself lists as retired)
    Part('20261128190100_model_retired_move_function_guards.sql', '20261128190000', number=42,
         sources=('20261128190000_model_retired_move.sql',), private=True, prefix='kalmex_',
         title='The guard of the mover that moves every level of the model setting off a retired model.'),
    # the mover guard takes the next free number (43): the guard of the mover with the reach of its
    # caller (the server every level, an owner or admin the business default, nobody else)
    Part('20261128200100_model_retired_move_v2_function_guards.sql', '20261128200000', number=43,
         sources=('20261128200000_model_retired_move_v2.sql',), private=True, prefix='kalmex_',
         title='The guard of the mover off retired models with the reach of its caller.'),
    # the chat trash line (rename, trash, outbox fence, final erase) numbered its parts 24 to 27 before it met the other
    # branches, then 28 to 31; its files were never merged or deployed, and the
    # registry notes took 28, so at the landing they take the next free numbers (29 to 32) and
    # are generated again with those numbers; work hand-off then took 29 and 30 and forget 31, and system check took
    # 32, so they took 33 to 36; the main branch then took 33 to 42 (model selector, work hand-off,
    # long-work step reads), so at the join with the main branch they take 43 to 46 and their migrations move after
    # the main branch's newest version (20261128210000 on), generated again with those numbers and names; the mover
    # guard then took 43, so at the next join
    #  they take 44 to 47, generated again with those numbers (their migrations already
    # sort after the mover's 20261128200100)
    Part('20261128210100_chat_rename_function_guards.sql', '20261128210000', number=44,
         sources=('20261128210000_chat_rename.sql',), private=True, prefix='kalmex_',
         title='The workspace guard for renaming a chat.'),
    Part('20261128210300_chat_trash_function_guards.sql', '20261128210200', number=45,
         sources=('20261128210200_chat_trash_expand.sql',), private=True, prefix='kalmex_',
         title='Workspace guards for chat trash and restore.'),
    Part('20261128210500_chat_outbox_send_fence_guards.sql', '20261128210400', number=46,
         sources=('20261128210400_chat_outbox_send_fence.sql',), private=True, prefix='kalmex_',
         title='Service-only outbox send fences.'),
    Part('20261128210700_chat_final_erase_guards.sql', '20261128210600', number=47,
         sources=('20261128210600_chat_final_erase.sql',), private=True, prefix='kalmex_',
         title='Workspace guards for chat listing and final erase.'),
    Part('20261201141100_work_default_unavailable_function_guards.sql', '20261201141000', number=48,
         sources=('20261201141000_work_default_unavailable.sql',), private=True, prefix='kalmex_',
         title='The guard of the leased outcome with fallback evidence.'),
    Part('20261207120100_connection_scope_lost_function_guards.sql', '20261207120000', number=49,
         sources=('20261207120000_connection_scope_lost.sql',), private=True, prefix='kalmex_',
         title='The guard of the server-only record of a permission one service lost.'),
    Part('20261207120300_model_fallback_allowance_function_guards.sql', '20261207120200', number=50,
         sources=('20261207120200_model_fallback_allowance.sql',), private=True, prefix='kalmex_',
         title='The guard of the leased outcome with the fallback allowance.'),
    Part('20261211090100_work_info_answer_v2_function_guards.sql', '20261211090000', number=51,
         sources=('20261211090000_work_info_answer_v2.sql',), private=True, prefix='kalmex_',
         title='The guard of the answer to a plan that names its plan version.'),
    Part('20261212100100_forget_f2_function_guards.sql', '20261212100000', number=52,
         sources=('20261212100000_forget_f2.sql',), private=True, prefix='kalmex_',
         title="The guards of the forgetter's fact list and of the scan (server only)."),
    Part('20261212120100_chat_page_reads_function_guards.sql', '20261212120000', number=53,
         sources=('20261212120000_chat_page_reads.sql',), private=True, prefix='kalmex_',
         title='The guards of one page of the chat list and of one chat by its id.'),
    Part('20261213020100_connections_owner_look_function_guards.sql', '20261213020000', number=54,
         sources=('20261213020000_connections_owner_look.sql',), private=True, prefix='kalmex_',
         title='The guard of the one yes or no the system check reads (server only).'),
    Part('20261213060100_slow_database_ids_function_guards.sql', '20261213060000', number=55,
         sources=('20261213060000_slow_database_ids.sql',), private=True, prefix='kalmex_',
         title='The guards of the event, the note and the checkpoint save that name their own id or number.'),
    Part('20261213080200_actions_registry_function_guards.sql', '20261213080100', number=56,
         sources=('20261213080100_actions_registry.sql',), private=True, prefix='kalmex_actions_registry',
         title='The workspace guard for the read of what Kalmex did (actions.done).'),
    Part('20261213170100_action_visits_function_guards.sql', '20261213170000', number=57,
         sources=('20261213170000_action_visits.sql',), private=True, prefix='kalmex_',
         title='Record a personal Action log visit and read the current pause name.'),
    Part('20261215200100_request_actions_function_guards.sql', '20261215200000', number=58,
         sources=('20261215200000_request_actions.sql',), private=True, prefix='kalmex_actions_registry_v2',
         title='Read action outcomes by request.'),
    Part('20261216130100_worker_settings_guard.sql', '20261216130000', number=59,
         sources=('20261216130000_worker_settings.sql',), private=True, prefix='kalmex_worker_settings',
         title='Setting names present on all active workers.'),
    Part('20261217120200_model_measurements_guard.sql', '20261217120100', number=60,
         sources=('20261217120100_model_measurements.sql',), private=True, prefix='kalmex_model_measurements',
         title='Per-model measured time and cost.'),
    Part('20261218110100_result_visit_guard.sql', '20261218110000', number=61,
         sources=('20261218110000_result_visit.sql',), private=True, prefix='kalmex_result_visit',
         title='Remember an individual finished result for its reader.'),
    Part('20261231130100_pick_model_guard.sql', '20261231130000', number=62,
         sources=('20261231130000_pick_model.sql',), private=True, prefix='kalmex_pick_model',
         title='Save a chat pick and the personal default together.'),
    Part('20270102110200_action_registry_guard.sql', '20270102110100', number=63,
         sources=('20270102110100_action_registry.sql',), private=True, prefix='kalmex_actions_registry_v3',
         title='Read action records with personal scope.'),
    Part('20270103140100_action_log_doors_guard.sql', '20270103140000', number=64,
         sources=('20270103140000_action_log_doors.sql',), private=True, prefix='kalmex_action',
         title='The Action log leads to the thing: its read and the state of its facts.'),
]
assert all(p.number for p in PARTS), 'every function-guard part names its number'
assert len({p.number for p in PARTS}) == len(PARTS), 'two function-guard parts share a number'


def part_numbered(number: int) -> 'Part':
    return next(p for p in PARTS if p.number == number)


JOBS_PART = next(p for p in PARTS if p.out.name.startswith('20261026000900'))
OUT = PARTS[0].out
LATER_FUNCTIONS = frozenset().union(*(p.functions() for p in PARTS[1:]))
# the functions of parts that wait for the owner's review in supabase/review/: a database has them only when those
# files are applied (KALMEX_APPLY_REVIEW=1, db/migrate.py)
REVIEW_FUNCTIONS = frozenset().union(*(p.functions() for p in PARTS if p.review))


def retired_functions() -> frozenset:
    """The public functions a contract migration dropped and no later migration created again. A part's database
    still has them, so their entries stay in names_that_left.json (the part's guards are built from them); a database built from every
    migration does not, so the checks against the whole database leave them out and check that they are gone."""
    state = {}
    for path in old_steps.every_change():
        found = old_steps.functions(path)
        # a file that drops one signature of a function and creates another keeps the function
        state.update({**dict.fromkeys(found['dropped'], True), **dict.fromkeys(found['made'], False)})
    return frozenset(name for name, dropped in state.items() if dropped)


RETIRED_FUNCTIONS = retired_functions()


def without_retired(text: str) -> str:
    """A committed part's text as a database built from every migration would generate it: the guard of each function a
    later contract migration dropped (RETIRED_FUNCTIONS) is left out. A migration is add-only, so the part's file keeps
    those guards for the databases that ran it before the drop; the database does not have the functions any more. The
    comparison of a part's file with what the generator builds from the live database uses this text; a function that
    is missing from the database and was never dropped by a migration still differs."""
    import re
    for name in sorted(RETIRED_FUNCTIONS):
        # one generated block with the blank line before it: "create function public.NAME(" up to the grant line of
        # the same function
        text = re.sub(r'\n?(?:-- server only:[^\n]*\n)?create function public\.' + name + r'\(.*?\ngrant execute on function public\.' + name
                      + r'\(.*?;\n', '', text, flags=re.S)
        text = re.sub(r'^revoke all on function public\.' + name + r'\(.*?\n', '', text, flags=re.M)
    return text


def part2_sql(part: 'Part', guarded: list, service_only: list, rows: list) -> str:
    number = part.shown
    mark = f'-- kalmex:contract {part.contract}\n' if part.contract else ''
    where = ('the source migration created each body in kalmex_private (never callable with a person\'s token);\n'
             '-- a NEW public guard of the same name and' if part.private else
             'the original moves to kalmex_private, a guard of the same name and')
    out = [f"""-- {part.title}
{mark}-- GENERATED by db/tools/function_guards.py (part {number}); do not edit by hand, change the generator
-- and rerun it:  python -m db.tools.function_guards --part {number} --dsn <a database built up to {part.until}>
--
-- The same guard as part 1 for every function its source migrations create
-- ({', '.join(part.sources)}): {where}
-- signature checks the workspace (kalmex_private.require_workspace_access) and every row id argument,
-- then runs it. Server-only functions are granted to the service role only.
"""]
    out.append('-- ---------------------------------------------------------------- guarded functions\n')
    for name, inputs, args_full, args_ident, result, retset, volatility, a, checks, server_only in guarded:
        out.append(_guard_sql(name, inputs, args_full, args_ident, result, retset, volatility, a, checks, server_only,
                              move=not part.private))
    if service_only and part.private:
        raise SystemExit(f'a private part needs a workspace argument on every function: {service_only}')
    if service_only:
        out.append('-- ---------------------------------------------------------------- service role only\n')
        for name, args_ident in service_only:
            out.append(f'revoke all on function public.{name}({args_ident}) from public, anon, authenticated;\n'
                       f'grant execute on function public.{name}({args_ident}) to service_role;\n')
    if part.role_gated:
        out.append('-- ---------------------------------------------------------------- guards that now need a role\n')
        out.append('-- Earlier guards rewritten with a role check: the caller must also hold this role in the\n'
                   '-- workspace (kalmex_private.require_admin; trusted callers bound to their request pass).\n')
        by_name = {r[1]: r for r in rows}
        for name, role in sorted(part.role_gated.items()):
            if role != 'admin':
                raise SystemExit(f'{name}: only the admin role is supported, not {role}')
            r = by_name.get(name)
            if r is None:
                raise SystemExit(f'ROLE_GATED names {name}, which is not a public function')
            _, _, argnames, nargs, args_full, args_ident, result, retset, volatility, _, argtypes = r
            inputs = list(argnames[:nargs])
            a = anchor(inputs)
            checks = ['perform kalmex_private.require_admin(v_workspace);']
            for arg, typ in zip(inputs, argtypes):
                if (name, arg) in ID_ARGS:
                    value = f'{arg}::text[]' if typ.endswith('[]') else f'array[{arg}::text]'
                    for table, column in [ID_ARGS[(name, arg)]] + ([ID_ARGS_ALSO[(name, arg)]] if (name, arg) in ID_ARGS_ALSO else []):
                        checks.append(f"perform kalmex_private.require_ids_in_workspace(v_workspace, '{table}', '{column}', {value});")
            out.append(_guard_sql(name, inputs, args_full, args_ident, result, retset, volatility, a, checks,
                                  False, replace=True))
    return '\n'.join(out)


def _functions(dsn: str) -> list:
    import psycopg
    with psycopg.connect(dsn) as c:
        return c.execute("""
            select p.oid, p.proname, coalesce(p.proargnames, '{}'), p.pronargs,
                   pg_get_function_arguments(p.oid), pg_get_function_identity_arguments(p.oid),
                   pg_get_function_result(p.oid), p.proretset, p.provolatile, p.prorettype = 'trigger'::regtype,
                   array(select format_type(t, null) from unnest(p.proargtypes) t), p.prosrc,
                   has_function_privilege('authenticated', p.oid, 'execute')
            from pg_proc p join pg_namespace n on n.oid = p.pronamespace
            where n.nspname = 'public' and p.prokind = 'f'
              and not exists (select 1 from pg_depend d where d.objid = p.oid and d.deptype = 'e')
            order by p.proname, p.oid""").fetchall()


def _checks(name, inputs, argtypes, a, unclassified, chat: bool) -> list[str]:
    """The checks of one guard, after the membership check: every row id belongs to the workspace, an
    id that must name an existing row names one there, and (the chat part) the person's access to a chat."""
    checks = []
    for arg, typ in zip(inputs, argtypes):
        if arg in DIRECT or (arg == 'p_session' and a == SESSION_ANCHOR):
            continue          # the workspace anchor itself
        looks_like_id = typ in ('uuid', 'uuid[]') or (
            typ == 'text' and (arg.endswith(('_id', '_key', '_operation', '_claim', '_token')) or arg in ('p_key', 'p_id')))
        if not looks_like_id:
            continue
        if (name, arg) in NOT_ROW_IDS:
            continue
        if (name, arg) not in ID_ARGS:
            unclassified.append(f'{name}.{arg} ({typ})')
            continue
        value = f'{arg}::text[]' if typ.endswith('[]') else f'array[{arg}::text]'
        for table, column in [ID_ARGS[(name, arg)]] + ([ID_ARGS_ALSO[(name, arg)]] if (name, arg) in ID_ARGS_ALSO else []):
            checks.append(f"perform kalmex_private.require_ids_in_workspace(v_workspace, '{table}', '{column}', {value});")
        if (name, arg) in EXISTING:
            homes = EXISTING_IN.get((name, arg), [ID_ARGS[(name, arg)]])
            tables = ', '.join(f"'{t}'" for t, _ in homes)
            columns = ', '.join(f"'{c}'" for _, c in homes)
            checks.append(f"perform kalmex_private.require_ids_present(v_workspace, array[{tables}], array[{columns}], {value});")
    if chat:
        for arg in inputs:
            kind = CHAT_ACCESS.get((name, arg))
            if kind:
                checks.append(f"perform kalmex_private.require_chat_access(v_workspace, '{kind}', {arg});")
    return checks


def handled_by_earlier_parts(part: 'Part') -> set[str]:
    """The public functions the generated files of the earlier parts guard or lock down."""
    import re
    names: set[str] = set()
    for earlier in PARTS[:PARTS.index(part)]:
        names |= set(re.findall(r'function public\.(\w+)\(', earlier.out.read_text(encoding='utf-8')))
    return names


def build_chat(dsn: str, part: 'Part') -> str:
    """The chat part: every function added since the earlier parts gets the guard of part 1 with
    the per-person check, and the guards of earlier functions that take a chat, a review or a saved
    result are re-created with it (their bodies in kalmex_private stay as they are)."""
    rows = _functions(dsn)
    ledger = server_only_when_written()
    earlier = handled_by_earlier_parts(part)
    guarded, regarded, service_only, unclassified = [], [], [], []
    present_args = set()
    for oid, name, argnames, nargs, args_full, args_ident, result, retset, volatility, trigger, argtypes, src, member in rows:
        if trigger or name in PURE or name in WORKSPACE_API:
            continue
        inputs = list(argnames[:nargs])
        present_args.update((name, arg) for arg in inputs)
        a = anchor(inputs)
        chat_args = any((name, arg) in CHAT_ACCESS for arg in inputs)
        if name not in earlier and not chat_args and (
                'kalmex_private.require_workspace_access' in (src or '') or not member):
            # written after part 1 with its own guard, or locked to the service role by its own migration
            # (for example kalmex_lead_group_keys, the call functions of 20261023000800)
            continue
        if name in earlier:
            # an earlier part's guard; re-created here only to add the per-person chat checks
            if a is not None and chat_args:
                checks = _checks(name, inputs, argtypes, a, unclassified, chat=True)
                regarded.append((name, inputs, args_full, args_ident, result, retset, volatility, a, checks, name in ledger))
            continue
        if a is None:
            service_only.append((name, args_ident))
            continue
        checks = _checks(name, inputs, argtypes, a, unclassified, chat=True)
        guarded.append((name, inputs, args_full, args_ident, result, retset, volatility, a, checks, name in ledger))
    if unclassified:
        raise SystemExit('unclassified id arguments (add them to ID_ARGS or NOT_ROW_IDS): ' + ', '.join(unclassified))
    stale = sorted(f'{f}.{arg}' for f, arg in CHAT_ACCESS if (f, arg) not in present_args)
    if stale:
        raise SystemExit(f'CHAT_ACCESS names arguments that do not exist: {stale}')
    number = part.shown
    mark = f'-- kalmex:contract {part.contract}\n' if part.contract else ''
    out = [f"""-- {part.title}
{mark}-- GENERATED by db/tools/function_guards.py (part {number}) from the functions of the earlier migrations; do
-- not edit by hand, change the generator and rerun it:
--     python -m db.tools.function_guards --part {number} --dsn <a database built up to {part.until}>
--
-- 1. Every function added since the earlier parts gets the same guard as there: its original moves to
--    kalmex_private, and a guard of the same name and signature checks workspace membership and every
--    row id argument before running it.
-- 2. Every function that takes a chat, a review of chats or a saved result (CHAT_ACCESS in the
--    generator) also checks the person: kalmex_private.require_chat_access lets a person read only
--    their own chats and the ones shared with the business, and write only in their own. The guards
--    of the existing chat functions are re-created here with that check added (and every earlier check
--    kept); their bodies in kalmex_private stay as they are. Owners and admins get no extra access.
--    The job worker (service role) passes, as it does the membership check.
"""]
    out.append('-- ---------------------------------------------------------------- guarded functions\n')
    for g in guarded:
        out.append(_guard_sql(*g))
    out.append('-- ---------------------------------------------------------------- earlier guards, with the person check\n')
    for g in regarded:
        out.append(_guard_sql(*g, replace=True))
    out.append('-- ---------------------------------------------------------------- service role only\n')
    out.append('-- Job worker and maintenance functions (no workspace argument, or a worker lease): never callable\n'
               "-- with a person's token.\n")
    for name, args_ident in service_only:
        out.append(f'revoke all on function public.{name}({args_ident}) from public, anon, authenticated;\n'
                   f'grant execute on function public.{name}({args_ident}) to service_role;\n')
    return '\n'.join(out)


def _guard_sql(name, inputs, args_full, args_ident, result, retset, volatility, a, checks, server_only, replace=False,
               move=True):
    vol = {'i': 'stable', 's': 'stable', 'v': 'volatile'}[volatility]
    call = f'kalmex_private.{name}({", ".join(inputs)})'
    if retset:
        body = f'return query select * from {call};'
    elif result == 'void':
        body = f'perform {call};'
    else:
        body = f'return {call};'
    id_lines = ''.join(f'\n  {c}' for c in checks)
    callers = 'service_role' if server_only else 'authenticated, service_role'
    note = ('-- server only: the service role only (a job, a verified callback, or the backend for the '
            "request's own workspace)\n") if server_only else ''
    move = '' if replace or not move else (
        f'alter function public.{name}({args_ident}) set schema kalmex_private;\n'
        f'revoke all on function kalmex_private.{name}({args_ident}) from public, anon, authenticated;\n')
    create = 'create or replace function' if replace else 'create function'
    return f"""{note}{move}{create} public.{name}({args_full})
returns {result}
language plpgsql {vol} security definer set search_path = public, extensions, pg_temp as $guard$
declare
  v_workspace uuid := {a};
begin
  perform kalmex_private.require_workspace_access(v_workspace);{id_lines}
  {body}
end $guard$;
revoke all on function public.{name}({args_ident}) from public, anon, authenticated;
grant execute on function public.{name}({args_ident}) to {callers};
"""


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--dsn', required=True, help='a database with every migration before the part applied')
    ap.add_argument('--part', type=int, default=1, help=f'which generated part (1 to {len(PARTS)})')
    ap.add_argument('--check', action='store_true', help='exit 1 if the migration file is not up to date')
    a = ap.parse_args(argv)
    part = part_numbered(a.part)
    sql = build(a.dsn, part)
    if a.check:
        same = part.out.exists() and part.out.read_text(encoding='utf-8') == sql
        print(f'function guards migration part {a.part} is ' + ('up to date' if same else 'OUT OF DATE'))
        return 0 if same else 1
    part.out.write_text(sql, encoding='utf-8', newline='\n')
    print(f'wrote {part.out.relative_to(ROOT)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
