"""Starting points for tests of work that an earlier version of Kalmex left in the database: Kalmex starts no such work any
more, so its steps are written here as the rows it left.

The database still ends, prices and shows that work. A test that needs running work brings it there with these: an engine
that holds the work, a plan its person approved, a pause, a stop, the work's result and a document it made.
"""
from __future__ import annotations

import json


def hold(c, ws, subject, sid, kind, holder='earlier-engine') -> str:
    """An engine holds this work (or a writer this request) from now on; the token of its lease."""
    with c.transaction():
        token = c.execute(
            'insert into kalmex_private.leases (subject, subject_id, user_id, token, generation, kind, holder, beat_at, until) '
            'values (%s, %s, %s, gen_random_uuid(), 1, %s, %s, clock_timestamp(), clock_timestamp() '
            '+ make_interval(secs => (select lease_seconds from kalmex_private.work_estimate_floor))) '
            'on conflict (subject, subject_id) do update set token = excluded.token, generation = leases.generation + 1, '
            'kind = excluded.kind, holder = excluded.holder, beat_at = excluded.beat_at, until = excluded.until '
            'returning token', (subject, sid, ws, kind, holder)).fetchone()[0]
        if subject == 'work' and kind in ('planner', 'inline', 'worker'):
            c.execute('update public.kalmex_work_items set attempt = attempt + 1 where id = %s', (sid,))
    return str(token)


def approve(c, ws, plan_id):
    """The author's yes to a waiting plan: the version approved at its amount, the work running in the worker."""
    with c.transaction():
        wid, = c.execute(
            "update public.kalmex_work_plans p set state = 'approved', decided_at = now(), decided_by = w.author_id, "
            'approved_usd = p.spent_before_usd + p.cost_high_usd from public.kalmex_work_items w '
            "where p.id = %s and p.user_id = %s and p.state = 'proposed' and w.id = p.work_item_id returning w.id",
            (plan_id, ws)).fetchone()
        c.execute('select kalmex_private.work_start_approved(%s, %s, %s)', (ws, wid, plan_id))
        chat, rid = c.execute('select conversation_id, request_id from public.kalmex_work_items where id = %s', (wid,)).fetchone()
        c.execute("select kalmex_private.request_event_append(%s, %s, %s, 'plan.decided', "
                  "kalmex_private.work_plan_data(%s) || '{\"decision\": \"approve\"}')", (ws, chat, rid, plan_id))
        c.execute("select kalmex_private.request_event_append(%s, %s, %s, 'work.state', "
                  'kalmex_private.work_state_data(%s, null))', (ws, chat, rid, wid))
        c.execute('select kalmex_private.request_follows_work(%s, %s)', (ws, wid))


def ask_pause(c, wid):
    """The author asked for a pause and the engine has not reached its safe point yet."""
    c.execute('update public.kalmex_work_items set pause_requested_at = now(), pause_requested_by = author_id where id = %s',
              (wid,))


def stop(c, ws, wid) -> dict:
    """The work asked to stop, by the function that every stop goes through."""
    with c.transaction():
        return c.execute('select kalmex_private.work_stop_now_v2(%s, %s)', (ws, wid)).fetchone()[0]


def answer(c, ws, wid, kind='result', text='Done.', checked_by=None, **more) -> dict:
    """The work's own answer (a result, a stopped or a failed one), stored as the request's one answer with what it cost."""
    with c.transaction():
        rid, = c.execute('select request_id from public.kalmex_work_items where id = %s', (wid,)).fetchone()
        cost, = c.execute("select kalmex_private.settled_work_charges(%s, %s) -> 'cost_usd'", (ws, rid)).fetchone()
        return c.execute('select kalmex_private.request_answer_core(%s, %s, %s, %s)', (ws, rid, json.dumps(
            {'links': [], 'notes': [], 'option': '', 'cost_usd': cost, **more, 'kind': kind, 'text': text, 'written_by': 'work',
             'work_item_id': str(wid)}), checked_by)).fetchone()[0]


def save_document(c, ws, wid, made) -> dict:
    """A document the work made: the saved result of its chat and the output of its request. `made` names job_id,
    output_id, title and result."""
    with c.transaction():
        c.execute(
            'insert into public.kalmex_jobs (id, user_id, kind, request, context, status, progress, result, questions, '
            'action_receipts, failure_reason, essential, created_at, updated_at, finished_at) '
            "select %s, w.user_id, 'agent_turn_result', %s, %s::jsonb || jsonb_build_object('notify_on_finish', false, "
            "'conversation_id', w.conversation_id, 'author_id', w.author_id, 'turn_id', w.request_id, 'made_in_work', w.id), "
            "'completed', '{}', %s, '[]', '[]', '', false, now(), now(), now() from public.kalmex_work_items w "
            'where w.id = %s and w.user_id = %s',
            (made['job_id'], made['title'], json.dumps(made.get('context') or {}), json.dumps(made['result']), wid, ws))
        result, = c.execute('select id from public.kalmex_chat_results where user_id = %s and job_id = %s',
                            (ws, made['job_id'])).fetchone()
        rid, = c.execute('select request_id from public.kalmex_work_items where id = %s', (wid,)).fetchone()
        return c.execute('select kalmex_private.kalmex_request_output_put(%s, %s, %s)', (ws, rid, json.dumps(
            {'id': made['output_id'], 'kind': 'document', 'title': made['title'], 'result_id': str(result),
             'work_item_id': str(wid)}))).fetchone()[0]
