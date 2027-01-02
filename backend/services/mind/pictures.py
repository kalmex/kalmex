"""One picture for the person, made while they wait and shown in the answer (tool create_picture).

The company is the one the chat thinks with when it makes pictures and its key is there, else the other one with a key. The
person's own key pays, inside the month's budget: the meter holds, measures and books the call as any other. The picture is
kept with the chat (door.keep_picture), and the answer carries a note with its id: {'key': 'picture', 'id', 'name', 'width',
'height', 'about'}; the words that describe it are for a screen reader.

While it is made the screen shows a quiet field of its shape (ctx.drawing, sent by stream.py). A picture belongs to an answer:
one that is written again after a restart finds the picture it made and does not pay for another."""
from __future__ import annotations

import asyncio
import logging
import re

from services import chat_pictures
from services.ai import health, pauses, pictures as api
from services.ai.errors import (AuthenticationError, BadRequestError, ModelNotFoundError, PermissionDeniedError, ProviderError,
                                ProviderTimeoutError, QuotaExceededError, RefusalError)
from services.ai.retry import may_be_billed
from services.ai.router import PROVIDER_NAMES
from services.mind import actions, door, near, sources, words
from services.security_errors import UsageUnavailable
from services.source_validation import in_turn
from services.usage import ledger, meter
from services.usage.tags import usage_tag

logger = logging.getLogger(__name__)
FEATURE = 'picture'                 # its own name in Usage
FROM = 4                            # pictures one new picture may start from
PROMPT, ABOUT, NAME = 8000, 600, 60
# what the company said about its account or this model: another model or the other company may still make it
ELSEWHERE = (ModelNotFoundError, PermissionDeniedError, QuotaExceededError, AuthenticationError)
VERIFY = 'https://platform.openai.com/settings/organization/general'


def _flat(text: str) -> str:
    return re.sub(r'\s+', ' ', str(text)).strip(' "\'.,!?').casefold()


def asked_by_person(ctx, quote) -> bool:
    """Something read here may shape a picture and may not start one: with anything from outside in the chat, the words that ask
    for it must stand in a message the person typed."""
    if not sources.foreign(ctx):
        return True
    said = _flat(quote)
    return bool(said) and any(said in _flat(message) for _, message in ctx.said_here)


async def _keys(ctx) -> list[tuple[str, str]]:
    """[(company, key)], the first to be asked first: the chat's own company, then one whose last word was a refusal last."""
    refused = await asyncio.to_thread(health.read, ctx.workspace_id)
    order = sorted(api.COMPANIES, key=lambda p: (health.state_of(refused.get(p)) is not None, p != ctx.thinks_with))
    found = []
    for company in order:
        if key := await asyncio.to_thread(ctx.keys, company):
            found.append((company, key))
    return found


async def _start_from(ctx, ids) -> tuple[list, dict | None]:
    """([(bytes, type, width, height)], None) of the pictures of this chat with these ids, or what is wrong."""
    known = {f['name']: f['id'] for f in ctx.files if f['type'].startswith('image/')}
    out = []
    for wanted in list(dict.fromkeys(str(i) for i in ids))[:FROM]:
        fid = wanted if wanted in known.values() else next((known[n] for n in near.names(wanted, list(known), 1)), wanted)
        row = await asyncio.to_thread(chat_pictures.one, ctx.client, ctx.workspace_id, ctx.conversation_id, fid)
        if row is None or not row['mime'].startswith('image/'):
            return [], {'error': 'No picture of this chat has this id.', 'pictures': [f for f in ctx.files if f['type'].startswith('image/')]}
        data = await asyncio.to_thread(chat_pictures.fetch, ctx.client, ctx.workspace_id, row)
        out.append((data, *await in_turn(api.opened, data)))
    return out, None


def _why(company: str, exc: ProviderError) -> dict:
    """One plain sentence of what the company said, and what would work."""
    name = PROVIDER_NAMES[company]
    if isinstance(exc, RefusalError):
        return {'error': words('picture.refused', company=name), **({'about': exc.category} if exc.category else {}),
                'said': exc.provider_message, 'try': 'Tell the person in one plain sentence what the company did not accept, and offer a picture that would work.'}
    if isinstance(exc, PermissionDeniedError) and 'verif' in exc.provider_message.lower():
        return {'error': words('picture.verify', company=name), 'where': VERIFY if company == 'openai' else ''}
    if isinstance(exc, ProviderTimeoutError):
        return {'error': words('picture.slow', company=name), 'try': 'A simpler picture is made faster. It may have been charged all the same.' if may_be_billed(exc) else ''}
    if code := pauses.stop_code(exc.kind):
        return {'error': words(f'picture.{code}', company=name)}
    if isinstance(exc, BadRequestError):
        return {'error': words('picture.failed', company=name), 'said': exc.provider_message}
    return {'error': words('picture.failed', company=name), 'try': 'The person can ask for it again in a minute.'}


async def _made(ctx, prompt: str, shape: str, given: list, clear: bool) -> tuple[api.Picture | None, dict | None]:
    """The picture, or what the person has to know. A call that may have been billed is never made a second time."""
    keys = await _keys(ctx)
    if not keys:
        ctx.button('models', api.COMPANIES)
        return None, {'error': words('picture.no_key'), 'try': words('picture.no_key.say')}
    first = None                                            # what the first company said is what the person hears
    for company, key in keys:
        for model in api.models(company, change=bool(given)):
            ctx.draws(*api.size(company, shape))
            ctx.half_made = PROVIDER_NAMES[company]
            try:
                with usage_tag(feature=FEATURE):
                    picture = await api.make(company, key, model, prompt, shape, sources=[(d, mime) for d, mime, *_ in given],
                                             user=ctx.person_id, clear=clear)
                ctx.half_made = ''
                await asyncio.to_thread(health.clear_if_bad, ctx.workspace_id, company)
                return picture, None
            except ledger.SpendingCapReached:
                ctx.half_made = ''
                ctx.button('usage')
                return None, {'error': words('month_budget')}
            except UsageUnavailable:
                ctx.half_made = ''
                return None, {'error': words('picture.not_counted')}
            except ProviderError as exc:
                ctx.half_made = ''
                logger.warning('request %s: %s made no picture (%s %s)', ctx.request_id, model, exc.kind, exc.code)
                first = first or (company, exc)
                if isinstance(exc, (QuotaExceededError, AuthenticationError)):
                    await asyncio.to_thread(health.note_error, ctx.workspace_id, company, exc.kind)
                    break
                if isinstance(exc, (ModelNotFoundError, PermissionDeniedError)):
                    continue
                if isinstance(exc, (RefusalError, BadRequestError)) or may_be_billed(exc) or exc.kind == 'invalid_response':
                    return None, _why(company, exc)
                break                                       # busy or away: the other company, when there is one
    if isinstance(first[1], ELSEWHERE):
        ctx.button('models', api.COMPANIES)
    return None, _why(*first)


def _note(view: dict, picture: tuple[int, int], about: str) -> dict:
    return {'key': 'picture', 'id': view['id'], 'name': view['name'], 'width': picture[0], 'height': picture[1], 'about': about}


async def create(args: dict, ctx) -> dict:
    if ctx.drawing is not None:
        return sources.Own({'error': 'One picture for each answer.', 'try': 'Say which one you made and offer the next.'})
    if not asked_by_person(ctx, args.get('quote')):
        return sources.Own({'error': 'No message of the person asks for this picture, so none was made.',
                            'try': 'If the person did ask, give their exact words as the quote. Else go on without a picture.'})
    prompt, about = str(args['description']).strip()[:PROMPT], re.sub(r'\s+', ' ', str(args['description'])).strip()[:ABOUT]
    title = re.sub(r'(?i)(?:\.(?:png|jpe?g|webp))+$', '', str(args.get('title') or '').strip())[:NAME] or 'Picture'          # its ending is what was made
    ctx.drawing = {}                                        # taken at once: a second call of the same round finds it so
    try:
        before = await asyncio.to_thread(chat_pictures.made_by, ctx.client, ctx.workspace_id, ctx.conversation_id, ctx.request_id)
        if before:
            data = await asyncio.to_thread(chat_pictures.fetch, ctx.client, ctx.workspace_id,
                                           await asyncio.to_thread(chat_pictures.one, ctx.client, ctx.workspace_id, ctx.conversation_id, before[0]['id']))
            view, size, cost = before[0], (await in_turn(api.opened, data))[1:], 0
        else:
            given, wrong = await _start_from(ctx, args.get('start_from') or ())
            if wrong:
                return sources.Own(wrong)
            shape = args.get('shape') if args.get('shape') in api.SHAPES else api.shape_of(*given[0][2:]) if given else 'square'
            picture, wrong = await _made(ctx, prompt, shape, given, args.get('transparent') is True)
            if picture is None:
                return sources.Own({k: v for k, v in wrong.items() if v})
            size, cost = (picture.width, picture.height), meter.counted_so_far()
            view = await asyncio.to_thread(door.keep_picture, ctx, f"{title}.{picture.mime.partition('/')[2].replace('jpeg', 'jpg')}", picture.data, picture.mime)
        note = _note(view, size, about)
        ctx.notes.append(note)
        ctx.files.append({'id': view['id'], 'name': view['name'], 'type': view['mime']})
        ctx.draws(*size, id=view['id'], about=about)
    except chat_pictures.Refused:
        return sources.Own({'error': words('picture.not_kept')})
    finally:
        if not any(n.get('key') == 'picture' for n in ctx.notes):
            ctx.draws(None)
    return sources.Own({'made': True, 'picture_id': view['id'], 'name': view['name'], **({'cost': actions.money_text(cost)} if cost else {}),
                        'note': 'The person sees it above your words, with Save and Share. Write one short sentence, or none of what it shows: no '
                                'description, no link, no cost unless asked. To change it, start from this id.'})

