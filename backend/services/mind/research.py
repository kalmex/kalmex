"""A report from the public web: the model the person chose looks for itself, reads for itself and writes.

One call with the company's own search and time to think. It is given the request, the place of the business and the day, never the
chat, a mail, a file or a customer: what it looks for goes to that company as it is, and there is no filter of ours in between.
It has no other tool, so a page that tries to give orders has nothing to give them to.

Measured with one request and the same model: our own loop with a small model searching for the
large one saw 12 pages and spent 50 tokens thinking; this call saw 268 pages, thought for 3,660 and named what people really use.
"""
from __future__ import annotations

import json
import math
import re

from services import ai
from services.ai import catalog
from services.usage import prices

PUBLIC = 'Research on the public web'      # the one step of such a job: it needs nothing of the person's own
TASK = """The person asked for the following. Do the research first, the way a good analyst would: as many searches and page reads as
it takes, in several rounds, following up on what you find. Know the field before you judge it: what is really used today, and what
is new. Then write the report they would be glad to have paid for, in Markdown, with its links where the facts stand.

{asked}"""
CLOSE = 'In two or three sentences, for the chat: what does this report conclude for this person, and what stays open? No heading, no list.'
WORDS = (30000, 16000)              # the most it may write, thinking included: the second where the first leaves money for fewer looks than ENOUGH
ENOUGH = 10
WRITTEN = 10000                     # about what it does write
START = 2000                        # tokens that stand before the first look: the task, the instruction and the company's own
# of the business profile: with its name, its field or what it does, every report became a memo about that business
NEAR = ('city', 'country_name', 'currency', 'language')
LOOKS = (3, 40)                     # never fewer, never more


def can(model: str | None) -> bool:
    """Whether this model searches the web itself, in a way Kalmex may use (Google's is switched off, see web_search.py)."""
    entry = catalog.data()['models'].get(model or '') or {}
    return bool(entry.get('server_search')) and 'tokens' in prices.tool(f"{entry.get('provider')}:web_search")


def search(model: str) -> dict:
    """What one search of this model's company takes and brings (usage/prices.json tools)."""
    return prices.tool(f'{catalog.model_info(model).provider}:web_search')


def a_look(model: str) -> float:
    return prices.search_cost(model, 1, kept=True)


def held(model: str, most: int, room: int, start: int = START, *, kept: bool = False) -> float:
    """What the call can cost at most, held in the ledger before it is sent: so many looks, so much room to write, `start` before them."""
    return math.ceil(prices.search_cost(model, most, output=room, start=start, kept=kept) * 1e4) / 1e4


def plan(model: str, usd: float, start: int = START) -> tuple[int, int]:
    """(how often it may look, how much it may write) so that the whole stays inside this money; no look: there is not enough for a report."""
    for room in WORDS:
        most = next((n for n in range(LOOKS[1], LOOKS[0] - 1, -1) if held(model, n, room, start) <= usd), 0)
        if most >= ENOUGH:
            break
    return most, room


def expected(model: str, usd: float = math.inf) -> float:
    """About what a report costs on this model: twenty looks, or as many as this money is enough for, and what it writes."""
    return round(held(model, min(20, plan(model, usd)[0]), WRITTEN, kept=True), 2)


def tool(model: str, most: int, *, live: bool = True) -> dict:
    """The company's own search, as its request names it. `live`: whether it may open pages as they are now (web_search.live says why)."""
    if catalog.model_info(model).provider == 'anthropic':
        return {'anthropic': {'tools': [{'type': 'web_search_20250305', 'name': 'web_search', 'max_uses': most}]}}
    return {'openai': {'tools': [{'type': 'web_search', **({} if live else {'external_web_access': False})}], 'max_tool_calls': most, 'include': ['web_search_call.action.sources']}}


def who(business: dict, day: str) -> str:
    near = {k: business[k] for k in NEAR if business.get(k)}
    return f'Today is {day}. Who asked, for places, prices and examples: {json.dumps(near, ensure_ascii=False)}'


def title(text: str) -> str:
    """The report's own heading, where it begins with one."""
    first = text.lstrip().partition('\n')[0]
    return first.lstrip('#').strip(' *')[:200] if first.startswith('# ') else ''


def keeps(model: str) -> dict:
    """What a request with a search asks for beside it: the cache, where the model reads everything again with each look."""
    return {'cache': bool(search(model).get('reads_again'))}


def request(model: str, effort: str | None, business: dict, day: str, asked: str, most: int, room: int = WORDS[0], *, live: bool = False) -> ai.Request:
    return ai.Request(model=model, effort=effort, max_output_tokens=room, provider_options=tool(model, most, live=live), system=who(business, day),
                      messages=[ai.Message.user(TASK.format(asked=asked))], **keeps(model))


def fee(response) -> float:
    """What the company takes for the searches of this answer, beside its tokens."""
    told = (getattr(getattr(response, 'usage', None), 'raw', None) or {}).get('server_tool_use') or {}
    return prices.tool_cost(f'{response.provider}:web_search', told.get('web_search_requests', looked(response)))


def clean(text: str) -> str:
    """The report with the pages' own addresses, without the tag OpenAI adds to a link it cites."""
    from services.web_search import _untagged
    return re.sub(r'(?<=\]\()https?://[^\s)]+', lambda m: _untagged(m[0]), text)


def _native(response) -> list:
    from services.ai.sealed import open_tree
    native = response.message.native
    data = open_tree(native.data) if native is not None else []
    return [x for x in (data if isinstance(data, list) else data.get('content') or []) if isinstance(x, dict)]


def _calls(response) -> list:
    return [x for x in _native(response) if x.get('type') == 'web_search_call'
            or x.get('type') == 'server_tool_use' and x.get('name') == 'web_search']


def looked(response) -> int:
    return len(_calls(response))


def found(response) -> list[tuple[str, list]]:
    """[(what it searched for, [{url, title}])], where the company names the pages beside its answer."""
    asked = {x.get('id'): str(x['input'].get('query') or '') for x in _calls(response) if isinstance(x.get('input'), dict)}
    return [(asked.get(item.get('tool_use_id'), ''), [{'url': str(x['url']), 'title': str(x.get('title') or '')[:300]} for x in item['content']
                                                      if isinstance(x, dict) and str(x.get('url') or '').startswith(('http://', 'https://'))])
            for item in _native(response) if item.get('type') == 'web_search_tool_result' and isinstance(item.get('content'), list)]


def sources(response) -> list[dict]:
    """The pages the report itself points to, as the company names them: [{url, title}]."""
    from services.web_search import _untagged
    found = {}
    for item in _native(response):
        parts = item.get('content') if item.get('type') == 'message' else [item]
        for part in parts or []:
            for cite in (part.get('annotations') or part.get('citations') or []) if isinstance(part, dict) else []:
                if isinstance(cite, dict) and str(cite.get('url') or '').startswith(('http://', 'https://')):
                    url = _untagged(str(cite['url']))
                    found.setdefault(url, {'url': url, 'title': str(cite.get('title') or '')[:300]})
    return list(found.values())
