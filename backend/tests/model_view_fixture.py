"""The views the web app's model screen tests and the browser check page read:
frontend/test-fixtures/model-views.json, built by services/ai/model_view.build from the real catalogue and the memory
record's one read, so the screens are tested on what the backend really sends. test_model_view_fixture holds the file
equal to a fresh build; `python -m tests.model_view_fixture` (from backend/) writes it again.

  empty     the catalogue before the first key is added
  three     one key for each provider, no chat override
  owner     the owner in their chat, Anthropic key only, the chat answered a minute ago (15,400 input tokens on
            Claude Sonnet 5.5): the switching cost shows for every other model
  member    a member with the starting rule (only the business default), the business default Claude Sonnet 5.5
  measured  the owner with R-M1's shape of figures on a test copy of the catalogue (Haiku, Opus measured; a token mix
            per reply), this chat on its own pick Claude Haiku 5.5 answered a minute ago, to show the cost, speed and
            switching warnings drawn; never the real catalogue's figures
  business  the owner with a business default for replies (Claude Haiku 5.5) and no own default (M4-FIX M-1)
  member_business   a member under the starting rule with that business default
  moved     the owner after the mover: this chat's pick and their own default for replies, and
            the business default for jobs, were on models their provider retired (one notice each)
"""
from __future__ import annotations

import json
from pathlib import Path

from tests.test_model_view import CORE0, DAY, HAIKU, OPUS, SONNET, measured_catalogue, record

PATH = Path(__file__).resolve().parents[2] / 'frontend' / 'test-fixtures' / 'model-views.json'
WARM = {'age_seconds': 60.0, 'input_tokens': 15_400, 'model': SONNET}
# the mover's notices as kalmex_model_moves holds them
MOVED = [
    {'id': '00000000-0000-4000-8000-000000000001', 'level': 'chat', 'kind': 'conversation', 'model': 'claude-sonnet-4-6',
     'provider': 'anthropic', 'chat_id': 'chat-1', 'moved_at': '2026-11-28T09:00:00+00:00'},
    {'id': '00000000-0000-4000-8000-000000000002', 'level': 'person', 'kind': 'conversation',
     'model': 'claude-opus-4-6', 'provider': 'anthropic', 'chat_id': None, 'moved_at': '2026-11-28T09:00:00+00:00'},
    {'id': '00000000-0000-4000-8000-000000000003', 'level': 'business', 'kind': 'jobs', 'model': 'claude-opus-4-6',
     'provider': 'anthropic', 'chat_id': None, 'moved_at': '2026-11-28T09:00:00+00:00'},
]
FIGURES = {'decision': {'right': 99, 'total': 100}, 'committed': {'committed': 130, 'turns': 130, 'share': 1.0}}


def view(*args, **kw):
    """The view with the kinds whose reader is live today (the registry's `models.<kind>` keys), as GET /models
    builds it."""
    from services.registry import reads
    from tests.test_model_view import view as built
    return built(*args, honoured=tuple(reads.honoured_model_kinds()), **kw)


def views() -> dict:
    member = record(roles={'person-2': 'member'})
    member.set_model('business', 'conversation', SONNET)
    measured = measured_catalogue({HAIKU: {'first_word_ms': {'median': 980.0, 'p90': 1400, 'n': 30}, **FIGURES},
                                   OPUS: {'first_word_ms': {'median': 2290.0, 'p90': 3100, 'n': 30}, **FIGURES}})
    picked = record()
    picked.set_model('chat', 'conversation', HAIKU)
    business = record()
    business.set_model('business', 'conversation', HAIKU)
    member_business = record(roles={'person-2': 'member'})
    member_business.set_model('business', 'conversation', HAIKU)
    refused = record(key_names={'OPENAI_API_KEY'})           # the Anthropic key is left out: its account is at its limit
    refused.set_model('person', 'conversation', SONNET)
    return {
        'about': __doc__.strip().splitlines()[0],
        'on': DAY.isoformat(),
        'owner': view(state=WARM),
        'empty': view(record(key_names=set()), chat=None),
        'three': view(record(key_names={'ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'GOOGLE_API_KEY'}), chat=None),
        'member': view(member, person='person-2', chat=None),
        'measured': view(picked, cat=measured, state={**WARM, 'model': HAIKU}),
        'business': view(business, state=WARM),
        'member_business': view(member_business, person='person-2', chat=None),
        'moved': view(record(), state=WARM, notices=MOVED),
        'refused': view(refused, refused={'anthropic': 'no_credit'}),
        'kinds': list(CORE0), 'models': {'sonnet': SONNET, 'haiku': HAIKU, 'opus': OPUS},
    }


def text() -> str:
    return json.dumps(views(), indent=1, sort_keys=True) + '\n'


if __name__ == '__main__':
    PATH.write_text(text(), encoding='utf-8', newline='\n')
    print(f'wrote {PATH}')
