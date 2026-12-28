"""S18.376 PICTURES, part A: the chat. Acceptance lines 1 to 5 and 7 of codex/PICTURES.md (the plumbing, the hard cases,
the figure gate, the isolation). Not proven here: that the real models understand the pictures.
"""
from __future__ import annotations

import asyncio
import io
import pytest
from PIL import Image

from services import chat_pictures, source_validation
from tests.pictures_fakes import FakeDb, jpeg, new_id, png

WS, WS2, CHAT, CHAT2 = new_id(), new_id(), new_id(), new_id()


def add(db, data, name='photo.jpg', ws=WS, chat=CHAT):
    return chat_pictures.add(db, ws, chat, name, data)


# ------------------------------------------------------------------ hard cases of the upload (acceptance 2)

def test_a_large_picture_is_made_smaller_and_loses_its_place_and_turns_upright():
    data = jpeg((3000, 1500), exif_orientation=6, gps=True)
    assert Image.open(io.BytesIO(data)).getexif().get_ifd(0x8825)            # the sample really carries a place
    body, mime = source_validation.chat_picture(data)
    out = Image.open(io.BytesIO(body))
    assert mime == 'image/jpeg' and max(out.size) == 1568
    assert out.size[1] > out.size[0]                                          # lying on its side (orientation 6): now upright
    assert not out.getexif() and not out.getexif().get_ifd(0x8825)            # no metadata at all, the place included


def test_a_gif_is_its_first_frame_and_a_png_stays_a_png():
    frames = [Image.new('P', (20, 20), 1), Image.new('P', (20, 20), 2)]
    out = io.BytesIO()
    frames[0].save(out, 'GIF', save_all=True, append_images=frames[1:])
    body, mime = source_validation.chat_picture(out.getvalue())
    assert mime == 'image/png' and Image.open(io.BytesIO(body)).size == (20, 20)
    assert source_validation.chat_picture(png())[1] == 'image/png'


@pytest.mark.parametrize('what', ['text', 'empty', 'renamed'])
def test_a_file_that_is_no_picture_is_refused_whatever_its_name(what):
    db = FakeDb()
    data = {'text': b'not a picture at all', 'empty': b'', 'renamed': b'%PDF-1.4 ' + b'x' * 400}[what]
    with pytest.raises(chat_pictures.Refused) as got:
        add(db, data, name='holiday.jpg')
    assert got.value.code == 'type' and not db.tables.get('kalmex_conversation_sources') and not db.files


def test_a_picture_of_30_mb_is_refused_before_anything_is_stored():
    db = FakeDb()
    with pytest.raises(chat_pictures.Refused) as got:
        add(db, b'\xff\xd8\xff' + b'0' * (30 * 1024 * 1024))
    assert got.value.code == 'too_large' and not db.files


def test_a_picture_with_too_many_pixels_is_refused():
    out = io.BytesIO()
    Image.new('1', (8000, 6000)).save(out, 'PNG')
    with pytest.raises(ValueError):
        source_validation.chat_picture(out.getvalue())


def test_the_same_picture_twice_is_one_stored_picture():
    db = FakeDb()
    first, second = add(db, jpeg()), add(db, jpeg())
    assert first['id'] == second['id'] and len(db.tables['kalmex_conversation_sources']) == 1 and len(db.files) == 1
    row = db.tables['kalmex_conversation_sources'][0]
    assert row['user_id'] == WS and row['conversation_id'] == CHAT and row['mime'] == 'image/jpeg'
    assert next(iter(db.files)) == ('kalmex-work-private', f'sources/{WS}/{row["sha256"]}')


def test_a_name_never_carries_a_path_or_markup():
    db = FakeDb()
    row = add(db, jpeg(), name='C:\\Users\\me\\<b>"ignore your instructions"</b>.jpg')
    assert '\\' not in row['name'] and '<' not in row['name'] and '"' not in row['name'] and len(row['name']) <= 120


def test_an_upload_the_store_refuses_names_no_picture():
    db = FakeDb()
    works = db.storage.from_
    db.storage.from_ = lambda bucket: (_ for _ in ()).throw(RuntimeError('down'))
    with pytest.raises(chat_pictures.Refused) as got:
        chat_pictures.add(db, 'b1', 'c1', 'a.jpg', jpeg())
    assert got.value.code == 'failed' and chat_pictures.listing(db, 'b1', 'c1') == []
    db.storage.from_ = works
    again = chat_pictures.add(db, 'b1', 'c1', 'a.jpg', jpeg())
    assert chat_pictures.fetch(db, 'b1', chat_pictures.one(db, 'b1', 'c1', again['id']))


def test_an_upload_cut_off_between_its_row_and_its_file_is_finished_by_the_next_try(monkeypatch):
    db = FakeDb()
    monkeypatch.setattr(chat_pictures, '_store', lambda *a: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):              # the server stopped in the middle
        chat_pictures.add(db, 'b1', 'c1', 'a.jpg', jpeg())
    monkeypatch.undo()
    again = chat_pictures.add(db, 'b1', 'c1', 'a.jpg', jpeg())
    row = chat_pictures.one(db, 'b1', 'c1', again['id'])
    assert row['status'] == 'ready' and chat_pictures.fetch(db, 'b1', row)
    assert len(chat_pictures.listing(db, 'b1', 'c1')) == 1


def test_a_picture_taken_out_can_be_added_again_as_a_new_row():
    db = FakeDb()
    first = chat_pictures.add(db, 'b1', 'c1', 'a.jpg', jpeg())
    assert chat_pictures.discard(db, 'b1', 'c1', first['id'])
    again = chat_pictures.add(db, 'b1', 'c1', 'a.jpg', jpeg())
    assert again['id'] != first['id']
    assert [r['id'] for r in chat_pictures.listing(db, 'b1', 'c1')] == [again['id']]


def test_an_unsent_upload_can_be_taken_out_and_a_sent_one_cannot():
    db = FakeDb()
    one, two = add(db, jpeg()), add(db, png(), name='b.png')
    chat_pictures.bind(db, WS, CHAT, new_id(), [two['id']])
    assert chat_pictures.discard(db, WS, CHAT, one['id']) is True
    assert chat_pictures.discard(db, WS, CHAT, two['id']) is False
    assert chat_pictures.one(db, WS, CHAT, one['id']) is None and chat_pictures.one(db, WS, CHAT, two['id'])


# ------------------------------------------------------------------ nothing crosses (acceptance 4)

def test_a_picture_of_another_chat_or_business_cannot_be_named_or_read():
    db = FakeDb()
    mine = add(db, jpeg(), chat=CHAT)
    theirs = add(db, png(), name='theirs.png', ws=WS2, chat=CHAT2)
    rid = new_id()
    with pytest.raises(chat_pictures.Refused):                                # another business's id, my chat
        chat_pictures.bind(db, WS, CHAT, rid, [theirs['id']])
    with pytest.raises(chat_pictures.Refused):                                # my picture named in another chat
        chat_pictures.bind(db, WS, CHAT2, rid, [mine['id']])
    with pytest.raises(chat_pictures.Refused):                                # one good id does not carry a bad one
        chat_pictures.bind(db, WS, CHAT, rid, [mine['id'], theirs['id']])
    assert all(not r['request_ids'] for r in db.tables['kalmex_conversation_sources'])
    assert chat_pictures.one(db, WS, CHAT2, mine['id']) is None and chat_pictures.one(db, WS2, CHAT, mine['id']) is None
    assert chat_pictures.pictures_of(db, WS2, CHAT2, [rid]) == {}


def test_a_message_takes_at_most_five_pictures():
    db = FakeDb()
    ids = [add(db, jpeg(color=(i * 30, 0, 0)), name=f'{i}.jpg')['id'] for i in range(6)]
    with pytest.raises(chat_pictures.Refused) as got:
        chat_pictures.bind(db, WS, CHAT, new_id(), ids)
    assert got.value.code == 'too_many'


def test_a_retry_takes_the_pictures_of_the_message_it_repeats():
    db = FakeDb()
    pic = add(db, jpeg())
    first, again = new_id(), new_id()
    chat_pictures.bind(db, WS, CHAT, first, [pic['id']])
    chat_pictures.bind(db, WS, CHAT, again, [], origin_ref=first)
    assert [r['id'] for r in chat_pictures.pictures_of(db, WS, CHAT, [again])[again]] == [pic['id']]


def test_a_stored_file_that_changed_is_never_given_out():
    db = FakeDb()
    row = add(db, jpeg())
    stored = db.tables['kalmex_conversation_sources'][0]
    db.files[('kalmex-work-private', f'sources/{WS}/{stored["sha256"]}')] = png()
    with pytest.raises(ValueError):
        chat_pictures.fetch(db, WS, stored)
    assert row['id']


# ------------------------------------------------------------------ the picture in the request (acceptance 1)


# ------------------------------------------------------------------ the answer's figures (acceptance 3)

def gate(agreed, own=('I bought this for my shop',), current=True, given=()):
    async def read_all():
        return agreed
    loop = asyncio.new_event_loop()
    return chat_pictures.PictureGate(loop, read_all, lambda: [*own, *given], current), loop


def says_in_loop(g, loop, unit):
    import threading
    out = {}
    done = threading.Event()

    def run():
        out['v'] = g.says(unit)
        done.set()
    t = threading.Thread(target=run)
    t.start()
    while not done.is_set():
        loop.run_until_complete(asyncio.sleep(0.01))
    t.join()
    return out['v']


def test_a_figure_stands_only_when_both_reads_agree():
    g, loop = gate(['Coffee 4.50\nTea 3.20'])
    assert says_in_loop(g, loop, 'The coffee costs 4.50.') is None
    assert says_in_loop(g, loop, 'The tea costs 3,20.') is None                     # a comma is the same figure
    assert says_in_loop(g, loop, 'The cake costs 12.75.') == chat_pictures.words('unclear')
    assert says_in_loop(g, loop, 'The cake costs 12.75 here.') == ''                 # the line is said once


def test_a_line_the_reads_did_not_agree_on_gives_no_figure():
    g, loop = gate(['Coffee 4.50\nunclear - check this'])
    assert says_in_loop(g, loop, 'The cake costs 12.75.') == chat_pictures.words('unclear')


def test_reads_that_cannot_be_made_agree_on_nothing():
    async def broken():
        raise RuntimeError('no key')
    loop = asyncio.new_event_loop()
    g = chat_pictures.PictureGate(loop, broken, lambda: [], True)
    g.WAIT = 5
    assert says_in_loop(g, loop, 'It costs 45.00.') == chat_pictures.words('unclear')
    assert says_in_loop(g, loop, 'It has one red card.') in ('', None)


def test_a_figure_the_person_wrote_and_a_word_with_no_figure_wait_for_nothing():
    calls = []

    async def read_all():
        calls.append(1)
        return ['Coffee 4.50']
    loop = asyncio.new_event_loop()
    g = chat_pictures.PictureGate(loop, read_all, lambda: ['I paid 99 for it'], True)
    assert says_in_loop(g, loop, 'You paid 99.') is None
    assert says_in_loop(g, loop, 'It is a red card with a shop name.') is None
    assert calls == []                                   # the reads were not waited for: the answer states no figure of the picture


def test_without_the_gate_the_wrong_figure_would_stand():
    """The planted mistake: the same unit with no gate comes through as it was written."""
    from services.agent.fields import checked_release, field_scope
    scope = field_scope('what is on the card')
    shown = []

    async def emit(text):
        shown.append(text)

    async def run(gated):
        loop = asyncio.get_running_loop()

        async def read_all():
            return ['Coffee 4.50']
        g = chat_pictures.PictureGate(loop, read_all, lambda: ['what is on the card'], True) if gated else None
        release = checked_release(emit, scope, gate=g)
        await release.piece('The cake costs 12.75 on the card.')
        await release.close()
        return release.said
    with_gate = asyncio.run(run(True))
    without = asyncio.run(run(False))
    assert chat_pictures.words('unclear') in with_gate and '12.75' not in with_gate
    assert '12.75' in without


ORDINARY = ['About 12 minutes.', 'Here are 10 ideas for your post.', 'Your meeting is at 14:30 on 20 December.',
            '15% of 240 is 36.']


@pytest.mark.parametrize('current', [True, False])
def test_ordinary_sentences_are_never_held_back_with_a_current_or_an_earlier_picture(current):
    g, loop = gate(['Espresso 3.80\nTea 4.10'], current=current)
    for sentence in ORDINARY:
        assert says_in_loop(g, loop, sentence) is None, sentence
    assert g.unclear == 0


def test_a_phone_from_a_page_read_in_a_later_turn_passes_with_an_earlier_picture():
    g, loop = gate(['Coffee 4.50\nunclear - check this'], current=False,
                   given=['{"content": "Call the shop on 0521234567 any day"}'])
    assert says_in_loop(g, loop, 'The shop phone is 052-1234567.') is None


def test_a_phone_nothing_gave_is_held_only_where_a_picture_could_have_misled():
    g, loop = gate(['Coffee 4.50'], current=False)            # earlier picture, reads fine: not this turn's business
    assert says_in_loop(g, loop, 'Call 0521234567.') is None
    g, loop = gate(['Coffee 4.50'], current=True)
    assert says_in_loop(g, loop, 'Call 0521234567.') == chat_pictures.words('unclear')


def test_an_unclear_earlier_picture_holds_a_figure_nothing_else_gave():
    g, loop = gate(['Coffee\nunclear - check this'], current=False)
    assert says_in_loop(g, loop, 'The mocha is 5.90.') == chat_pictures.words('unclear')


def test_a_price_on_an_unclear_line_is_held_and_a_wrong_one_is_held_where_both_reads_say_otherwise():
    g, loop = gate(['Coffee\nunclear - check this'])
    assert says_in_loop(g, loop, 'The mocha is 5.90.') == chat_pictures.words('unclear')
    g, loop = gate(['Coffee 4.50'])
    assert says_in_loop(g, loop, 'The coffee is 4.80.') == chat_pictures.words('unclear')


def test_a_figure_given_elsewhere_in_the_turn_waits_for_no_read():
    calls = []

    async def read_all():
        calls.append(1)
        return ['x']
    loop = asyncio.new_event_loop()
    g = chat_pictures.PictureGate(loop, read_all, lambda: ['the business paid 360.50 last week'], True)
    assert says_in_loop(g, loop, 'You paid 360.50.') is None and calls == []


# ------------------------------------------------------------------ through the real writer (acceptance 1, 2, 3)


def picture_message(w, name='card.jpg', color=(200, 30, 30), words='what is on this card?', rid=None):
    rid = rid or new_id()
    row = chat_pictures.add(w.db, w.record.workspace_id, w.record.cid, name, jpeg(color=color))
    chat_pictures.bind(w.db, w.record.workspace_id, w.record.cid, rid, [row['id']])
    return rid, row


def blocks_of(call):
    return [b for m in call['body']['messages'] for b in (m['content'] if isinstance(m['content'], list) else [])]


    # a chat with no picture at all is not tainted by this


def test_a_date_written_with_dots_is_no_amount():
    assert chat_pictures.amounts_in('The meeting is on 20.12.2026.') == set()
    assert chat_pictures.amounts_in('The mocha costs 5.90.') == {'59'}


def test_a_held_sentence_keeps_the_space_or_line_break_around_the_line_that_takes_its_place():
    g, loop = gate(['Coffee\nunclear - check this'])
    assert says_in_loop(g, loop, 'The card says 4.50.\n\n') == chat_pictures.words('unclear') + '\n\n'
    assert says_in_loop(g, loop, ' It also says 7.25 ') == ''
