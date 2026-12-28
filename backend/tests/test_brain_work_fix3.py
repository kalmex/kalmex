"""B4 fix round 3 (docs/evidence/b4/FIX2-DESIGN.md, Revision after check 3; CONTRACT 18.10): the units that need no
database. Offline: no model, no network.

  - the expected ceiling of unseen billed input is data in one place (the routing data, key unseen_input) and every
    unseen-input call reads it: a search, a picture, a document page; a document whose pages cannot be counted and a
    file by reference keep the whole window
  - a model with a long-prompt price tier is priced at the tier its ceiling falls in
  - a marked job (a call settled above its reservation): the engine runs only its closing round, inside the room left,
    else ends with the existing limit answer; never a continue card
"""
from __future__ import annotations

from tests.work_items import WORK_MODELS  # noqa: E402,F401

import base64
import json

import httpx
import pytest

from services.brain import estimate
from services.brain.spend import unseen_parts


def _call(url, body):
    from services.usage import meter
    request = httpx.Request('POST', url, json=body)
    return meter.Call(meter.provider_of(request) or 'none', request)


def _search_body(model, uses=1):
    from services import web_search
    return {'model': model, 'max_tokens': 1024,
            'messages': [{'role': 'user', 'content': web_search.ANTHROPIC_PROMPT.format(query='road works tenders')}],
            'tools': [{**web_search.ANTHROPIC_TOOL, 'max_uses': uses}]}


def _pdf(pages: int) -> str:
    objects = b''.join(b'%d 0 obj << /Type /Page /Parent 1 0 R >> endobj\n' % (n + 2) for n in range(pages))
    raw = b'%PDF-1.4\n1 0 obj << /Type /Pages /Count ' + str(pages).encode() + b' >> endobj\n' + objects + b'%%EOF'
    return base64.b64encode(raw).decode('ascii')


# ------------------------------------------------------------------ the data

def test_the_ceiling_is_data_in_one_place_with_the_starting_values():
    data = json.loads(estimate.WORK_TABLE.read_text(encoding='utf-8'))
    row = data['unseen_input']
    assert (row['picture_tokens'], row['document_page_tokens']) == (5_000, 11_000)
    assert estimate.unseen_ceiling() == {'picture': 5_000, 'document_page': 11_000}
    assert all(mode['max_uses'] == 1 for mode in data['search']['modes'].values())
    # the picture value is the turn budget's upper price of a picture on the dearest Anthropic input rate
    from services.agent.turn_budget import VISION_USD
    from services.ai import catalog
    dearest = max(m['prices']['input'] for m in catalog.data()['models'].values() if m.get('provider') == 'anthropic')
    assert row['picture_tokens'] * dearest / 1e6 == pytest.approx(VISION_USD)
    assert row['document_page_tokens'] == row['picture_tokens'] + estimate.data()['tokens']['page']


def test_documents_are_counted_by_page_and_what_cannot_be_read_keeps_the_window():
    pdf = {'type': 'document', 'source': {'type': 'base64', 'media_type': 'application/pdf', 'data': _pdf(4)}}
    stripped, parts = unseen_parts({'messages': [{'role': 'user', 'content': [pdf]}]})
    assert parts == {'pictures': 0, 'pages': 4, 'whole': False} and _pdf(4) not in json.dumps(stripped)
    # pages that cannot be counted (not a PDF), a file by reference, an upload: the whole window (round 2's rule)
    for part in ({'type': 'document', 'source': {'type': 'text', 'media_type': 'text/plain', 'data': 'plain words'}},
                 {'type': 'input_file', 'file_id': 'file-1'},
                 {'type': 'container_upload', 'file_id': 'file-1'},
                 {'role': 'user', 'parts': [{'file_data': {'file_uri': 'gs://x', 'mime_type': 'application/pdf'}}]}):
        assert unseen_parts({'messages': [part]})[1]['whole'], part
    # Google inline data: a picture and a PDF
    google = {'contents': [{'role': 'user', 'parts': [{'inline_data': {'mime_type': 'image/png', 'data': 'iVBORw0KGgo='}},
                                                      {'inline_data': {'mime_type': 'application/pdf', 'data': _pdf(2)}}]}]}
    assert unseen_parts(google)[1] == {'pictures': 1, 'pages': 2, 'whole': False}


# ------------------------------------------------------------------ a marked job

class FakeLease:
    token, stop, pause = 'lease-1', False, False

    def beat(self):
        return {}


class FakeDb:
    ws = 'ws-1'

    def __init__(self):
        self.answers = []

    def answer(self, wid, lease, answer):
        self.answers.append(answer)
        return {}
