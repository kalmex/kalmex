"""Corrections of stored request events.

Request events are written once and never changed (kalmex_request_events_insert_only). An event stored before model
text was sealed may carry a figure the model typed: a work title, a plan's steps. Such an event is corrected by
appending, never by editing: a correction names the event it corrects and carries the released replacement of the
event's whole data (kalmex_request_event_corrections, written only by kalmex_private.request_event_correct).

  apply(events, corrections)     the one reader's rule (record.events_after, both records): an event with a correction
                                 is read with the correction's data; the original stays stored as history, never shown
  replacement(event)             the released replacement of one stored event's data, or None when every text in it
                                 passes the release as stored (the one-time pass,
                                 backend/scripts/correct_historical_figure_text.py)

The rule of this pass is its own (`_given`; S18.316 fix round 1, M4). These texts were stored before anything checked
them, and what their writer had read is not stored with them, so an amount in one of them was given by nobody as far as
the store can tell: it does not pass, whatever it says. A text written today is judged when it is written, with what
its writer read (services/agent/release.py).

A held title becomes the code title "Work item N" (the item's stored number); a held step title "Step N"; a held plan
title "Work plan"; any other held text is left out (the release's own behaviour for a stored field).
"""
from __future__ import annotations

from copy import deepcopy

CORRECTED_TYPES = ('work.created', 'work.planned', 'work.step', 'plan.proposed', 'plan.decided')


def apply(events: list[dict], corrections: dict[int, dict]) -> list[dict]:
    """Every event as the one reader shows it. `corrections`: {event seq: {'type': ..., 'data': ...}} of this chat."""
    if not corrections:
        return events
    out = []
    for event in events:
        fix = corrections.get(int(event['seq']))
        if fix is not None and fix.get('type') == event.get('type'):
            event = {**event, 'data': deepcopy(fix['data'])}
        out.append(event)
    return out


async def _given(text, *, question: str = ''):
    """One old stored text as the release of a stored field gives it; None when that holds it, or when it states an
    amount of money, in digits or in words."""
    from services.agent.release import release_field
    from services.agent import figures
    if figures.amounts(figures.shown_text(str(text or ''))[0])[0]:
        return None
    return await release_field(text, question=question)


async def _title(title, number) -> str:
    from services.brain.words import words
    if not isinstance(title, str) or not title:
        return title
    released = await _given(title)
    if released is not None:
        return str(released)
    return words('work.record.item_title')


async def replacement(event: dict) -> dict | None:
    """The released replacement of a stored event's data, or None when it already passes."""
    from services.brain.plan_text import release_plan, release_step
    kind, data = event.get('type'), event.get('data') or {}
    if kind not in CORRECTED_TYPES:
        return None
    new = deepcopy(data)
    if kind == 'work.created':
        new['title'] = await _title(data.get('title'), data.get('item_number'))
    elif kind == 'work.planned':
        new['steps'] = [_plain(await release_step(step, release=_given)) for step in data.get('steps') or []]
    elif kind == 'work.step' and isinstance(data.get('step'), dict):
        new['step'] = _plain(await release_step(data['step'], release=_given))
    elif kind in ('plan.proposed', 'plan.decided') and isinstance(data.get('plan'), dict):
        new['plan'] = _plain(await release_plan(data['plan'], '', release=_given))
    return None if new == data else new


async def correct(events, write, counts=None, covered: set | None = None):
    """The one-time pass over stored events (the script's, and the tests' on the memory record). `events`: dicts with
    `type`, `data` and `corrected` (it has its correction already); `write(event, data)` writes the correction (None in
    a dry run) and says whether it wrote one. `covered` collects the work items whose title a correction covers."""
    from collections import Counter
    counts = Counter() if counts is None else counts
    covered = set() if covered is None else covered
    for event in events:
        counts['events_read'] += 1
        data = event.get('data') or {}
        item = str(data['work_item_id']) if event.get('type') == 'work.created' and data.get('work_item_id') else None
        if event.get('corrected'):
            counts['already_corrected'] += 1
            covered.update([item] if item else [])
            continue
        new = await replacement(event)
        if new is None:
            counts['clean'] += 1
            continue
        counts['needs_correction'] += 1
        covered.update([item] if item else [])
        if write is not None:
            counts['written' if write(event, new) else 'already_corrected'] += 1
    return counts


def _plain(value):
    """Released text as the plain JSON a correction stores."""
    if isinstance(value, str):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value
