"""S18 - FIGURE-IDS-KEYED (checks/registry-2-20-left/DESIGN-N1.md option A): a figure's id is keyed on its chat (or
work run) with the server secret, so a reference only resolves in the chat that issued it.

    K1  the same figure in two chats has two ids; chat A's reference in chat B is an unknown reference (held)
    K2  the same figure in the same chat keeps its id across requests (the business block's bytes and cache hold)
    K3  an id stored in another chat (a fact "the same as {{m_...}}") names nothing in this chat, in every N1 form
    K4  an id leaked in the same chat, written outside its braces, is held (raw_reference)
    K5  a clash adds a character; the same figure again keeps its id
    K6  the key is the server secret's: another secret, other ids; no setting: still keyed (process key), said once
    K7  a table needs its scope; a work run and a chat with the same id string are different scopes
    K8  an old ordinal id ("{{m1}}") is a malformed reference, never a figure
No database, no network, no model."""
from __future__ import annotations

from services.agent import figures
from tests import figure_ids

ORIGIN = {'source': 'business'}
BLOCK = '<memory>\n- Bike wash price: 40 ILS\n- Gift wrapping price: 75 ILS\n</memory>'


def chat(cid: str, block: str = BLOCK) -> tuple[figures.Table, str]:
    t = figures.Table(figures.chat_scope(cid))
    return t, str(figures.mark_words(block, t, letter='m', origin=ORIGIN))


def gift(t: figures.Table) -> str:
    return next(fid for fid, f in t.figures.items() if '75' in f.shown)


def test_k1_a_reference_from_chat_a_does_not_resolve_in_chat_b():
    a, _ = chat('chat-a')
    b, _ = chat('chat-b')
    assert len(a.figures) == len(b.figures) == 2
    assert set(a.figures).isdisjoint(b.figures), 'the same figures in two chats share no id'
    ref = '{{%s}}' % gift(a)
    assert figure_ids.codes(f'Gift wrapping is {ref}.', a) == []
    assert '75' in figures.render(f'Gift wrapping is {ref}.', a).text
    held = figures.render(f'Gift wrapping is {ref}.', b)
    assert [c for c, _ in held.missing] == ['unknown_reference'] and '75' not in held.text


def test_k2_the_same_figure_in_the_same_chat_keeps_its_id():
    a1, block1 = chat('chat-a')
    a2, block2 = chat('chat-a')
    assert list(a1.figures) == list(a2.figures) and block1 == block2


def test_k3_an_id_stored_in_another_chat_names_nothing_here_in_every_n1_form():
    a, _ = chat('chat-a')
    key = gift(a)
    forms = ['{{%s}}' % key, '\uff5b\uff5b%s\uff5d\uff5d' % key, '{\u200b{%s}}' % key, '{{ %s }}' % key]
    for form in forms:
        stored = BLOCK.replace('</memory>', f'- Setup fee: the same as {form}\n</memory>')
        b, block = chat('chat-b', stored)
        assert key not in b.figures and len(b.figures) == 2, form
        # whatever the model makes of the stored text, writing the key it read is refused in chat B
        assert figure_ids.codes('The setup fee is {{%s}}.' % key, b) == ['unknown_reference'], form
        # every reference the block holds is code's own, of chat B
        assert all(m.group(1) in b.figures for m in figures.REF.finditer(block)), form


def test_k4_an_id_leaked_in_the_same_chat_outside_its_braces_is_held():
    a, _ = chat('chat-a')
    key = gift(a)
    for leak in (f'{key} is the gift wrapping price.', f'Ref: {key.upper()}.', f'See {key[:2]}\u200b{key[2:]}.'):
        assert 'raw_reference' in figure_ids.codes(leak, a), leak
    # an id of another chat written bare is not this chat's id: nothing of chat B is named
    b, _ = chat('chat-b')
    assert 'raw_reference' not in figure_ids.codes(f'{key} is a code.', b)
    # honest words hold no key
    assert figure_ids.codes('Gift wrapping is {{%s}}, the bike wash less.' % key, a) == []


def test_k5_a_clash_adds_a_character_and_the_same_figure_keeps_its_id(monkeypatch):
    t = figures.Table(figures.chat_scope('chat-a'))
    monkeypatch.setattr(figures.Table, 'key', lambda self, letter, fields: 'abcdefghijklmnop')
    one = figures.mark_money(t, 'm', 40, 'ILS', ORIGIN)
    two = figures.mark_money(t, 'm', 75, 'ILS', ORIGIN)
    again = figures.mark_money(t, 'm', 40, 'ILS', ORIGIN)
    ids = list(t.figures)
    assert ids == ['m_abcde', 'm_abcdef'] and len(set(ids)) == 2
    assert t.get('m_abcde').shown != t.get('m_abcdef').shown
    assert str(one) != str(two) and str(again) == str(one)


def test_k6_the_ids_are_keyed_on_the_server_secret(monkeypatch, caplog):
    monkeypatch.setenv(figures.SECRET_SETTING, 'secret-one')
    monkeypatch.setattr(figures, '_SECRET_WARNED', [])
    one, _ = chat('chat-a')
    monkeypatch.setenv(figures.SECRET_SETTING, 'secret-two')
    two, _ = chat('chat-a')
    assert set(one.figures).isdisjoint(two.figures)
    assert not caplog.records, 'the setting is there: nothing said'
    monkeypatch.delenv(figures.SECRET_SETTING)
    monkeypatch.delenv('SUPABASE_SERVICE_ROLE_KEY', raising=False)
    with caplog.at_level('WARNING', logger=figures.__name__):
        three, _ = chat('chat-a')
        chat('chat-b')
    # the fallback is never silent: one plain line per process, naming the setting, never a value (CHECK-N1 L2)
    said = [r.getMessage() for r in caplog.records if r.name == figures.__name__]
    assert len(said) == 1 and said[0].startswith(figures.SECRET_SETTING + ' is not set') and '\n' not in said[0]
    assert set(three.figures).isdisjoint(one.figures) and all(figures.ID.fullmatch(f) for f in three.figures)
    assert all('secret' not in f for f in one.figures)


def test_k7_a_table_needs_its_scope_and_work_is_not_a_chat():
    import pytest
    for bad in (None, '', '  ', 'chat:', figures.chat_scope(None)):
        with pytest.raises(ValueError):
            figures.Table(bad)
    c = figures.Table(figures.chat_scope('x1'))
    w = figures.Table('work:x1')
    figures.mark_money(c, 'c', 0.25, 'USD', {'source': 'look', 'item': 'costs.charges', 'op': 'total'})
    figures.mark_money(w, 'c', 0.25, 'USD', {'source': 'look', 'item': 'costs.charges', 'op': 'total'})
    assert set(c.figures).isdisjoint(w.figures)


def test_k8_an_old_ordinal_id_is_malformed_never_a_figure():
    a, _ = chat('chat-a')
    for old in ('{{m1}}', '{{m2}}', '{{m2:75 ILS}}', '{{c1+c2}}'):
        got = figures.render(f'It is {old}.', a)
        # held (a code), and nothing written in: the unit is never shown with a figure of the table
        assert [c for c, _ in got.missing] == ['malformed_reference'] and got.text == 'It is [not in your records].', old


def test_a_code_inside_a_joined_name_is_no_money_and_italics_still_are():
    """Plant: the mark's start without its second look-behind: the random id "m_mk537" was read as 537 MMK (16 Dec)."""
    for text in ('The same as {{m_mk537}}', 'file ref_usd20 is ready', 'see m_mk537'):
        assert figures.amounts(text)[0] == [], text
    for text in ('_USD 50_', 'It costs MMK 537', 'usd20', '(ILS 75)'):
        assert len(figures.amounts(text)[0]) == 1, text
