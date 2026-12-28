"""S18 - FIGURES-F1-OPTB-FIX3E: a proven value passes as it is; only unproven values are judged as money.

CHECK-OPTB-FIX3D High 1: the closed check read every closed value as possible money, even values its checker had
already proven (the person's own budget in a plan's need, a mail id a search returned, a link the person wrote). Every
closed value now carries its proof from where its checker proved it (services/ai/arguments.py `Checked`); a proven
value passes unchanged whatever it looks like, and only an unproven value meets the money reader.
"""
from __future__ import annotations

from tests.work_items import WORK_MODELS  # noqa: E402,F401

import json
import random
import string
from types import SimpleNamespace

import pytest

from services.ai import arguments
from services.ai.sealed import ModelText
from tests.b5_support import run


# ------------------------------------------------------------------ planning: a need that quotes the person's budget


# ------------------------------------------------------------------ delegation keeps its own item


# ------------------------------------------------------------------ record ids and links

def _ids(kind: str, n: int, seed: int) -> list[str]:
    rng = random.Random(seed)
    hexd, b64 = '0123456789abcdef', string.ascii_letters + string.digits
    if kind == 'gmail':
        return [''.join(rng.choice(hexd) for _ in range(16)) for _ in range(n)]
    if kind == 'outlook':
        return ['AAMkAG' + ''.join(rng.choice(b64 + '-_') for _ in range(40)) + '=' for _ in range(n)]
    if kind == 'drive':
        return ['1' + ''.join(rng.choice(b64 + '-_') for _ in range(32)) for _ in range(n)]
    return [''.join(rng.choice(hexd) for _ in range(32)) for _ in range(n)]      # an undashed uuid


@pytest.mark.parametrize('kind', ['gmail', 'outlook', 'drive', 'uuid'])
def test_every_id_a_search_returned_is_read_as_it_is(kind):
    """2,000 ids of each provider's form, each listed by the search the turn read (the runtime passes the records it
    read as `sources`): every one passes read_email unchanged, whatever the money reader would make of it."""
    ids = _ids(kind, 2000, seed=len(kind))
    listed = json.dumps({'messages': [{'id': i, 'subject': 'Invoice'} for i in ids]})
    refused = [i for i in ids if run(arguments.accept('read_email', {'id': ModelText(i)}, sources=(listed,)))
               != {'id': i}]
    assert refused == [], (len(refused), refused[:5])


def test_an_id_no_record_holds_is_judged_and_a_typed_amount_is_refused():
    listed = json.dumps({'messages': [{'id': 'a2f6fe608e8c6dcf'}]})
    assert run(arguments.accept('read_email', {'id': ModelText('EUR891')}, sources=(listed,))) is None
    assert run(arguments.accept('read_email', {'id': ModelText('em-101')}, sources=(listed,))) == {'id': 'em-101'}
    assert run(arguments.accept('remember', {'fact': ModelText('x'), 'subject': ModelText('eur_89')})) is None


@pytest.mark.parametrize('url', ['https://github.com/kalmex/kalmex/commit/a2f6fe608e8c6dcf',
                                 'https://docs.google.com/document/d/1A_2BcdefghIJKlm-nOP34qrstUv56W7XYZ/edit'])
def test_a_link_the_person_wrote_is_passed_to_browse_page(url):
    got = run(arguments.accept('browse_page', {'url': ModelText(url)}, question=f'Please read {url} for me'))
    assert got == {'url': url}
    bare = url.split('://', 1)[1]
    got = run(arguments.accept('browse_page', {'url': ModelText(url)}, question=f'Please read {bare}'))
    assert got == {'url': url}, 'written without its scheme, the link is still the person\'s'


def test_a_link_with_a_typed_amount_that_nobody_gave_is_refused():
    assert run(arguments.accept('browse_page', {'url': ModelText('https://x.example/pay/89-eur')})) is None


def test_no_shape_exception_is_left():
    import inspect
    src = inspect.getsource(arguments)
    assert '_UUID' not in src and 'def _closed(' not in src
