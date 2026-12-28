"""S18.320: what the work does when its database does not answer. Offline: no database, no model.

  - a work whose database is away stands down with its checkpoint (WorkAway), never writes "failed"
  - one rule asks again, once: paid_call and WorkDb hold no retry of their own beside services/db_retry.py
  - a state refusal after a lost answer is checked by reading
Each test names the plant it must catch.
"""
from __future__ import annotations

from tests.work_items import WORK_MODELS  # noqa: E402,F401



from services import db_retry
from services.brain import paid_call


def test_there_is_one_rule_no_retry_layer_beside_it():
    """Plant: `again` back in paid_call (a second layer under the one rule: asks multiply)."""
    assert not hasattr(paid_call, 'again')
    src = open(paid_call.__file__, encoding='utf-8').read()
    assert 'return fn()' not in src


def test_landed_waits_as_long_as_the_work_waits_for_its_database():
    """Plant: landed's limit below the work's patience: a 2 minute outage ends a paid call as not landed."""
    assert paid_call.LANDED_SECONDS >= db_retry.PATIENCE_SECONDS + db_retry.ASK_SECONDS
    assert db_retry.PATIENCE_SECONDS >= 180


class _Client:
    """The data API client of a test: the contexts the work's call runs in, and a script of what it answers."""

    def __init__(self, script):
        self.script, self.contexts = list(script), []

    def rpc(self, fn, params):
        client = self

        class Q:
            def execute(self_):
                client.contexts.append((db_retry._REPEATABLE.get(), db_retry.kind()))
                step = client.script.pop(0)
                if isinstance(step, Exception):
                    raise step
                return type('R', (), {'data': step})()
        return Q()

    def table(self, name):
        client = self

        class T:
            def select(self_, *a):
                return self_
            eq = select

            def execute(self_):
                client.contexts.append((db_retry._REPEATABLE.get(), db_retry.kind()))
                return type('R', (), {'data': [{'id': 'w', 'state': 'paused'}]})()
        return T()


def _with(monkeypatch, client):
    from services import supabase_client
    monkeypatch.setattr(supabase_client, 'get_supabase', lambda: client)


def test_the_business_context_read_holds_no_retry_of_its_own():
    """The settings read asks the client once; the rule under the client asks again. Plant: a loop in
    business_context.read."""
    import inspect
    from services import business_context
    src = inspect.getsource(business_context.read)
    assert 'for attempt' not in src and 'retry' not in src.lower() and 'sleep' not in src


# ------------------------------------------------------------------ the three planted mistakes nobody caught (check of 18fa16b1)

def test_every_event_and_note_has_a_unique_id_for_retries(monkeypatch):
    from services.brain.record import DbRecord
    seen = []

    class C(_Client):
        def rpc(self, fn, params):
            seen.append((fn, dict(params)))
            return super().rpc(fn, params)
    c = C([{'ok': 1}] * 6)
    rec = DbRecord(c, 'ws', 'chat')
    rec.event('r', 'approval.opened', {})
    rec.event('r', 'approval.opened', {})
    rec.note('r', 'lease', 'request.charged', {})
    asked = [a is not None for a, _ in c.contexts]
    assert asked == [True, True, True]
    names = [fn for fn, _ in seen]
    assert names == ['kalmex_request_event_v2', 'kalmex_request_event_v2', 'kalmex_request_note_v2']
    ids = [p['p_event_id'] for fn, p in seen if fn.endswith('_v2') and 'p_event_id' in p]
    assert len(ids) == 3 and len(set(ids)) == 3, 'one id per message, never the same for two'


def test_an_approved_action_is_never_cut_by_the_end_of_its_request(monkeypatch):
    """The yes is stored before the action runs; a slow database that answers must not end the request between them."""
    import asyncio
    import uuid
    from routers import brain_v2
    from services import chat_approvals, db_retry
    seen = []

    async def decide(*_a, **_k):
        seen.append((await asyncio.to_thread(db_retry.kind), db_retry.remaining()))
        return {'outcome': 'repeat'}

    monkeypatch.setattr(chat_approvals, 'decide', decide)
    monkeypatch.setattr(brain_v2, '_approval_chat', lambda *_a: 'c')
    monkeypatch.setattr(brain_v2, '_require_author', lambda *_a: None)
    monkeypatch.setattr(brain_v2, '_approvals_on', lambda *_a: None)
    monkeypatch.setattr(brain_v2, 'get_supabase', lambda: None)
    with db_retry.caller('request', 0.0):                     # the request's time is already over
        asyncio.run(brain_v2.decide_approval(uuid.uuid4(), brain_v2.Decision(approve=True), user='u'))
    assert seen == [('writer', None)]
