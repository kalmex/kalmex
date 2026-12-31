"""Which work pauses at the spending cap and which never does (a proposal, not yet final).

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


def never_pauses(feature: str) -> bool:
    return str(feature or '') in NEVER_PAUSE
