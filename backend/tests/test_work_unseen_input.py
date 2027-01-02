"""Unseen billed input and calls settled above their reservation: the units that need no
database. Offline: no model, no network.

  - the expected ceiling of unseen billed input is data in one place (services/brain/estimate.json, key unseen) and every
    unseen-input call reads it: a search, a picture, a document page; a document whose pages cannot be counted and a
    file by reference keep the whole window
  - a model with a long-prompt price tier is priced at the tier its ceiling falls in
"""
from __future__ import annotations


import base64
import json


from services.brain import estimate
from services.brain.spend import unseen_parts


def _pdf(pages: int) -> str:
    objects = b''.join(b'%d 0 obj << /Type /Page /Parent 1 0 R >> endobj\n' % (n + 2) for n in range(pages))
    raw = b'%PDF-1.4\n1 0 obj << /Type /Pages /Count ' + str(pages).encode() + b' >> endobj\n' + objects + b'%%EOF'
    return base64.b64encode(raw).decode('ascii')


# ------------------------------------------------------------------ the data

def test_the_ceiling_is_data_in_one_place_with_the_starting_values():
    data = estimate.data()
    assert data['unseen'] == {'picture': 5_000, 'document_page': 11_000}
    assert estimate.unseen_ceiling() == {'picture': 5_000, 'document_page': 11_000}
    assert data['unseen']['document_page'] == data['unseen']['picture'] + 6_000, 'the picture of a page and a page of text'


def test_documents_are_counted_by_page_and_what_cannot_be_read_keeps_the_window():
    pdf = {'type': 'document', 'source': {'type': 'base64', 'media_type': 'application/pdf', 'data': _pdf(4)}}
    stripped, parts = unseen_parts({'messages': [{'role': 'user', 'content': [pdf]}]})
    assert parts == {'pictures': 0, 'pages': 4, 'whole': False} and _pdf(4) not in json.dumps(stripped)
    # pages that cannot be counted (not a PDF), a file by reference, an upload: the whole window
    for part in ({'type': 'document', 'source': {'type': 'text', 'media_type': 'text/plain', 'data': 'plain words'}},
                 {'type': 'input_file', 'file_id': 'file-1'},
                 {'type': 'container_upload', 'file_id': 'file-1'},
                 {'role': 'user', 'parts': [{'file_data': {'file_uri': 'gs://x', 'mime_type': 'application/pdf'}}]}):
        assert unseen_parts({'messages': [part]})[1]['whole'], part
    # Google inline data: a picture and a PDF
    google = {'contents': [{'role': 'user', 'parts': [{'inline_data': {'mime_type': 'image/png', 'data': 'iVBORw0KGgo='}},
                                                      {'inline_data': {'mime_type': 'application/pdf', 'data': _pdf(2)}}]}]}
    assert unseen_parts(google)[1] == {'pictures': 1, 'pages': 2, 'whole': False}
