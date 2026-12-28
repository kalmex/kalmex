"""The reviewed uses of the service key.

The service key passes every database row rule, so it is never used while serving a person's API
request (services/supabase_client.py refuses it there). It is used only inside a named trusted
scope, and every scope name starts with one of the categories below. Static and runtime checks:
db/tests/test_service_key_audit.py.

  migrations  the migration runner (db/migrate.py) connects to the database directly; no service key
  job         the background job worker and loops (main.py lifespan, services.kalmex_job_worker):
              no request, works for each workspace in turn inside its own workspace context
  admin       routes behind X-Admin-Token (checked by the auth gate before the route runs)
  callback    external services calling in (webhooks, provider callbacks, public forms): the routes
              listed in CALLBACKS below, each reviewed one by one
  startup     process start-up housekeeping (stale-run reaping, warm-ups) before any request
  vault       the encrypted values of the request's own workspace (VAULT_FUNCTIONS below), which the
              backend decrypts on the server to USE a key. Members and admins never
              read them: the database grants the function to the service role only and binds the
              call to the workspace in the X-Kalmex-Workspace header (services/vault.py, VaultRequest).
              A key never leaves the server; responses show its name, hint and status only.
  lookup      a callback, before it verifies its caller, finds the workspace whose secret or account id
              matches what the caller presents (feature 1.3: each business has its own webhook secrets
              and tokens). It reads only that routing column - the workspace id for a keyed hash of a
              secret (workspace_secrets.lookup_hash) or for an account id (workspace_settings
              .connections), or the workspace of a call row - never business data, and then verifies
              the caller with THAT workspace's secret before anything else.
  connections the server-only functions of the connection framework (CONNECTION_FUNCTIONS below,
              feature 5.1): while any member's work uses a connected account (reads the mailbox, checks
              the calendar), the server takes the refresh lease, stores the refreshed access token and
              records the state the provider answered. Members cannot call them (service role only), so
              nobody forges a token or a state; inside a request the backend reaches them through a
              client that calls only these functions and only for the request's own workspace
              (services/supabase_client.py, ServerFunctionRequest; the database binds the call to the
              workspace in the X-Kalmex-Workspace header).
  approvals   the server-only functions of the inline approvals in the chat (APPROVAL_FUNCTIONS below,
              feature 4.1): the agent proposes a business action in a thread, and the server records the
              result of its one execution. Members cannot call them (service role only), so nobody forges a
              proposal that looks like the agent's or a result of an action that never ran; inside a request
              the backend reaches them through a client that calls only these functions and only for the
              request's own workspace (ServerFunctionRequest). Deciding is the person's own call.
  ledger      the server-only ledger functions (LEDGER_FUNCTIONS below: spending, receipts, guide
              history, mission progress, cost recovery). Members cannot call them at all (the
              database grants them to the service role only), so nobody can forge spending, receipts
              or guide history. Inside a person's request the backend reaches them through a client
              that can call these functions and nothing else, only for the request's own workspace
              (services/supabase_client.py, LedgerRequest; the database binds the call to the
              workspace in the X-Kalmex-Workspace header).

Callbacks, the decision (orchestrator, 22 Oct 2026, recorded by build session S06)
------------------------------------------------------------------------------------
An external caller has no person's token, so a callback cannot run under the row rules the way a
person's request does. Until the durable inbox of session S11 (callbacks only store a verified
message; a job then processes it), the callbacks may use the service key as their own reviewed
category, on two conditions, both checked for every callback below:

  1. it verifies its caller (a signature or a shared secret) before it reads or writes any data, and
     fails closed when the secret is not configured;
  2. it writes only into the workspace the verified caller belongs to: since feature 1.3 every
     business has its own webhook secrets, tokens and accounts, so the route first finds the ONE
     workspace whose stored secret (a keyed hash in its vault), account id, call row or recipient
     address matches what the caller presents (scope `lookup:`, the only use before verification),
     verifies the caller with THAT workspace's secret and then runs in it (`finds_workspace` in
     services/auth.py ROUTE_RULES); or the workspace named by a signed link or a per-lab secret, which
     the route checks and then runs in.

Reasons it is acceptable for now: the callbacks are few (20), each is short and reviewed here; every
one rejects an unverified caller before touching data (tests: db/tests/test_callback_callers.py);
and none can choose its workspace from unverified input. Why not later as well: a bug in any
callback still runs with every row reachable, which the S11 inbox removes.
"""
from __future__ import annotations

CATEGORIES = {
    'job': 'background job worker and loops',
    'admin': 'admin routes behind X-Admin-Token',
    'callback': 'verified external callbacks (CALLBACKS), until the S11 durable inbox',
    'startup': 'process start-up housekeeping',
    'ledger': "server-only ledger functions, for the request's own workspace only",
    'vault': "the encrypted keys of the request's own workspace, decrypted on the server to use them",
    'lookup': 'a callback finding the one workspace it belongs to (a keyed hash or an account id), nothing else',
    'connections': "the connection framework's server functions (refresh lease, refreshed token, state), "
                   "for the request's own workspace only",
    'approvals': "the inline approvals' server functions (an action proposed in a thread, the one execution's "
                 "result), for the request's own workspace only",
    'forget': "the scan of a forget (FORGET-F2): reads the request texts of the request's own business and proposes "
              "which of them state the forgotten fact; the database checks every proposed row again",
}

# The password sign-in count: service role only. The route reaches it only through SignInStateRequest
# (services/supabase_client.py), which sends one account hash and no business, to READ tries left and the countdown;
# the auth service's password hook is the one writer. Counted as 'login:kalmex_password_state'.
# Accepted by the orchestrator (contract 18.29) on the condition that SignInStateRequest is built only in
# services/security_login.py (backend/tests/test_login_lock.py).
LOGIN_FUNCTIONS = frozenset({'kalmex_password_state'})

# The test site's access password count: service role only, reached only through
# GateCountRequest (services/supabase_client.py), built only in services/site_gate.py, which sends one visitor
# address key and no business. Counted as 'gate:kalmex_gate_try'.
GATE_FUNCTIONS = frozenset({'kalmex_gate_try'})

# The ledger functions: callable by the service role only (db/tools/function_guards.py reads this list).
LEDGER_FUNCTIONS = frozenset({
    # spending sessions, reservations, measured cost, releases and allowances
    'open_kalmex_spend_session', 'close_kalmex_spend_session', 'reserve_kalmex_session_spend',
    'reserve_kalmex_scoped_session_spend', 'measure_kalmex_session_spend', 'release_kalmex_stale_reservation',
    'set_kalmex_job_allowance',
    # usage receipts and the expenses settled from them, and their recovery
    'open_kalmex_session_receipts', 'save_kalmex_session_receipt', 'finish_kalmex_session_receipts',
    'read_kalmex_session_receipts', 'record_kalmex_session_expense', 'record_kalmex_work_receipt_expense',
    'kalmex_scoped_session_cost_recovery_page', 'kalmex_scoped_work_cost_recovery_page',
    # guide history and the answers that write it, mission progress with its receipts
    'save_guide_revision', 'save_kalmex_question_answer', 'change_mission_progress',
    # calls inside one business (fix round 4): members read the call rows, the backend writes them for
    # the request's own business, and only it reserves a call or a permission request
    'kalmex_prepare_call', 'kalmex_update_call', 'kalmex_record_call_event', 'kalmex_reserve_call',
    'kalmex_reserve_call_permission',
    # the phones a business notifies: only members still signed in with the registering session
    'kalmex_push_targets',
    # the usage ledger of feature 2.3: every paid call is reserved and settled, for the running business only
    'reserve_kalmex_usage', 'settle_kalmex_usage',
    # the model router: the request log, each provider's model list and the move of a job
    # type off a retired model are written by the server only, so nobody forges which model ran, its cost,
    # a model list or a move notice
    'kalmex_ai_request_record', 'kalmex_ai_models_store', 'kalmex_ai_choice_move',
    # the last bad word of a provider about a business's key (S10.33 E3): written by the server only
    'kalmex_ai_health_set',
})

# The vault: the encrypted values of one workspace, for the server to decrypt (service role only).
VAULT_FUNCTIONS = frozenset({'kalmex_vault_values'})

# The connection framework: what the server learns while using a connected account. Service
# role only; the backend calls them for the request's own workspace (or a job's).
CONNECTION_FUNCTIONS = frozenset({'kalmex_connection_lease', 'kalmex_connection_store_access',
                                  'kalmex_connection_set_status', 'kalmex_connection_shared',
                                  'kalmex_connection_scope_lost',
                                  'kalmex_connections_owner_look',
                                  # the entry of a task in a person's own calendar (services/task_calendar.py): which entry
                                  # it is, what became of it and its line in the Action log are written by the server only,
                                  # so nobody names an entry that Kalmex did not make
                                  'kalmex_task_entry_add', 'kalmex_task_entry_ask', 'kalmex_task_entry_end'})

# Inline approvals in the chat: the agent proposes an action in a thread and the server
# records the one execution's result. Service role only, so nobody forges a proposal that looks like the
# agent's or a result that never ran; the backend calls them for the request's own workspace (or a job's).
# Deciding is the person's own call (kalmex_chat_approval_decide, the thread's author only).
APPROVAL_FUNCTIONS = frozenset({'kalmex_chat_approval_propose', 'kalmex_chat_approval_finish',
                                # FORGET-F1-MERGE (orchestrator under rule 33, owner's standing yes 26 Nov; check
                                # CHECK-FORGET-F1-FIX MERGE YES): the expanded propose; it replaces
                                # kalmex_chat_approval_propose. The old name stays listed until the contract release
                                # drops the function: the generated part 10 guard (frozen) reads this list to stay
                                # server only. No code calls the old name (db/tests/test_forget_one_path.py)
                                'kalmex_chat_approval_propose_v2',
                                # the agent runtime: the receipt of each outcome, the schedule an
                                # approval created (once) and each scheduled run, written by the server only so
                                # nobody forges a receipt, a schedule or a run
                                'kalmex_agent_receipt_record',
                                # the brain redesign: the receipt of the new flow (with its request, work item
                                # and step), written by the server only for the same reason
                                'kalmex_request_receipt_record'})

# The scan of a forget (S15 - FORGET-F2, design checks/design-forget-stop-knowing 3.6 "Copies the forgetter may not
# read"): the server reads the stored texts of the business, which the forgetter may not all open, holds the fact in
# memory only and logs no text, and proposes rows through kalmex_forget_hide, which the database checks again (the
# forget's state, the row's time, who could see the fact, the forgetter's reach). Service role only, so a person's
# token never reads another person's chat text through the scan and never passes rows to hide; inside a person's
# request the backend reaches them through a client that calls only these functions and only for the request's own
# workspace (ServerFunctionRequest, category 'forget'). Scope names: forget:kalmex_forget_scan_page,
# forget:kalmex_forget_hide, forget:kalmex_forget_scan_close (the design calls the scope forget.scan; the category
# prefix of every scope name is a colon).
FORGET_FUNCTIONS = frozenset({'kalmex_forget_scan_page', 'kalmex_forget_scan_page_v2', 'kalmex_forget_hide', 'kalmex_forget_scan_close',
                              'kalmex_forget_abort'})

WORK_FUNCTIONS = frozenset({
    # SOURCE-AMOUNTS (orchestrator under rules 33 and 46, 4 Dec; the card's hand-back names it): the server-only write of
    # checked picture text into the per-person cache, called from an uncached chat read. SQL refuses client writes and RPC.
    'kalmex_picture_transcription_put',
    # the numbers an earlier version kept for its Show button, thrown away when their five minutes are over
    'kalmex_chat_reveal_take',
    # B5 (the conversation role, CONTRACT 18.33 K2, approved by the orchestrator): the one begin trip (the begin, the
    # role's lease and the first call's month reservation), for the signed-in person the route names; the function
    # checks that person is the chat's author and a member, and takes the cap and the model from the server's data
    'kalmex_front_begin',
    # S18.354: the research a work read, kept under its answer. A quick work runs inside the person's request, where the
    # person's token may not write it, so it was kept only for the long works of the worker. The function checks the
    # business, the chat and the request itself.
    'kalmex_research_keep',
})

# The ledger functions that set a spending allowance: the backend calls them only for an owner or
# admin of the request's workspace (feature 1.3, S06 verification item W4).
ALLOWANCE_FUNCTIONS = frozenset({'set_kalmex_job_allowance'})

# Functions only a verified callback or a job calls, never a person's request (also service role only):
# recording a recipient's call permission must come from the phone provider's signed callback.
SERVER_ONLY_FUNCTIONS = frozenset({
    'kalmex_record_call_permission', 'kalmex_recovery_expire',
    'kalmex_outbox_due', 'kalmex_outbox_claim', 'kalmex_outbox_repair', 'kalmex_chat_erase_due', 'kalmex_chat_erase_file_status',
})

# The job worker's own functions: service role only, they take no business and serve the
# worker process itself; each refuses a call that names a business (kalmex_private.refuse_named_workspace),
# and a job's own client never sends them (services/background/job_client.py). S06's negative suite calls
# each one for business B with A's real ids (server_only_functions in db/tools/function_guards.py).
WORKER_FUNCTIONS = frozenset({
    'claim_kalmex_job_fair', 'claim_kalmex_job', 'retry_kalmex_job', 'release_kalmex_job',
    'requeue_stale_kalmex_jobs', 'enqueue_kalmex_scheduled_jobs', 'expire_kalmex_usage', 'prune_kalmex_rate_counts',
    'kalmex_worker_heartbeat', 'kalmex_worker_status', 'record_kalmex_system_usage',
    # S18.345: one call a beat of the job worker's own loop: heartbeat, stale jobs, what is due, the fair claim (each the
    # existing function; it refuses a named business and gives back no settings and no key)
    'kalmex_worker_tick',
    # S18.359: the names (never a value) of the settings this worker holds, beside its heartbeat; refuses a named business
    'kalmex_report_worker_settings',
    # what the worker closes for every business (scope job:chat_upkeep, services/background/chat_upkeep.py); kept out of job clients
    'kalmex_work_sweep_v2', 'kalmex_old_work_end',
    # S123 - LIVE-L1: the housekeeping purge of live notes older than an hour (scope job:housekeeping)
    'kalmex_live_notes_purge',
    # the daily end of old mail and calendar words kept for the Command deck (scope job:housekeeping)
    'kalmex_deck_reads_purge',
    # S123 - LIVE-L2: scope job:live_marks, the live channel's watcher (services/live/watch.py), one task per backend
    # process while it holds live lines: once a second, the newest note number of the (business, person) pairs
    # connected to this process, in one call, with no business named. It calls this function and nothing else; the
    # numbers never leave the process (they only choose which of its own lines to wake, and each woken line reads its
    # own notes with the person's token). The scope opens nothing for any other function or table.
    'kalmex_live_marks',
    # scope job:mind_jobs, the recovery of background jobs (services/mind/jobs.py), one task per backend process: every 30
    # seconds, the jobs whose server stopped with the sealed sign-in of their author, in one call, with no business named.
    # The job itself goes on with that sign-in, checked again, never with the service key.
    'kalmex_mind_jobs_left',
    # scope job:task_entries, the follower of tasks in calendars (services/task_calendar.py), one task per backend process:
    # the entries that do not stand as their task does, as ids, in one call, with no business named. Each is then followed as
    # a job of its own business, as the person whose calendar it is.
    'kalmex_task_entries_due',
})

# route -> how the caller is verified before any data access, and which workspace it writes into (S111: the
# imported product's callbacks went with their routes; none is left)
CALLBACKS: dict[str, dict[str, str]] = {}


class UnreviewedServiceScope(RuntimeError):
    pass


def check_scope(name: str) -> None:
    category = (name or '').split(':', 1)[0]
    if category not in CATEGORIES or ':' not in name:
        raise UnreviewedServiceScope(f'service key scope {name!r} is not on the reviewed allowlist')
    if category == 'ledger' and name.split(':', 1)[1] not in LEDGER_FUNCTIONS:
        raise UnreviewedServiceScope(f'{name!r}: not a ledger function')
    if category == 'vault' and name.split(':', 1)[1] not in VAULT_FUNCTIONS:
        raise UnreviewedServiceScope(f'{name!r}: not a vault function')
    if category == 'connections' and name.split(':', 1)[1] not in CONNECTION_FUNCTIONS:
        raise UnreviewedServiceScope(f'{name!r}: not a connection framework function')
    if category == 'approvals' and name.split(':', 1)[1] not in APPROVAL_FUNCTIONS:
        raise UnreviewedServiceScope(f'{name!r}: not an approval function')
    if category == 'forget' and name.split(':', 1)[1] not in FORGET_FUNCTIONS:
        raise UnreviewedServiceScope(f'{name!r}: not a forget scan function')
    if category in ('admin', 'callback'):
        from services.auth import ROUTE_RULES
        method_path = name.split(':', 1)[1]
        rule = ROUTE_RULES.get(method_path)
        if not rule or rule['kind'] != category:
            raise UnreviewedServiceScope(f'{name!r}: route is not a reviewed {category} route')
        if category == 'callback' and method_path not in CALLBACKS:
            raise UnreviewedServiceScope(f'{name!r}: callback is not reviewed in CALLBACKS')
