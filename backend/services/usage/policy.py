"""Which work pauses at the spending cap and which never does (feature 2.3; a proposal pending the
owner's approval, docs/evidence/s11/OPTIONAL-WORK.md).

The rule: work nobody is waiting for right now is OPTIONAL and pauses when the business reaches its cap
(the job waits as 'paused' with a notice to the owner, and starts again when the cap is raised or the
month turns). Work a person is waiting for, or that finishes something already promised, NEVER pauses:

  - a person's own request (the chat answer, a screen that asked): always never-pause;
  - the background kinds in NEVER_PAUSE below.

A job queued with `essential=True` never pauses either. Everything else in the background is optional.
"""
from __future__ import annotations

NEVER_PAUSE = frozenset({
    'schedule:outbox_release',          # messages already held for the owner
    'schedule:task_reminders',          # reminders the person set
    'schedule:website_email_replies',   # a customer is waiting for the reply already promised
    'schedule:completion_delivery',     # the notice of work already paid for
    'agent_event_notice',               # the notice of a finding already made
})

# Shown on the proposal: the background work that pauses at the cap.
OPTIONAL_EXAMPLES = (
    'saved analysis reports (analysis)', 'agent work cycles', 'the morning round (brief, mission review)',
    'the weekly review (analyst, all-hands)', 'social learning and metrics', 'drafting approved tasks',
    'chat summaries and reviews', 'event-triggered agent work', 'memory search rebuilds', 'research and news',
    'the daily and learning stories', 'flows fired by their schedule',
)


def never_pauses(feature: str) -> bool:
    return str(feature or '') in NEVER_PAUSE
