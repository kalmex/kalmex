"""Which background work Kalmex runs, and which routines of the imported older product are retired.

One list of kept schedules (the built features'), and the job kinds the retired routines create as child
work. Every place that could run or send such work asks here: the dispatcher never queues a retired schedule
and cancels what is left of them, the worker registers and claims only kept kinds and cancels a retired job it
is handed anyway (a job given back at a deploy, requeued or retried after the dispatcher's clean-up), a new
retired child job is never created, and the outbox never releases a message a retired job held.
"""
from __future__ import annotations

# The schedules of built Kalmex features. A later session that builds a feature
# with a schedule adds its key here and its candidates to kalmex_worker_tick.
KEPT_SCHEDULES = frozenset({
    'ai_model_lists',          # 2.2 model router: each provider's model list, moves off retired models
    'connection_health',       # 5.1 connections: every connected account checked
    'outbox_release',          # 1.4 jobs: messages of kept schedules held during quiet hours
    'chat_memory',             # the chat list (S13 chat history): stored files of deleted chats cleaned up
    'recovery_expiry',         # trash: deleted documents and loops expire after 30 days
    'chat_erase',              # the chat list (S14 chat trash): chats erased after the trash retention period
})

# Previous installs can still have these schedule keys on jobs or held messages.
REMOVED_SCHEDULES = frozenset({
    'ai_router_onboarding',
    'flow_scheduler', 'morning_round', 'agent_cycles', 'agent_wakes',
    'task_executor', 'on_this_day', 'daily_story', 'learning_stories',
    'dev_log_sync', 'social_learn', 'autonomous_runner', 'inbox_triage',
    'inbox_maintenance', 'task_reminders', 'social_metrics', 'sentinel',
    'weekly_review', 'gap_sweep', 'expense_import', 'website_email_replies',
    'agent_events', 'completion_delivery', 'agent_schedules',
})

SCHEDULE_PREFIX = 'schedule:'
AGENT_CYCLE_PREFIX = 'agent_cycle:'     # services.agent_core.CYCLE_PREFIX: the agents' daily work cycles

# Child work the retired routines create (no schedule key on these jobs): agents' work cycles, event-triggered
# agent work and its notices, the learning stories' delivery, the sales redraft of the morning release.
RETIRED_CHILD_KINDS = frozenset({'agent_event', 'agent_event_notice', 'learning_event', 'sales_redraft'})

# every state in which a job has not ended
OPEN_STATES = ('waiting', 'working', 'waiting_for_information', 'waiting_for_approval')


def schedule_kept(key: str | None) -> bool:
    return bool(key) and key in KEPT_SCHEDULES


def schedule_retired(key: str | None) -> bool:
    """A schedule of the registry (services/background/schedules.py) that no built feature keeps. A key the
    registry does not know (a test's or a plugin's own schedule) is not a retired routine."""
    if not key or key in KEPT_SCHEDULES:
        return False
    from services.background.schedules import BY_KEY
    return key in REMOVED_SCHEDULES or key in BY_KEY


def kind_retired(kind: str | None) -> bool:
    kind = kind or ''
    if kind.startswith(SCHEDULE_PREFIX):
        return schedule_retired(kind[len(SCHEDULE_PREFIX):])
    return kind in RETIRED_CHILD_KINDS or kind.startswith(AGENT_CYCLE_PREFIX)


def job_retired(job: dict | None) -> bool:
    """A job of a retired routine: a retired schedule's own job, or a child job of one."""
    if not job:
        return False
    if schedule_retired(str(job.get('schedule_key') or '')):
        return True
    return kind_retired(str(job.get('kind') or ''))
