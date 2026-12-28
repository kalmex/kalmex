"""S18.368 ANSWER-MANNERS: Kalmex does not drop or add things silently.

Why it failed: a contact on a page that stands only in a mailto:, tel: or wa.me link never reached the text the model
and the checker read, so the checker held the line back and nothing said so; a window button stood under any answer
that named the window; bullets of three styles stood in one answer.
The general feature: what a read gave may be repeated; what is left out is said; buttons and extras only when needed.

Real functions, no model call (the page through the fake web of the page reader tests).
"""
from __future__ import annotations

import asyncio
import json
import pytest

from services import page_reader, tenancy
from services.agent import connectors
from services.brain import abilities
from services.agent.evidence import ladder, sentences
from tests.test_work_handoff_s2_fix import _web

URL = 'https://shop.example/contact'
PAGE = ('<html><head><title>Shop</title></head><body><h1>Our shop</h1><p>Write or call us.</p>'
        '<a href="mailto:info@shop.example?subject=Hi">Mail us</a> <a href="mailto:sales@shop.example">Sales</a>'
        '<a href="tel:+972-50-123-4567">Call</a> <a href="https://wa.me/972501234567?text=hi">WhatsApp</a>'
        '<a href="mailto:unsubscribe@news.example?subject=unsubscribe">Unsubscribe</a>'
        '<a href="https://track.example/u?x=1">x</a></body></html>')


@pytest.fixture(autouse=True)
def vault_key(monkeypatch):
    from services import vault
    monkeypatch.setattr(vault, 'key_ring', lambda: (vault.MasterKey('test', bytes(32)),), raising=False)


def _read(monkeypatch, markup):
    _web(monkeypatch, {('shop.example', '/contact'): markup})
    ctx = connectors.ToolContext('ws-fix', 'person', 'chat', client=object())

    async def go():
        with tenancy.workspace_context('ws-fix'):
            return await page_reader.read(ctx, URL)
    return asyncio.run(go())


# ------------------------------------------------------------------ 1 the page reader gives the contact links

def test_a_page_gives_its_contact_links_once_each_and_marked(monkeypatch):
    page = _read(monkeypatch, PAGE)
    content = page['content']
    line = content.split('\n')[-1]
    assert line.startswith(page_reader.CONTACT_MARK)
    for held in ('info@shop.example', 'sales@shop.example', '+972-50-123-4567', '+972501234567'):
        assert content.count(held) == 1, held
    assert 'news.example' not in content and 'track.example' not in content
    assert 'subject' not in content


def test_a_hebrew_page_and_a_contact_already_in_its_text(monkeypatch):
    markup = ('<html><body><p>צרו קשר: info@shop.example</p><a href="mailto:info@shop.example">כתבו לנו</a>'
              '<a href="tel:0501234567">התקשרו</a></body></html>')
    content = _read(monkeypatch, markup)['content']
    assert content.count('info@shop.example') == 1            # visible already: not repeated
    assert 'phone 0501234567' in content and 'צרו קשר' in content


# ------------------------------------------------------------------ 2 the check accepts what the reads hold


def _unchecked(reply, scope):
    got = ladder.check_reply(reply, scope)
    assert ' '.join(got.said) == reply, 'the words always stand'
    return ladder.unchecked_addresses(reply, scope)


def test_an_address_in_a_mail_read_in_this_chat_is_accepted():
    mail = json.dumps({'source_tool': 'read_mail', 'available': True,
                       'data': {'from': 'Dana <dana@mine.example>', 'body': 'Please use dana@mine.example'}})
    scope = ladder.Scope(question='write to me', sources=('write to me', mail))
    assert _unchecked('Your address is dana@mine.example.', scope) == []
    assert _unchecked('Your address is dana@mine.exampl.', scope) == ['dana@mine.exampl']


# ------------------------------------------------------------------ 3 the window button

@pytest.mark.parametrize('question, answer, screen', [
    ('Compare my website with my business profile', 'The page lists three services.', None),
    ('What does my business profile say about prices?', 'Your profile lists prices. See below.', None),
    ('Where do I change my business profile?', 'It is in Settings.', 'business-profile'),
    ('Do the two match?', 'Open Business profile and set the tone.', 'business-profile'),
    ('Do the two match?', 'Both agree with your Business profile.', None),
    ('Business profile', '', 'business-profile'),
])
def test_the_window_button_only_when_the_answer_needs_it(question, answer, screen):
    note = abilities.window_note(question, answer=answer)
    assert (note or {}).get('screen') == screen


# ------------------------------------------------------------------ 4 one bullet style

def test_one_bullet_style_in_the_stored_answer():
    scope = ladder.Scope(question='q', sources=('q',))
    text = 'Things to know:\n- First point.\n* Second point.\n\u2022 Third point.\n  * Nested point.\n**Bold line**\n1. Number.'
    said = '\n'.join(ladder.check_reply(text, scope).said)
    bullets = [line.strip()[0] for line in said.split('\n') if sentences.is_item(line) and not line.strip()[0].isdigit()]
    assert bullets and set(bullets) == {'-'}
    assert '**Bold line**' in said and '1. Number.' in said


# ------------------------------------------------------------------ 5 the prompt


def test_an_address_that_starts_a_line_of_a_read_is_that_address():
    """16 Dec: the owner's own address stood at the start of a line and was held back as never read."""
    import json
    from services.agent import checks
    read = json.dumps({'content': 'Send\n\nana@acme.example\n\nOpen all day'})
    assert checks.contacts('Email: ana@acme.example', [read]) == []
    longer = json.dumps({'content': 'Send\n\nana@acme.example.test\n\nOpen all day'})
    assert checks.contacts('Email: nana@acme.example', [read]) and checks.contacts('Email: ana@acme.example', [longer])
