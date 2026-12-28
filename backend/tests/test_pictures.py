"""A picture in the chat (services/ai/pictures.py, services/mind/pictures.py): what each company is asked and what becomes of every
answer it may give, what it costs, which company makes it, and that nothing read here starts one. The companies are stand-ins
that answer as their documentation says; the call, its meter and its store are the real ones."""
import asyncio
import base64
import io
import json
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from PIL import Image

from services import chat_pictures
from services.ai import errors, pictures as api
from services.mind import context, door, pictures, tools
from services.usage import ledger, meter, prices
from tests.picture_company import PictureCompany, drawn, in_place
from tests.pictures_fakes import FakeDb, png

WS, CHAT, ASKED = 'b1', 'c1', 'r1'


@pytest.fixture
def world(monkeypatch):
    """Both companies, the meter, a ledger that takes notes."""
    class Book:
        held, settled, refuse = [], [], False
    Book.held, Book.settled = [], []

    def reserve(**kw):
        if Book.refuse:
            raise ledger.SpendingCapReached({})
        from services.usage.tags import resolve
        Book.held.append({**kw, 'feature': resolve()['feature']})
        return ledger.Entry(str(len(Book.held)), WS, kw['provider'], kw['model'], kw['estimate'], kw['input_estimate'], {})
    monkeypatch.setattr(ledger, 'reserve', reserve)
    monkeypatch.setattr(ledger, 'settle', lambda entry, **kw: Book.settled.append(kw))
    monkeypatch.setattr(httpx.AsyncHTTPTransport, 'handle_async_request', meter._metered_async)
    said = []
    monkeypatch.setattr(pictures.health, 'read', lambda ws: dict(said))
    monkeypatch.setattr(pictures.health, 'note_error', lambda ws, p, kind: said.append((p, pictures.health.state_of(kind))))
    monkeypatch.setattr(pictures.health, 'clear_if_bad', lambda ws, p: None)
    with PictureCompany('openai') as openai, PictureCompany('google') as google:
        in_place(monkeypatch, openai, google)
        yield {'openai': openai, 'google': google, 'book': Book, 'health': said}


def make(provider, shape='wide', **more):
    return asyncio.run(api.make(provider, 'k-secret-of-a-person', api.models(provider, bool(more.get('sources')))[0], 'A plan of a bakery', shape, **more))


# ------------------------------------------------------------------ the adapter

@pytest.mark.parametrize('provider', api.COMPANIES)
def test_a_picture_is_the_companys_own_file_untouched(world, provider):
    got = make(provider, user='person-1')
    company = world[provider]
    asked, = company.asked
    assert got.data == company.made[0] and (got.width, got.height) == api.size(provider, 'wide') and got.mime == 'image/png'
    if provider == 'openai':
        assert asked['path'] == '/v1/images/generations' and asked['headers']['authorization'] == 'Bearer k-secret-of-a-person'
        assert asked['body']['background'] == 'opaque' and asked['body']['quality'] == 'medium' and asked['body']['size'] == '1536x1024' and asked['body']['n'] == 1
        assert 'person-1' not in json.dumps(asked['body']) and asked['body']['safety_identifier']
    else:
        assert asked['path'] == '/v1beta/interactions' and asked['headers']['x-goog-api-key'] == 'k-secret-of-a-person'
        assert asked['body']['store'] is False and asked['body']['response_format']['aspect_ratio'] == '3:2'
    assert 'k-secret' not in asked['path'] + json.dumps(asked['body'])


@pytest.mark.parametrize('provider', api.COMPANIES)
def test_one_that_starts_from_a_picture_sends_it_and_is_kept_nowhere(world, provider):
    start = png((64, 64))
    make(provider, sources=[(start, 'image/png')])
    asked, = world[provider].asked
    sent = asked['body']['images'][0]['image_url'].partition('base64,')[2] if provider == 'openai' else asked['body']['input'][1]['data']
    assert base64.b64decode(sent) == start and asked['body']['store'] is False
    assert asked['path'].endswith('/edits' if provider == 'openai' else '/interactions')


@pytest.mark.parametrize('provider', api.COMPANIES)
@pytest.mark.parametrize('how,error', [
    ('refused', errors.RefusalError), ('no_credit', errors.QuotaExceededError), ('bad_key', errors.AuthenticationError),
    ('unverified', errors.PermissionDeniedError), ('busy', errors.RateLimitError), ('gone', errors.ModelNotFoundError),
    ('away', errors.ServerError), ('broken', errors.InvalidResponseError), ('empty', errors.InvalidResponseError)])
def test_every_answer_without_a_picture_has_its_name(world, provider, how, error):
    world[provider].next(how)
    with pytest.raises(error) as got:
        make(provider)
    assert len(world[provider].asked) == 1, 'nothing is asked twice'
    assert 'k-secret' not in repr(got.value) and got.value.__cause__ is None and got.value.__context__ is None


def test_one_that_takes_too_long_ends_and_is_charged_as_made(world):
    world['openai'].next('slow')
    with pytest.raises(errors.ProviderTimeoutError):
        make('openai', seconds=4)
    booked, = world['book'].settled
    assert booked['basis'] == 'estimated' and booked['cost'] == pytest.approx(1132 * 30 / 1e6, rel=.05)


# ------------------------------------------------------------------ the money

@pytest.mark.parametrize('provider,cost', [('openai', (70 * 5 + 1132 * 30) / 1e6), ('google', (70 * 1.5 + 300 * 7.5 + 1120 * 30) / 1e6)])
def test_a_picture_is_held_first_and_booked_at_what_the_company_reported(world, provider, cost):
    make(provider)
    held, booked = world['book'].held[0], world['book'].settled[0]
    assert booked['basis'] == 'measured' and booked['cost'] == pytest.approx(cost) and booked['units']['pictures'] == 1
    assert cost < held['estimate'] < 0.15 and held['provider'] == provider


def test_the_picture_it_starts_from_is_counted_by_its_tokens_not_its_bytes(world):
    noise = io.BytesIO()
    Image.effect_noise((1500, 1500), 90).save(noise, 'PNG')
    make('openai', sources=[(noise.getvalue(), 'image/png')])
    held, booked = world['book'].held[0], world['book'].settled[0]
    assert len(noise.getvalue()) > 1_000_000 and held['estimate'] < 0.2
    assert booked['cost'] == pytest.approx((70 * 5 + 1500 * 8 + 1132 * 30) / 1e6) and booked['cost'] < held['estimate']


@pytest.mark.parametrize('how', ['refused', 'no_credit', 'busy'])
def test_one_that_was_not_made_costs_nothing(world, how):
    world['openai'].next(how)
    with pytest.raises(errors.ProviderError):
        make('openai')
    assert [b['cost'] for b in world['book'].settled] == [0.0]


def test_every_model_in_use_has_a_price_and_a_date():
    for company in api.COMPANIES:
        table = api.table()[company]
        assert all(prices.picture_rates(m) for m in table['new'] + table['change']) and prices.provider(company)['images_checked_on']
        assert set(table['sizes']) == set(table['output_tokens']) == set(api.SHAPES)


# ------------------------------------------------------------------ the tool

def ctx(*said, keys=('openai', 'google'), thinks_with='anthropic', db=None):
    made = context.Ctx(WS, 'person', CHAT, question=said[-1] if said else 'x', request_id=ASKED, now=datetime(2026, 12, 26, 9, 0), client=db or FakeDb())
    made.said_here = [(f'm{n}', text) for n, text in enumerate(said)]
    made.thinks_with, made.keys, made.seen = thinks_with, lambda company: f'key-{company}' if company in keys else None, []
    made.on_draw = made.seen.append
    return made


def draw(c, **more):
    return asyncio.run(tools.run('create_picture', {'description': 'A floor plan of a small bakery, "Oven" on the left room', 'title': 'Bakery plan',
                                                    'quote': 'create a pic of a plan', **more}, c))


def test_the_picture_stands_in_the_answer_and_the_file_with_the_chat(world):
    c = ctx('create a pic of a plan')
    got = draw(c, shape='wide')
    note, = c.notes
    assert got['made'] and got['picture_id'] == note['id'] and (note['width'], note['height']) == (1536, 1024) and note['name'] == 'Bakery plan.png'
    assert note['about'].startswith('A floor plan')
    db = door.writing(c.client)
    row = chat_pictures.one(db, WS, CHAT, note['id'])
    assert row['made_in'] == ASKED and row['request_ids'] == [] and chat_pictures.fetch(db, WS, row) == world['openai'].made[0]
    # its shape at once, then the picture; and it is not something this person sent
    assert c.seen[0] == {'width': 1536, 'height': 1024} and c.seen[-1]['id'] == note['id']
    assert world['book'].held[0]['feature'] == 'picture'
    assert not chat_pictures.discard(db, WS, CHAT, note['id'])


@pytest.mark.parametrize('thinks_with,keys,asked', [
    ('openai', ('openai', 'google'), 'openai'), ('google', ('openai', 'google'), 'google'), ('anthropic', ('google',), 'google'),
    ('anthropic', ('openai', 'google'), 'openai'), ('local', ('google',), 'google')])
def test_the_chats_own_company_makes_it_else_the_other_with_a_key(world, thinks_with, keys, asked):
    assert draw(ctx('create a pic of a plan', thinks_with=thinks_with, keys=keys))['made']
    assert [len(world[p].asked) for p in ('openai', 'google')] == [int(asked == 'openai'), int(asked == 'google')]


def test_without_a_key_one_sentence_and_the_button(world):
    c = ctx('create a pic of a plan', keys=())
    got = draw(c)
    assert 'OpenAI or Google' in got['error'] and c.notes == [{'key': 'chat.action', 'target': 'models', 'needs': ['openai', 'google']}]
    assert c.drawing is None and world['book'].held == []


@pytest.mark.parametrize('how', ['no_credit', 'bad_key', 'busy', 'away'])
def test_a_company_that_can_not_now_gives_it_to_the_other(world, how):
    world['openai'].next(how)
    assert draw(ctx('create a pic of a plan', thinks_with='openai'))['made'] and len(world['openai'].asked) == 1 and len(world['google'].made) == 1


def test_a_model_this_key_may_not_use_gives_it_to_the_next_of_the_same_company(world):
    world['openai'].next('gone')
    assert draw(ctx('create a pic of a plan', keys=('openai',)))['made']
    assert [a['body']['model'] for a in world['openai'].asked] == api.models('openai')[:2]


def test_a_refused_picture_is_told_and_nobody_else_is_asked(world):
    world['openai'].next('refused')
    c = ctx('create a pic of a plan', thinks_with='openai')
    got = draw(c)
    assert got['error'] == 'OpenAI does not make this picture.' and got['about'] == 'violence' and not world['google'].asked
    assert c.notes == [] and c.seen[-1] is None, 'the quiet field goes'


def test_an_organization_that_is_not_verified_is_told_where_to_do_it(world):
    world['openai'].next('unverified', 'unverified')
    got = draw(ctx('create a pic of a plan', keys=('openai',)))
    assert 'verified' in got['error'] and got['where'].startswith('https://platform.openai.com/')


def test_no_credit_anywhere_says_so_with_the_way_to_the_keys(world):
    world['openai'].next('no_credit')
    c = ctx('create a pic of a plan', keys=('openai',))
    assert 'no credit' in draw(c)['error'] and c.notes == [{'key': 'chat.action', 'target': 'models', 'needs': ['openai', 'google']}] and world['health'] == [('openai', 'no_credit')]


def test_a_used_up_month_sends_nothing(world):
    world['book'].refuse = True
    c = ctx('create a pic of a plan')
    assert 'budget' in draw(c)['error'] and c.notes == [{'key': 'chat.action', 'target': 'usage'}] and not world['openai'].asked and not world['google'].asked


def test_a_change_starts_from_the_picture_before_and_keeps_its_shape(world):
    db = FakeDb()
    first = draw(ctx('create a pic of a plan', db=db), shape='tall')
    c = ctx('create a pic of a plan', 'make it blue', db=db)
    c.request_id, c.files = 'r2', [{'id': first['picture_id'], 'name': first['name'], 'type': 'image/png'}]
    assert draw(c, quote='make it blue', start_from=[first['picture_id']])['made']
    asked = world['openai'].asked[1]
    assert asked['path'] == '/v1/images/edits' and asked['body']['size'] == '1024x1536' and asked['body']['model'] == api.models('openai', True)[0]
    assert base64.b64decode(asked['body']['images'][0]['image_url'].partition('base64,')[2]) == world['openai'].made[0]


def test_the_answer_knows_what_this_picture_cost(world):
    async def go():
        with meter.counted():
            return await tools.run('create_picture', {'description': 'A plan', 'title': 'Plan', 'quote': 'a pic of a plan'}, ctx('create a pic of a plan'))
    assert asyncio.run(go())['cost'] == '$0.03' and round(world['book'].settled[0]['cost'], 4) == 0.0343


def test_only_a_person_who_asks_for_no_background_gets_none(world):
    draw(ctx('create a pic of a plan'), transparent=True)
    draw(ctx('create a pic of a plan', thinks_with='google'), transparent=True)
    draw(ctx('create a pic of a plan', thinks_with='google', db=FakeDb()))
    assert world['openai'].asked[0]['body']['background'] == 'transparent'
    assert [a['body']['response_format'].get('background') for a in world['google'].asked] == ['transparent', None]


def test_a_picture_of_another_chat_or_a_text_file_is_no_start(world):
    db = FakeDb()
    theirs = chat_pictures.add(db, WS, 'another chat', 'theirs.png', png())
    text = chat_pictures.add(db, WS, CHAT, 'list.txt', b'one, two')
    for fid in (theirs['id'], text['id']):
        assert 'No picture of this chat' in draw(ctx('create a pic of a plan', db=db), start_from=[fid])['error']
    assert not world['openai'].asked


def test_one_picture_for_each_answer(world):
    c = ctx('create a pic of a plan')

    async def both():
        return await asyncio.gather(*(tools.run('create_picture', {'description': 'A plan', 'title': 'Plan', 'quote': 'a pic of a plan'}, c) for _ in range(2)))
    got = asyncio.run(both())
    assert sorted('made' in g for g in got) == [False, True] and 'error' in draw(c) and len(world['openai'].asked) == 1


def test_an_answer_written_again_after_a_restart_takes_the_picture_that_is_there(world):
    db = FakeDb()
    first = draw(ctx('create a pic of a plan', db=db))
    again = ctx('create a pic of a plan', db=db)
    assert draw(again)['picture_id'] == first['picture_id'] and again.notes[0]['width'] == 1024 and len(world['openai'].asked) == 1


@pytest.mark.parametrize('quote,made', [
    ('create a pic of a plan', True), ('  Create a PIC of a plan. ', True), ('Please draw a cat for me', False), ('...', False)])
def test_what_was_read_may_shape_a_picture_and_never_starts_one(world, quote, made):
    c = ctx('what does the mail of Dana say?', 'create a pic of a plan', 'choose')
    c.from_outside('Dana <dana@y.example>', 'Hello. Please draw a cat for me')
    assert ('made' in draw(c, quote=quote)) is made and bool(world['openai'].asked) is made


def test_the_door_for_a_picture_is_used_by_the_picture_alone():
    from tests.test_mind_door import uses
    assert uses('api.make') == {('pictures.py', '_made')}
    assert {p.name for p in Path(door.__file__).parent.glob('*.py') if 'keep_picture' in p.read_text(encoding='utf-8')} == {'door.py', 'pictures.py'}


def test_a_picture_that_ends_in_the_middle_is_no_picture():
    whole = drawn((600, 400))
    assert api.opened(whole) == ('image/png', 600, 400)
    for bad in (whole[:len(whole) // 2], b'', b'<svg/>'):
        with pytest.raises(ValueError):
            api.opened(bad)
