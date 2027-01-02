"""What the arguments of each public database function are: which name a row, which name a chat or an account, which JSON
arguments carry ids, and which functions check their caller themselves or are the server's only.

A person's own token calls these functions, so each must check that the caller belongs to the business the call names
(kalmex_private.require_workspace_access) and that every row it names belongs to that business too
(kalmex_private.require_ids_in_workspace). The migrations carry those checks. The isolation tests read these lists to try
every function and every id argument with another business's rows, and refuse a function whose uuid or JSON argument
stands in none of them (db/tests/test_function_row_ids.py, test_isolation_negative_suite.py): a new function is entered
here with its migration.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

DIRECT = ('p_user', 'p_user_id', 'uid', 'p_workspace')
# pure helpers without table access that any role may keep calling
PURE: set[str] = set()


SERVER_LISTS = ('LEDGER_FUNCTIONS', 'SERVER_ONLY_FUNCTIONS', 'VAULT_FUNCTIONS', 'WORKER_FUNCTIONS', 'CONNECTION_FUNCTIONS',
                'APPROVAL_FUNCTIONS', 'FORGET_FUNCTIONS', 'WORK_FUNCTIONS', 'LOGIN_FUNCTIONS')


def server_only_functions() -> frozenset:
    """Every function only the service role may call: the ledger and SERVER_ONLY_FUNCTIONS (a function
    only a verified callback or a job calls), from the backend's reviewed list (one source for both)."""
    path = ROOT / 'backend' / 'services' / 'service_key_allowlist.py'
    spec = importlib.util.spec_from_file_location('kalmex_service_key_allowlist', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return frozenset().union(*(getattr(module, name) for name in SERVER_LISTS)) | {
        'kalmex_security_rate_hit', 'kalmex_operator_audit'}


# (function, argument) -> the table and column whose rows that id names. The guard refuses the call
# when a row with that id exists in another workspace (a new id, not stored yet, passes).
ID_ARGS: dict[tuple[str, str], tuple[str, str]] = {
    ('kalmex_chat_rename', 'p_chat'): ('kalmex_chat_directory', 'id'),
    ('kalmex_model_visible_ids', 'p_ids'): ('kalmex_requests', 'id'),
    ('kalmex_chat_rows_for_model', 'p_chat'): ('kalmex_chat_sessions', 'id'),
    ('kalmex_chat_context', 'p_chat'): ('kalmex_chat_sessions', 'id'),
    ('kalmex_chat_trash', 'p_chat'): ('kalmex_chat_directory', 'id'),
    ('kalmex_chat_restore', 'p_chat'): ('kalmex_chat_directory', 'id'),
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
# the connection framework: the connection and the sign-in
# attempt a call names. kalmex_connection_complete may name a NEW connection id (a first connect), so it
# is not in EXISTING; every other one must name a connection of the caller's business.
CONNECTION_FNS = ('kalmex_connection_begin', 'kalmex_connection_complete', 'kalmex_connection_remove',
                  'kalmex_connection_rename', 'kalmex_connection_lease', 'kalmex_connection_store_access',
                  'kalmex_connection_set_status', 'kalmex_connection_shared',
                  #: may this person change it, asked before a revoke
                  'kalmex_connection_may_change',
                  # a permission the provider refused for one
                  # service leaves the connection's granted scopes (server only)
                  'kalmex_connection_scope_lost')
for _fn in CONNECTION_FNS:
    ID_ARGS[(_fn, 'p_connection')] = ('kalmex_connections', 'id')
ID_ARGS[('kalmex_connection_complete', 'p_attempt')] = ('kalmex_connection_attempts', 'id')
ID_ARGS[('kalmex_recover_document', 'p_document')] = ('kalmex_conversation_sources', 'id')
ID_ARGS[('kalmex_picture_transcription_put', 'p_attachment')] = ('kalmex_conversation_sources', 'id')
# inline approvals in the chat: the thread and the message an
# action is proposed in, and the approval a decision or a result names
ID_ARGS[('kalmex_chat_approval_propose_v2', 'p_conversation')] = ('kalmex_chat_sessions', 'id')
ID_ARGS[('kalmex_chat_approval_propose_v2', 'p_turn')] = ('kalmex_chat_turns', 'id')
ID_ARGS[('kalmex_chat_approval_decide', 'p_approval')] = ('kalmex_chat_approvals', 'id')
ID_ARGS[('kalmex_chat_approval_decide', 'p_conversation')] = ('kalmex_chat_sessions', 'id')
ID_ARGS[('kalmex_chat_approval_finish', 'p_approval')] = ('kalmex_chat_approvals', 'id')
# the agent runtime: a receipt names its thread and, when it has
# them, the message, the background job and the approval of its outcome
ID_ARGS[('kalmex_agent_receipt_record', 'p_conversation')] = ('kalmex_chat_sessions', 'id')
ID_ARGS[('kalmex_agent_receipt_record', 'p_turn')] = ('kalmex_chat_turns', 'id')
ID_ARGS[('kalmex_agent_receipt_record', 'p_job')] = ('kalmex_jobs', 'id')
ID_ARGS[('kalmex_agent_receipt_record', 'p_approval')] = ('kalmex_chat_approvals', 'id')
# facts, corrections and forgetting: the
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
# the request record: a request names its chat; a new request's
# id is also its turn's id (a new id: in use in another business is refused); everything else names a request, a
# work item, a step, a job, a card or a plan version that must exist in the caller's business
ID_ARGS[('kalmex_request_begin', 'p_conversation')] = ('kalmex_chat_sessions', 'id')
ID_ARGS[('kalmex_request_begin', 'p_request')] = ('kalmex_requests', 'id')
ID_ARGS_ALSO[('kalmex_request_begin', 'p_request')] = ('kalmex_chat_turns', 'id')
ID_ARGS[('kalmex_request_begin', 'p_origin_ref')] = ('kalmex_requests', 'id')
for _fn in ('kalmex_request_answer', 'kalmex_request_fail', 'kalmex_request_live',
            'kalmex_request_receipt_record', 'kalmex_request_outcome_v4', 'kalmex_request_note_v2'):
    ID_ARGS[(_fn, 'p_request')] = ('kalmex_requests', 'id')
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
ID_ARGS[('kalmex_request_receipt_record', 'p_job')] = ('kalmex_jobs', 'id')
ID_ARGS[('kalmex_request_receipt_record', 'p_approval')] = ('kalmex_chat_approvals', 'id')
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

# Id arguments that name a row which must already exist (not a new id the call creates). For these the
# guard also refuses an id that exists nowhere in the caller's business, with the same answer as an id
# of another business ("not found in this business"), so the answer never tells the two apart. For a
# new id (a turn, an event, a spending operation the call creates) an id in use elsewhere is refused
# too; a fresh one is accepted.
EXISTING: set[tuple[str, str]] = {
    ('kalmex_recover_document', 'p_document'),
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
    ('kalmex_request_answer', 'p_request'), ('kalmex_request_fail', 'p_request'),
    ('kalmex_request_outcome_v4', 'p_request'), ('kalmex_request_live', 'p_request'), ('kalmex_request_note_v2', 'p_request'),
    ('kalmex_request_receipt_record', 'p_conversation'), ('kalmex_request_receipt_record', 'p_request'),
    ('kalmex_request_receipt_record', 'p_job'), ('kalmex_request_receipt_record', 'p_approval'),
    # every work function names an existing work item, request or ledger row
    ('kalmex_request_output_put', 'p_request'),
    ('kalmex_model_choice_inputs', 'p_chat'),
    ('kalmex_pick_model', 'p_chat'),
}
# where an existing row may live, when it can be more than the one table of ID_ARGS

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
    # the request record: an output names a new id, a saved result of the chat and an earlier output it replaces
    ('kalmex_request_output_put', 'p_output'): {'id': ('kalmex_request_outputs', 'id', 'new'),
                                                'result_id': ('kalmex_chat_results', 'id', 'existing'),
                                                'revision_of': ('kalmex_request_outputs', 'id', 'existing')},
    # the one begin trip reserves the first call's ledger row under its new id
    ('kalmex_front_begin', 'p_call'): {'call_id': ('kalmex_usage_ledger', 'id', 'new')},
}
JSON_NO_IDS: dict[tuple[str, str], str] = {
    ('kalmex_request_answer', 'p_answer'): "the answer's own words and fields, stored as its row; no business row is looked up",
    ('kalmex_request_outcome_v4', 'p_outcome'): "the answer's own words and fields, stored as its row; no business row is looked up",
    ('kalmex_request_note_v2', 'p_data'): "the note's own typed fields (a slip record or a price mark), stored as its data; "
                                          'no business row is looked up',
    ('kalmex_profile_save', 'p_patch'): 'Profile values only; no row lookups.',
    ('kalmex_create_workspace_with_settings', 'p_settings'): 'starting settings of the business the call makes '
                                                             '(time zone, currency, language, country); no row ids',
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
    # the live channel's watcher (service role only, no business named; WORKER_FUNCTIONS)
    ('kalmex_live_marks', 'p_keys'): '[business, person] pairs of the live lines of the calling backend process; '
                                     'only kalmex_private.live_marks is read by them (the newest note number), no '
                                     'business row is looked up',
}
JSON_NOT_LOOKED_UP: dict[tuple[str, str], str] = {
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

# arguments that look like ids but name no row of their own (checked by the body against the row the call names)
NOT_ROW_IDS: dict[tuple[str, str], str] = {
}
# both only narrow a read whose rows the access rule already chose: a chat of another business, or one the person may not read, is no row (never an error that says it exists)
for _fn in ('kalmex_fact_restore', 'kalmex_fact_forget_soft'):
    NOT_ROW_IDS[(_fn, 'p_person')] = 'compared with the authenticated person'
NOT_ROW_IDS[('kalmex_chat_page', 'p_person')] = 'a filter on the author of the rows the caller may read'
NOT_ROW_IDS[('kalmex_chat_read', 'p_chat')] = 'a filter on the rows the caller may read: another business\'s chat is no row'
NOT_ROW_IDS[('kalmex_fact_read_v3', 'p_ids')] = 'fact ids filtered by the business named and its row rules in the body; another business id reads nothing'
for _fn in ('reserve_kalmex_usage', 'settle_kalmex_usage'):      # who pays, from the signed-in person or the job
    NOT_ROW_IDS[(_fn, 'p_person')] = 'the acting person, compared in the body with the author of the charge\'s cause, never a row looked up'
NOT_ROW_IDS[('kalmex_fact_forget_finish', 'p_forget')] = 'private forget id checked against workspace and signed-in person'
# the forget's own id is private (kalmex_private.forgets takes no API role) and
# every body checks it against the business; the scan's cursor is the last request id of its previous page, only a
# starting point of a read; the proposed rows are checked one by one by the body against the forget's own facts
for _fn in ('kalmex_fact_forget_facts', 'kalmex_forget_scan_page_v2', 'kalmex_forget_hide', 'kalmex_forget_scan_close',
            'kalmex_forget_abort'):
    NOT_ROW_IDS[(_fn, 'p_forget')] = 'private forget id checked against the business (and, for a person, the forgetter) in the body'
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
NOT_ROW_IDS[('kalmex_picture_transcription_put', 'p_person')] = 'server-named actor checked for membership and authorship'
NOT_ROW_IDS[('kalmex_picture_transcription_put', 'p_key')] = 'image revision identity scoped to the business and actor'
NOT_ROW_IDS[('kalmex_picture_transcription_put', 'p_claim')] = 'lease token compared with the claim of the named revision'
NOT_ROW_IDS[('kalmex_picture_transcription_release', 'p_key')] = 'image revision identity scoped to the business and actor'
NOT_ROW_IDS[('kalmex_picture_transcription_release', 'p_claim')] = 'lease token compared with the claim of the named revision'
NOT_ROW_IDS[('kalmex_agent_receipt_record', 'p_key')] = "the outcome's own key, unique within the business; names no other row"
# the one loop (backend/services/mind): public functions that hold their own checks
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
for _fn in ('kalmex_request_live', 'kalmex_request_fail', 'kalmex_request_outcome_v4'):
    NOT_ROW_IDS[(_fn, 'p_lease')] = "the role's lease token, compared with the request's current front lease"
NOT_ROW_IDS[('kalmex_front_begin', 'p_person')] = ("the person the server role names; compared with the chat's author "
                                                   "and the business's members, never looked up as a row")
NOT_ROW_IDS[('kalmex_front_beat', 'p_lease')] = "the role's lease token, compared with the request's current front lease"
NOT_ROW_IDS[('kalmex_request_note_v2', 'p_lease')] = "the role's lease token, compared with the request's current front lease"
NOT_ROW_IDS[('kalmex_request_note_v2', 'p_event_id')] = ("the caller's own id of this note, kept with the seq it got: asking "
                                                        "again answers that seq; never looked up as a business row")
JSON_NO_IDS[('kalmex_actions_registry_v4', 'p_error_codes')] = ("the backend's table of known approval error words (code to words); "
                                                                 'compared with stored text, no row is looked up')
for _key in ('id', 'request_id'):
    JSON_NOT_LOOKED_UP[('kalmex_actions_registry_v4', _key)] = ("a key of the waiting list the body built itself from this "
                                                               "business's rows, never a value of the caller")
NOT_ROW_IDS[('kalmex_actions_registry_v4', 'p_keys')] = ("only narrows the rows the caller may read anyway: a key of another "
                                                        "business or of a row that is gone matches nothing")
NOT_ROW_IDS[('kalmex_action_facts', 'p_events')] = ("log lines of this business the caller may read, matched with the business "
                                                   "and the reader's rights in one condition: any other id matches nothing")
# the 5-argument public wrapper
# replaces any ledger_id in p_call with its own p_call_id, so the supplied one is never looked up

# the open and the close of a paid call (their own guard section): the call id is made by the
# caller before anything is written (a new id); the function reads it only through its link to the named work item

# These declarations participate in the strict workspace checks. Account totals also accept a
# workspace header, so the suites exercise both the scoped and account-wide calls.
USAGE_PERIOD_WORKSPACE_API = {
    'kalmex_usage_bounds', 'kalmex_usage_open_charges', 'kalmex_usage_business_figures_v2', 'kalmex_usage_figures_v2',
}
WORKSPACE_HEADER_ACCOUNT_API = {'kalmex_usage_account_total'}

WORKSPACE_API = {   # these workspace functions check membership and roles themselves
    'kalmex_whoami', 'kalmex_list_workspaces', 'kalmex_create_workspace', 'kalmex_use_workspace', 'kalmex_rename_workspace',
    'kalmex_create_first_workspace', 'kalmex_create_workspace_with_settings', 'kalmex_delete_workspace', 'kalmex_deleted_workspaces', 'kalmex_restore_workspace',
    'kalmex_workspace_members',
}

# the functions of a person's OWN account. They name no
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
