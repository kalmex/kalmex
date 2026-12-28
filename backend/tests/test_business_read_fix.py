"""S18 - BUSINESS-READ-S1-FIX: one business context snapshot per step, shared by the model block, the calculator, the
tools and the truth check; a resumed step gets a fresh snapshot; every runtime uses the one block builder; the cache
keeps a version a save advances; the everyday block keeps about and the website, never phone or legal name
(`<home>/Kalmex/checks/design-business-read/CHECK-S1.md`, every High and Medium case, red before this fix).

    H1  a work run that crosses midnight: the model request, the tool context and the truth scope hold one day
    H1b the planning call and its tool context hold one clock
    H2  a resumed work item after a Region change: the model gets the new block (the checkpoint's is history only)
    H3  the old model path (an ordinary turn, voice, an old job): no phone or legal name; an unset or failed zone said
    H4  the approved card's tools run with a fresh snapshot of the business, never default UTC and English
    H5  an older Region read that ends after a save never puts the old facts back into the cache
    M1  the everyday block holds a short about and the website
    G   the one-snapshot guard (BR4) fails a planted second clock reading and a planted second Region read
    P   every runtime's model request shows the same block for the same business
Fakes only: no model call, no outside request.
"""
from __future__ import annotations

from tests.work_items import WORK_MODELS  # noqa: E402,F401

import asyncio
import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from services import business_context
from tests.test_business_read import ISRAEL, NEW_YORK, WS_IL, Client, context

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
WEBSITE = 'cohen-builders.example'
ABOUT = 'We build family homes in the north. Licensed contractor since 2004.'
IL_FULL = {**ISRAEL, 'business': {**ISRAEL['business'], 'about': ABOUT, 'website': WEBSITE}}
US_ROW = {**NEW_YORK, 'user_id': WS_IL}            # the same business after its Region moved to New York
BEFORE_MIDNIGHT = datetime(2026, 11, 26, 21, 59, 59, 900000, tzinfo=timezone.utc)   # Jerusalem 23:59:59.9
AFTER_MIDNIGHT = datetime(2026, 11, 26, 22, 0, 1, tzinfo=timezone.utc)              # Jerusalem 00:00:01, 27 Nov
READ = business_context.read            # the real read, whatever a test has patched since


def ticking(monkeypatch, *instants):
    """The clock moves on at every reading: the first reading is the first instant, every later one the last."""
    seen = list(instants)

    def now():
        return seen.pop(0) if len(seen) > 1 else seen[0]
    monkeypatch.setattr(business_context, '_utcnow', now)


def reading(monkeypatch, row):
    """business_context.read with the fake database client holding `row` (what the item's bound client would see)."""
    calls = []

    def read(client, ws, **kw):
        calls.append(ws)
        return READ(Client([row]), ws, **kw)
    monkeypatch.setattr(business_context, 'read', read)
    return calls


def _sealed(monkeypatch, checkpoint: dict):
    """The checkpoint as the work row keeps it: sealed resume state (design review 4: a plaintext checkpoint is
    refused on read), under a test key."""
    from services import vault
    monkeypatch.setattr(vault, 'key_ring', lambda: (vault.MasterKey('test', bytes(32)),))
    return vault.seal_resume(WS_IL, 'work', 'w1', 'checkpoint', checkpoint)


def _system(request) -> str:
    return request.system if isinstance(request.system, str) else ' '.join(t.text for t in request.system)


def _block_of(text: str) -> dict:
    """The business block (business_context.block) inside a text, decoded."""
    start = text.index(business_context.BLOCK_OPEN) + len(business_context.BLOCK_OPEN)
    return json.loads(text[start:text.index(business_context.BLOCK_CLOSE, start)])


# ------------------------------------------------------------------ H1 one clock per step


# ------------------------------------------------------------------ H2 a resumed step gets a fresh snapshot


# ------------------------------------------------------------------ H3 the old model path

# ------------------------------------------------------------------ H4 the approved card

def test_h4_the_approved_cards_tools_run_with_a_fresh_snapshot(monkeypatch):
    from services.agent import autonomy, handlers, receipts as receipts_mod
    from services.agent.connectors import ActResult
    from services.agent.gate import content_hash
    reading(monkeypatch, IL_FULL)
    seen = {}

    async def carry_out(conn, tool, content, key, tctx, **kw):
        seen['tctx'] = tctx
        return ActResult('done', {'id': 'x'})

    async def not_paused(ws, client=None):
        return False
    monkeypatch.setattr(receipts_mod, 'carry_out', carry_out)
    monkeypatch.setattr(receipts_mod, 'by_approval', lambda *a: {'by': 'owner'})
    monkeypatch.setattr(autonomy, 'is_paused', not_paused)
    monkeypatch.setattr(handlers, 'store_for', lambda ctx: SimpleNamespace())
    monkeypatch.setattr(handlers, '_receipt_id', lambda store, key: 'r1')
    monkeypatch.setattr(handlers, '_receipt', lambda *a, **k: None)
    monkeypatch.setattr('services.agent.connectors.for_workspace', lambda ws: SimpleNamespace(absent=lambda ctx: {}))
    content = {'to': 'ruth@example.com', 'subject': 'Hello', 'body': 'Hello Ruth'}
    tool = 'create_task'
    ctx = SimpleNamespace(workspace_id=WS_IL, person_id='owner', conversation_id='c1', client=object(),
                          approval_id='a1', progress={})
    asyncio.run(handlers.run(ctx, {'tool': tool, 'content': content, 'content_hash': content_hash(tool, content)}))
    t = seen['tctx']
    assert t.business is not None and t.business.currency == 'ILS'
    assert t.timezone == 'Asia/Jerusalem' and t.now is not None and t.now.utcoffset().total_seconds() == 7200


# ------------------------------------------------------------------ H5 the cache race

# ------------------------------------------------------------------ M1 the everyday block

def test_m1_the_everyday_block_holds_about_and_the_website_never_phone_or_legal_name():
    block = context([IL_FULL]).for_block()
    assert block['about'] == ABOUT and block['website'] == WEBSITE
    assert 'phone' not in block and 'legal_name' not in block
    assert '+972' not in json.dumps(block) and 'Cohen Builders Ltd' not in json.dumps(block)


# ------------------------------------------------------------------ G the one-snapshot guard

def _guard():
    spec = importlib.util.spec_from_file_location('business_read_guard', ROOT / 'tools' / 'guards' / 'business_read.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _sources() -> dict:
    out = {}
    for rel in ('services/brain', 'services/agent'):
        for p in sorted((BACKEND / rel).rglob('*.py')):
            out[p.relative_to(BACKEND).as_posix()] = p.read_text(encoding='utf-8')
    out['services/business_context.py'] = (BACKEND / 'services' / 'business_context.py').read_text(encoding='utf-8')
    return out


@pytest.mark.needs_source('tools/guards/business_read.py')
def test_g_the_guard_passes_and_fails_a_second_clock_reading_and_a_second_region_read():
    g = _guard()
    assert g.br4() == []
    src = _sources()
    rel = 'services/business_context.py'
    planted = src[rel].replace('        return lf.to_local(self.at, _Zone(self.zone))',
                               '        return lf.to_local(_utcnow(), _Zone(self.zone))')
    assert planted != src[rel]
    assert any(p.startswith('BR4') for p in g.br4({**src, rel: planted}))
    rel = 'services/brain/record.py'
    planted = src[rel] + ('\n\ndef _planted(ws):\n    from services import business_context\n'
                          '    return business_context.read(None, ws)\n')
    assert any(p.startswith(f'BR4 {rel}') for p in g.br4({**src, rel: planted}))


# ------------------------------------------------------------------ P one block in every runtime
