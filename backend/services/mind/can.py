"""What Kalmex can do for this person, here and now: the one list (can.json) with the state of each thing beside it.

kalmex_help gives it to the AI, which says it in its own words. What needs an account that is not connected is told as something to
connect, what is switched off as switched off, so neither is claimed; and the things to try come only from what works now."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path

from services.agent import kinds
from services.mind import words

logger = logging.getLogger(__name__)
LIST = json.loads(Path(__file__).with_name('can.json').read_bytes())
NEWS = json.loads(Path(__file__).with_name('news.json').read_bytes())       # what is new, newest first: the same words as frontend/news.json
CONNECT = {'read_email': 'Gmail', 'send_email': 'Gmail', 'calendar_read': 'Google Calendar'}
WHY = {'owner_only': 'only the owner of the business can use its mailbox and calendar', 'mode_off': 'switched off in What Kalmex may do',
       'paused': 'Kalmex is paused'}


def _searches() -> bool:
    """Whether a model of theirs can look things up: a key of Google alone, or only a model on their computer, can not, and a company
    whose last word was that the account is empty does not either."""
    from services.ai import selection
    try:
        choice = selection.current('search')
        return choice.model is not None and choice.provider not in (choice.inputs.refused if choice.inputs else ())
    except Exception as exc:  # noqa: BLE001 - not known is not "no": the search itself says why it did not run
        logger.warning('who searches the web was not read (%s)', type(exc).__name__)
        return True


def google_alone(workspace_id: str) -> bool:
    """Whether Google's is the one key here that people expect to search with. Its search stays off for its terms (read again
    27 Dec 2026, in force since 23 Mar 2026: no mixing with other text, no kept or shared links, its suggestions beside it)."""
    from services import web_search
    from services.ai import router
    from services.connections import holds_keys
    try:
        held = router._held_keys(workspace_id)
    except router.KeysUnread:
        return False
    if web_search.google_search_enabled() or any(holds_keys(name, workspace_id=workspace_id) for name in ('TAVILY_API_KEY', 'PERPLEXITY_API_KEY')):
        return False
    return bool(held.get('google')) and not (held.get('openai') or held.get('anthropic'))


GOOGLE_TERMS = 'https://aistudio.google.com/docs/terms'         # read 27 Dec 2026, in force since 23 Mar 2026
_SEARCH = ('search', 'serach', 'seach', 'searh', 'sarch', 'web', 'internet', 'grounding')


def asks_google_search(message: str) -> bool:
    """Whether a short message asks why Google does not search, or whether it can."""
    said = re.findall(r'[a-z]+', (message or '').casefold().replace('\u2019', "'").replace("'", ''))
    return (len(said) <= 12 and 'google' in said and any(w.startswith(_SEARCH) for w in said)
            and bool({'why', 'cant', 'can', 'cannot', 'not', 'doesnt', 'dont', 'isnt', 'wont', 'able', 'does'} & set(said)))


async def _draws(ctx) -> bool:
    """Whether a key of theirs can make a picture, of a company that did not just refuse it. A background job makes none."""
    if ctx.keys is None:
        return False
    from services.ai import health
    from services.mind import pictures
    keys, said = await pictures._keys(ctx), await asyncio.to_thread(health.read, ctx.workspace_id)
    return any(said.get(company) not in health.KINDS.values() for company, _ in keys)


# what a person can add in the middle of a chat, the tool that shows it works, and the ability that says so
ADDED = (('mails', 'search_mail', 'read_email'), ('the calendar', 'get_calendar', 'calendar_read'))
_REFUSED = ('No picture was made: that needs', 'not connected', 'is connected, so nothing is known')


def refused_before(kept: dict) -> bool:
    """Whether something of this chat was refused for a key or an account that was missing then."""
    return any(mark in text for text in (json.dumps(k.get('mind'), ensure_ascii=False, default=str) for k in kept.values()) for mark in _REFUSED)


async def now_line(ctx) -> str:
    """What works at this moment, for the newest message: a model believes the "I can not" it wrote before the key was added
    (19 seconds after the key it refused the picture and called no tool)."""
    from services.brain import abilities
    from services.mind.tools import KIND
    try:
        draws, searches, rows, google = await asyncio.gather(_draws(ctx), asyncio.to_thread(_searches), abilities.build(ctx.workspace_id, ctx.person_id),
                                                             asyncio.to_thread(google_alone, ctx.workspace_id))
    except Exception as exc:  # noqa: BLE001 - the tools say it themselves when they are called
        logger.warning('what works now was not read (%s)', type(exc).__name__)
        return ''
    state = {r['key']: r['status'] for r in rows}
    each = [('pictures', 'create_picture', draws), ('web search', 'web_search', searches),
            *((name, tool, state.get(key) == 'yes') for name, tool, key in ADDED)]
    off = [name for name, tool, _ in each if kinds.off(ctx, KIND[tool])]
    works = ', '.join(f'{name} ({tool})' for name, tool, on in each if on and name not in off)
    still = '' if kinds.off(ctx, KIND['write_draft']) else ' (write_draft still writes one, at once)'
    missing = ', '.join(f'reading and sending mails{still}' if name == 'mails' else name for name, _, on in each if not on and name not in off)
    return ('[What works at this moment, whatever was said earlier in this chat. '
            + (f'Works: {works}. Asked for one of these, call its tool now. ' if works else '') + (f'Not set up: {missing}. ' if missing else '')
            + (f"Switched off in What Kalmex may do: {', '.join(off)}. " if off else '')
            + (f"Asked to search the web, or why Google can not: {words('search.google')}" if google and not searches else '') + ']')


def told(rows, *, searches: bool, draws: bool, own_computer: bool, google: bool = False) -> dict:
    """The list as it holds here. `rows`: the abilities with their state for this person (services/brain/abilities.build)."""
    state = {r['key']: r for r in rows}
    now, connect, off = [], [], []
    for item in LIST['can']:
        needs = item.get('of', '').split()
        row = next((state[k] for k in needs if k in state and state[k]['status'] != 'yes'), {'status': 'yes'})
        if row['status'] == 'needs_connection':
            connect.append({'does': item['does'], 'connect': CONNECT[row['key']]})
        elif row['status'] != 'yes':
            off.append({'does': item['does'], 'why': WHY.get(row.get('reason_code'), 'not available here now')})
        elif 'web_search' in needs and not searches:
            off.append({'does': item['does'], 'why': words('search.google') if google else 'it needs a working key of OpenAI or Anthropic in AI models'})
        elif item['key'] == 'picture' and not draws:
            off.append({'does': item['does'], 'why': 'it needs a working key of OpenAI or Google in AI models'})
        else:
            now.append(item)
    return {'can_do_now': [item['does'] for item in now],
            'sets_it_apart': [*LIST['apart'], LIST['companies'] + (LIST['local'] if own_computer else '')],
            **({'after_connecting_in_Connections': connect} if connect else {}), **({'not_available': off} if off else {}),
            'to_try_now': [item['try'] for item in now if item['try']],
            'can_not_and_only_said_when_asked_for_exactly_that': LIST['cannot']}


async def here(rows, ctx) -> dict:
    from services.ai import local_models
    searches, draws, google = await asyncio.gather(asyncio.to_thread(_searches), _draws(ctx), asyncio.to_thread(google_alone, ctx.workspace_id))
    return told(rows, searches=searches, draws=draws, own_computer=local_models.self_hosted(), google=google)
