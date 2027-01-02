"""One business context snapshot per step: an approved action runs on a fresh one, the everyday block holds about and the
website and never phone or legal name, and the guard fails a planted second clock reading and a planted second Region read.
No model call, no outside request."""
from __future__ import annotations

import asyncio
import json


from services import business_context
from tests.test_business_read import ISRAEL, WS_IL, Client, context

WEBSITE = 'cohen-builders.example'
ABOUT = 'We build family homes in the north. Licensed contractor since 2004.'
IL_FULL = {**ISRAEL, 'business': {**ISRAEL['business'], 'about': ABOUT, 'website': WEBSITE}}


# ------------------------------------------------------------------ an approved action

def test_an_approved_action_runs_with_a_fresh_snapshot_of_the_business(monkeypatch):
    from services.mind import actions
    read = business_context.read
    asked = []
    monkeypatch.setattr(business_context, 'read', lambda client, ws: asked.append(ws) or read(Client([IL_FULL]), ws))
    ctx = asyncio.run(actions.context_of(object(), WS_IL, 'owner', 'c1', 'q1'))
    assert asked == [WS_IL] and ctx.business.currency == 'ILS'
    assert ctx.timezone == 'Asia/Jerusalem' and ctx.now.utcoffset().total_seconds() == 7200


# ------------------------------------------------------------------ M1 the everyday block

def test_m1_the_everyday_block_holds_about_and_the_website_never_phone_or_legal_name():
    block = context([IL_FULL]).for_block()
    assert block['about'] == ABOUT and block['website'] == WEBSITE
    assert 'phone' not in block and 'legal_name' not in block
    assert '+972' not in json.dumps(block) and 'Cohen Builders Ltd' not in json.dumps(block)


# ------------------------------------------------------------------ G the one-snapshot guard
