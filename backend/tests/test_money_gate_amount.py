"""MONEY-GATE-AFTER-LANDING: the reserved amount is proved by what it does, not by reading its source.

The documented formula (docs/evidence/money-gate-after-landing/DECISIONS.md, fix rounds 2 and 3; the database's
work_call_amount_v2 and work_closing_v2): one call is priced at

    input x rate in + output x rate out + searches x the search fee        (a model call; input is call_input_tokens
                                                                             for a side call, input_tokens otherwise)
    max(credits, 1) x the Tavily price per credit                          (a Tavily search)
    the Perplexity price per request                                       (a Perplexity search)

and a doing call keeps its closing room, the same formula over its `closing`; a side call made after a doing call
carries that call's closing room, held beside it. Rates are the catalogue's per-million prices in force today at the
call's own input size (the long-prompt tier), times the provider's cache-write multiplier when the request carries a
cache mark, per token; a model the catalogue does not price takes prices.json's unpriced rates. Every count is the
plan's own: the body's bound (after a measured call: the measured input, the answer in its billed unit and what was
added), the wire output cap, the search uses, the pictures and pages at the routing data's sizes, the model's window.
The database stores each amount at its own precision, rounded up (fix round 3).

The plans are built from the data, never listed by hand (fix round 3, check 3 H1):
  - work calls: one per provider and model family the business's model setting can choose for work
    (services/ai/selection.candidates of the work kind), each family's model at its long-prompt tier when it has one,
    and the lead family in every work mode of the routing data, every cache lifetime of the catalogue and every call
    kind;
  - side calls: every priced path (services/usage/meter.PRICED) of every provider prices.json and the settings name,
    on one model per family the settings can choose for searches and pictures; every search API at every depth
    prices.json prices; every server tool prices.json prices on its provider; every search mode of the routing data;
    pictures, documents and files by reference in each provider's wire shape; a model the catalogue does not price and
    a call with no output cap on each provider;
  - each plan runs twice: on an empty context and after a doing call answered at its full bound, so the measured
    history of a work call and the closing room a side call carries are payload numbers the walks change;
  - the reservation's code is run with every plan while its branches are recorded: a branch no plan reaches fails.

Proofs, all offline (the database's half is db/tests/test_money_gate_amount_db.py):
  1. Golden: for every plan in both contexts, the whole payload that metered.call and WorkSpend.reserve hand to the
     open equals the payload computed here by hand from the data files.
  2. The walks: every number of every data file the reservation may depend on and every input of every plan is changed
     alone, and the payloads and the amount must equal the hand computation again. A number from code anywhere on the
     path (a multiplier, a floor, a cap, a rounding, a constant, a shift) breaks one of these equalities.
"""
from __future__ import annotations

from tests import request_model_fixture
from tests.work_items import WORK_MODELS  # noqa: E402,F401

import ast
import asyncio
import base64
import copy
import dis
import json
import sys
from datetime import date
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

SERVICES = Path(__file__).resolve().parents[1] / 'services'
FILES = {'prices': SERVICES / 'usage' / 'prices.json', 'catalogue': SERVICES / 'ai' / 'models.json',
         'estimate': SERVICES / 'brain' / 'estimate.json', 'routing': SERVICES / 'brain' / 'data' / 'models.json'}
# estimate.json sections that are the money tests' own lists (the inputs list, its SQL and code notes), not data the
# reservation reads
FACTORS = (0.37, 2.9)          # each number is walked below and above its value: a floor and a cap both break
CONTEXTS = ('empty', 'after')  # each plan on an empty context and after a doing call answered at its full bound
UNPRICED = 'unpriced-model-9'  # a model id no catalogue holds, of no provider's id prefix
PICTURE_DATA = 'iVBORw0KGgo='


def _load() -> dict:
    return {name: json.loads(path.read_text(encoding='utf-8')) for name, path in FILES.items()}


# ---- the wire shapes of each kind of call (the test's own knowledge of the providers' APIs)

# the request body each priced path of a provider takes; a priced path whose shape is not here fails the plan builder
# (a new kind of call gets its shape here, and its hand computation below)
DIALECTS = {'/v1/messages': 'messages', '/v1/chat/completions': 'chat', '/chat/completions': 'chat',
            '/v1/responses': 'responses', ':generateContent': 'google', ':streamGenerateContent': 'google',
            '/v1/embeddings': 'embed', ':embedContent': 'embed_google', ':batchEmbedContents': 'embed_google',
            '/search': 'search_api'}
CHAT_DIALECTS = ('messages', 'chat', 'responses', 'google')
OTHER_PATHS = {'/v1/images': '/v1/images/generations', '/v1/audio': '/v1/audio/speech', '/fal-ai/': '/fal-ai/flux/dev'}
# the server tool each prices.json tool is, in its provider's wire shape (a tool prices.json prices that is not here
# fails the plan builder)
SERVER_TOOLS = {'anthropic:web_search': {'type': 'web_search_20250305', 'name': 'web_search'},
                'anthropic:code_execution': {'type': 'code_execution_20250522', 'name': 'code_execution'},
                'openai:web_search': {'type': 'web_search'},
                'google:search_grounding': {'google_search': {}}}
TOOL_DIALECT = {'anthropic': 'messages', 'openai': 'responses', 'google': 'google'}


def _hosts() -> dict:
    from services.usage import meter
    out = {}
    for host, provider in meter.PROVIDER_HOSTS.items():
        out.setdefault(provider, host)
    return out


def _url(provider: str, path: str, model: str) -> str:
    host = _hosts()[provider]
    if path.startswith(':'):
        return f'https://{host}/v1beta/models/{model}{path}'
    return f'https://{host}{OTHER_PATHS.get(path, path)}'


def _pdf(pages: int) -> str:
    return base64.b64encode(b'%PDF-1.4 ' + b'/Type /Page ' * pages).decode()


def _parts(dialect: str, p: dict) -> tuple[list, list]:
    """(the picture, document and reference parts of a plan in its wire shape, the same parts as the reservation reads
    them with their data taken out)."""
    pictures, pages, refs = p.get('pictures', 0), p.get('pages', 0), p.get('reference', 0)
    pdf = _pdf(pages)
    if dialect == 'messages':
        picture = {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png', 'data': PICTURE_DATA}}
        document = {'type': 'document', 'source': {'type': 'base64', 'media_type': 'application/pdf', 'data': pdf}}
        reference = {'type': 'document', 'source': {'type': 'file', 'file_id': 'file_1'}}
        bare = ({'type': 'image'}, {'type': 'document'}, {'type': 'document'})
    elif dialect == 'chat':
        picture = {'type': 'image_url', 'image_url': {'url': f'data:image/png;base64,{PICTURE_DATA}'}}
        document = {'type': 'file', 'file': {'filename': 'a.pdf', 'file_data': f'data:application/pdf;base64,{pdf}'}}
        reference = {'type': 'file', 'file': {'file_id': 'file-1'}}
        bare = ({'type': 'image_url'}, {'type': 'file'}, {'type': 'file'})
    elif dialect == 'responses':
        picture = {'type': 'input_image', 'image_url': f'data:image/png;base64,{PICTURE_DATA}'}
        document = {'type': 'input_file', 'filename': 'a.pdf', 'file_data': f'data:application/pdf;base64,{pdf}'}
        reference = {'type': 'input_file', 'file_id': 'file-1'}
        bare = ({'type': 'input_image'}, {'type': 'input_file'}, {'type': 'input_file'})
    elif dialect == 'google':
        picture = {'inline_data': {'mime_type': 'image/png', 'data': PICTURE_DATA}}
        document = {'inlineData': {'mimeType': 'application/pdf', 'data': pdf}}
        reference = {'file_data': {'mime_type': 'application/pdf', 'file_uri': 'https://files.test/1'}}
        bare = ({}, {}, {'type': ''})
    else:
        return [], []
    sent = [picture] * pictures + ([document] if pages else []) + [reference] * refs
    read = [bare[0]] * pictures + ([bare[1]] if pages else []) + [bare[2]] * refs
    return sent, read


def _side_body(p: dict, D: dict) -> tuple[str, dict, dict]:
    """(url, the body sent, the body with every picture and document taken out)."""
    dialect, model = p['dialect'], p.get('model', '')
    url = _url(p['provider'], p['path'], model)
    text = 'Read these. ' * p.get('words', 0)
    if dialect == 'search_api':
        body = {'query': 'road works tenders'}
        if p['depth']:
            body['search_depth'] = p['depth']
        return url, body, body
    if dialect not in CHAT_DIALECTS + ('embed', 'embed_google'):
        body = {'text': text or 'hello'}
        return url, body, body
    if dialect == 'embed':
        body = {'model': model, 'input': text}
        return url, body, body
    if dialect == 'embed_google':
        body = {'content': {'parts': [{'text': text}]}}
        if p['path'] == ':batchEmbedContents':
            body = {'requests': [body]}
        return url, body, body
    sent, read = _parts(dialect, p)
    cap, cache = p.get('max_output', 0), p.get('cache', '')
    if dialect == 'messages':
        block = {'type': 'text', 'text': text}
        if cache:
            block['cache_control'] = {'type': 'ephemeral', **({'ttl': '1h'} if cache == 'long' else {})}
        plain = not sent and not cache
        body = {'model': model, **({'max_tokens': cap} if cap else {})}
        body['messages'] = [{'role': 'user', 'content': text if plain else [block, *sent]}]
        stripped = {**body, 'messages': [{'role': 'user', 'content': text if plain else [block, *read]}]}
    elif dialect == 'chat':
        key = 'max_tokens' if p['provider'] == 'perplexity' else 'max_completion_tokens'
        body = {'model': model, **({key: cap} if cap else {})}
        block = {'type': 'text', 'text': text}
        if cache:
            block['cache_control'] = {'type': 'ephemeral', **({'ttl': '1h'} if cache == 'long' else {})}
        listed = bool(sent or cache)
        body['messages'] = [{'role': 'user', 'content': [block, *sent] if listed else text}]
        stripped = {**body, 'messages': [{'role': 'user', 'content': [block, *read] if listed else text}]}
    elif dialect == 'responses':
        block = {'type': 'input_text', 'text': text}
        body = {'model': model, 'input': [{'role': 'user', 'content': [block, *sent]}],
                **({'max_output_tokens': cap} if cap else {})}
        stripped = {**body, 'input': [{'role': 'user', 'content': [block, *read]}]}
        if cache:
            options = {'mode': 'implicit', **({'ttl': '12h'} if cache == 'long' else {})}
            body['prompt_cache_options'] = stripped['prompt_cache_options'] = options
    else:
        body = {'contents': [{'role': 'user', 'parts': [{'text': text}, *sent]}],
                **({'generationConfig': {'maxOutputTokens': cap}} if cap else {})}
        stripped = {**body, 'contents': [{'role': 'user', 'parts': [{'text': text}, *read]}]}
    tools = []
    if 'searches' in p:
        tool = dict(SERVER_TOOLS[f'{p["provider"]}:web_search'])
        if p['searches']:
            tool['max_uses'] = p['searches']
        tools.append(tool)
    if p.get('server'):
        tools.append(dict(SERVER_TOOLS[p['server']]))
    if p.get('odd_tools'):
        tools.append('not an object')         # a tools list with an entry that is not an object: not a tool
    if tools:
        body['tools'] = stripped['tools'] = tools
    return url, body, stripped


# ---- the plans, built from the data

def _unknown(provider: str, D: dict) -> str:
    """A model id the catalogue does not hold, with the provider's own id prefix (any provider's when it has none)."""
    prefixes = (D['catalogue']['providers'].get(provider) or {}).get('id_prefixes') or ['']
    return f'{prefixes[0]}{UNPRICED}'


def _selectable(kinds) -> list[str]:
    """The models the business's model setting may choose for these kinds of work: its allowed values, read where the
    setting reads them (services/ai/selection.candidates)."""
    from services.ai import selection
    out = []
    for kind in kinds:
        out += [m for m in selection.candidates(kind) if m not in out]
    return out


def _price_file_providers(D) -> list[str]:
    """Every provider prices.json names: its providers, its tools' providers, its search APIs, its output caps."""
    meter = D['prices']['meter_defaults']
    names = [*D['prices']['providers'], *(k.split(':', 1)[0] for k in D['prices']['tools']), *meter['search_api'],
             *(k for k in meter['output_tokens'] if k != 'other')]
    return list(dict.fromkeys(names))


@lru_cache(maxsize=1)
def plans() -> tuple[dict, dict]:
    """(work plans, side plans), built from the data files, the meter's priced paths and the model setting's allowed
    values. Each is a few inputs; the walk changes each alone."""
    from services.ai import selection
    from services.usage import meter
    D = _load()
    models, routing = D['catalogue']['models'], D['routing']['search']
    work, side = {}, {}
    # work calls: every model the model setting can choose for work (its allowed values, not one per family: fix
    # round 4, check 4 H1), each with its own rates, cache rate, window and tier, and its approved inputs (its own
    # cache-read rate among them) in the first work mode after long
    jobs = _selectable(['jobs'])
    other_mode = next(mode for mode in routing['modes'] if mode != 'long')
    for model in jobs:
        entry = models[model]
        cap = min(4000, int(entry.get('max_output_tokens') or 4000))
        base = {'model': model, 'system': 20, 'words': 10, 'max_output': cap, 'cache': 'short', 'kind': 'doing',
                'work_kind': 'long', 'closing_extra': 272, 'floor': 0, 'pictures': 0, 'tool_choice': 'auto',
                'answered': 1, 'server': ''}
        work[model] = base
        work[f'{model}:pictures'] = {**base, 'pictures': 2}
        tier = entry.get('long_context')
        if tier:                                  # the call at its model's long-prompt tier
            work[f'{model}:tier'] = {**base, 'floor': int(tier['above_input_tokens']) + 1}
        if model != jobs[0]:                      # the lead runs in every mode below
            work[f'{model}:{other_mode}'] = {**base, 'work_kind': other_mode}
    lead = jobs[0]
    for mode in routing['modes']:
        if mode != work[lead]['work_kind']:
            work[f'{lead}:{mode}'] = {**work[lead], 'work_kind': mode}
    lifetimes = {life for p in D['catalogue']['providers'].values() for life in (p.get('cache_write_multiplier') or {})}
    for life in sorted(lifetimes | {''}):
        if life != work[lead]['cache']:
            work[f'{lead}:cache-{life or "none"}'] = {**work[lead], 'cache': life}
    work[f'{lead}:closing'] = {**work[lead], 'kind': 'closing', 'closing_extra': 0}
    work[f'{lead}:tool-choice'] = {**work[lead], 'tool_choice': 'none', 'answered': 0}
    for tool in D['prices']['tools']:
        if tool.split(':', 1)[0] == models[lead]['provider']:
            work[f'{lead}:{tool}'] = {**work[lead], 'server': tool}
    for provider in dict.fromkeys(models[m]['provider'] for m in jobs):
        unknown = _unknown(provider, D)
        work[f'{provider}:unpriced'] = {**work[lead], 'model': unknown}
        work[f'{provider}:unpriced-pictures'] = {**work[lead], 'model': unknown, 'pictures': 1}
    # side calls: every priced path of every provider prices.json and the settings name
    choosable = _selectable(request_model_fixture.INSIDE_WORK)
    providers = list(dict.fromkeys([*_price_file_providers(D), *(models[m]['provider'] for m in choosable)]))
    for provider in providers:
        paths = meter.PRICED.get(provider)
        assert paths, f'prices.json or the model setting names {provider}, which the meter does not price'
        own = [m for m in choosable if models[m]['provider'] == provider]
        unknown = _unknown(provider, D)
        first = own[0] if own else unknown
        for path in paths:
            dialect = DIALECTS.get(path, 'other')     # any other path: a paid call that is not a model call
            name = f'{provider}{path}'
            if dialect == 'search_api':
                api = D['prices']['meter_defaults']['search_api'][provider]
                for depth in [*api['credits'], '']:
                    side[f'{name}:{depth or "no-depth"}'] = {'provider': provider, 'path': path, 'dialect': dialect,
                                                             'depth': depth, 'work_kind': 'long'}
                continue
            plain = {'provider': provider, 'path': path, 'dialect': dialect, 'model': first, 'words': 40,
                     'max_output': 900, 'cache': '', 'work_kind': 'long'}
            if dialect not in CHAT_DIALECTS:
                side[name] = {k: v for k, v in plain.items() if k not in ('max_output', 'cache')}
                continue
            if path != paths[0] and dialect == DIALECTS.get(paths[0]):
                side[name] = plain                # the same shape on another path (a stream)
                continue
            for model in own or [unknown]:       # every model the setting can choose: its rates, its cache rate and
                side[f'{name}:{model}'] = {**plain, 'model': model}            # its own output cap
                if model in models:
                    side[f'{name}:{model}:cached-no-cap'] = {**plain, 'model': model, 'cache': 'long', 'max_output': 0}
            side[f'{name}:unpriced'] = {**plain, 'model': UNPRICED}
            side[f'{name}:unknown'] = {**plain, 'model': unknown}
            side[f'{name}:no-cap'] = {**plain, 'max_output': 0}
            side[f'{name}:unknown-no-cap'] = {**plain, 'model': unknown, 'max_output': 0}
            side[f'{name}:cached'] = {**plain, 'cache': 'long'}
            side[f'{name}:cached-short'] = {**plain, 'cache': 'short'}
            side[f'{name}:unseen'] = {**plain, 'words': 5, 'cache': 'short', 'pictures': 2, 'pages': 3}
            side[f'{name}:reference'] = {**plain, 'words': 5, 'reference': 1}
            side[f'{name}:unseen-unknown'] = {**plain, 'model': unknown, 'words': 5, 'pictures': 1}
            side[f'{name}:odd-tools'] = {**plain, 'words': 3, 'odd_tools': 1}
            if TOOL_DIALECT.get(provider) == dialect:
                for tool in D['prices']['tools']:
                    if tool.split(':', 1)[0] == provider:
                        side[f'{name}:{tool}'] = {**plain, 'words': 3, 'server': tool}
    # the searches the model setting can choose, and every search mode of the routing data
    for model in _selectable(['search']):
        provider = models[model]['provider']
        path = meter.PRICED[provider][0]
        side[f'search:{model}'] = {'provider': provider, 'path': path, 'dialect': DIALECTS[path], 'model': model,
                                   'words': 3, 'max_output': 1024, 'cache': '', 'searches': 2, 'work_kind': 'long'}
    first_search = next(k for k in side if k.startswith('search:'))
    side['search:unnamed'] = {**side[first_search], 'searches': 0}
    for mode, row in routing['modes'].items():
        model = routing['model'] if mode == 'long' else routing['short_model']
        provider = models[model]['provider']
        path = meter.PRICED[provider][0]
        side[f'search:{mode}'] = {'provider': provider, 'path': path, 'dialect': DIALECTS[path], 'model': model,
                                  'words': 3, 'max_output': routing['max_output'], 'cache': '',
                                  'searches': row['max_uses'], 'work_kind': mode}
        if mode != 'long':                    # one search more than its route allows: refused
            side[f'search:{mode}:over'] = {**side[f'search:{mode}'], 'searches': row['max_uses'] + 1}
    return work, side


def __getattr__(name):
    # WORK_PLANS and SIDE_PLANS are built on first use (the catalogue and the model setting are read then)
    if name in ('WORK_PLANS', 'SIDE_PLANS'):
        return plans()[0 if name == 'WORK_PLANS' else 1]
    raise AttributeError(name)


def lead_plan() -> dict:
    """The doing call a plan runs after (its 'after' context): the first work family's own call."""
    work, _side = plans()
    return next(iter(work.values()))


def _work_request(p: dict, after: bool = False):
    """The request of a work plan; after: the next round of the same conversation (the first call's messages, its
    answer with one tool call and the tool's result)."""
    from services.ai import Image, Message, Request, Text, Tool, ToolCall, ToolResult
    cache = p['cache']
    pictures = tuple(Image(PICTURE_DATA, 'image/png') for _ in range(p.get('pictures', 0)))
    messages = [Message.user('Research breakfast places in Tel Aviv. ' * p['words'], *pictures)]
    if after and p.get('answered', 1):
        messages += [Message('assistant', (Text('Reading the first place. ' * 8),
                                           ToolCall('t1', 'browse_page', {'url': 'https://x.test'}))),
                     Message('user', (ToolResult('t1', 'browse_page', 'Breakfast menu. ' * 20),))]
    elif after:
        messages += [Message.user('And the second place? ' * 6)]
    options = {}
    if p.get('server'):
        options = {p['server'].split(':', 1)[0]: {'tools': [dict(SERVER_TOOLS[p['server']])]}}
    return Request(model=p['model'], system='You are a careful researcher. ' * p['system'], messages=messages,
                   tools=[Tool('browse_page', 'Read a web page.', {'type': 'object', 'properties': {
                       'url': {'type': 'string'}}})],
                   max_output_tokens=p['max_output'] or None, tool_choice=p.get('tool_choice', 'auto'), cache=bool(cache),
                   cache_ttl=cache or 'short', stable_cache_ttl=cache or None, provider_options=options)


# ---- the hand computation, from the data files only

def _bound(value) -> int:
    from services.ai.client import _encode
    from services.usage.meter import token_bound
    return token_bound(value if isinstance(value, bytes) else _encode(value))


def _provider_of(D: dict, model: str) -> str | None:
    entry = D['catalogue']['models'].get(model)
    if entry:
        return entry['provider']
    return next((name for name, c in D['catalogue']['providers'].items()
                 if any(model.startswith(x) for x in c.get('id_prefixes') or ())), None)


def _per_million(D: dict, model: str, tokens: int) -> dict | None:
    """The catalogue's per-million prices of a model in force today at this input size; None: not priced. A model of
    a provider marked free (the owner's own computer) costs nothing."""
    entry = D['catalogue']['models'].get(model)
    if entry is None and D['catalogue']['providers'].get(_provider_of(D, model) or '', {}).get('free'):
        return {'input': 0.0, 'output': 0.0, 'cache_read': 0.0}
    if not entry or not entry.get('prices'):
        return None
    current = dict(entry['prices'])
    for change in entry.get('price_changes', ()):
        if date.today() >= date.fromisoformat(change['from']):
            current.update({k: v for k, v in change.items() if k != 'from'})
    tier = entry.get('long_context')
    if tier and tokens > tier['above_input_tokens']:
        current.update({k: v for k, v in tier.items() if k != 'above_input_tokens'})
    return current


def _rates(D: dict, provider: str, model: str, tokens: int, cache: str) -> dict:
    price = _per_million(D, model, tokens) or D['prices']['meter_defaults']['unpriced_model_per_million']
    providers = D['catalogue']['providers']
    mult = 1.0
    if cache:
        if provider in providers:
            mult = float((providers[provider].get('cache_write_multiplier') or {}).get(cache, 1.0))
        else:
            mult = max(float((p.get('cache_write_multiplier') or {}).get(cache, 1.0)) for p in providers.values())
    return {'in': price['input'] * max(1.0, mult) / 1e6, 'out': price['output'] / 1e6}


def _marks(body: dict, D: dict) -> str:
    """The cache lifetime a request asks for: a mark anywhere in it (Anthropic's cache_control, OpenAI's
    prompt_cache_options or prompt_cache_breakpoint) whose lifetime is no provider's short one is long, any other short."""
    marks = []

    def walk(v):
        if isinstance(v, dict):
            for key in ('cache_control', 'prompt_cache_options', 'prompt_cache_breakpoint'):
                if isinstance(v.get(key), dict):
                    marks.append(v[key])
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(body)
    shorts = {(p.get('cache_ttl') or {}).get('short') for p in D['catalogue']['providers'].values()}
    if any(m.get('ttl') and m['ttl'] not in shorts for m in marks):
        return 'long'
    return 'short' if marks else ''


def _route(D: dict, kind: str) -> dict:
    row = D['routing']['search']
    return {'model': row['model'] if kind == 'long' else row['short_model'], 'max_output': row['max_output'],
            **row['modes'][kind]}


def _search_bound(D: dict, model: str, uses: int, output: int, cache: str = '', opening: int = 0) -> dict:
    row = D['catalogue']['models'][model]
    if row['provider'] == 'openai':
        # S10.33: the page's 128k search window plus the request's own text (at least the floor), per step, one step
        # more than the searches; the price step is read on one step, not on the sum
        sr = D['routing']['search']
        step = min(int(row['context_tokens']),
                   max(opening, int(sr['openai_request_floor_tokens'])) + int(sr['openai_search_context_tokens']))
        return {'kind': 'tool', 'call_input_tokens': step * (uses + 1), 'max_output': output * (1 + uses),
                'max_searches': uses, 'call_rates': _rates(D, row['provider'], model, step, cache)}
    bound = int(row['context_tokens']) * uses + opening
    return {'kind': 'tool', 'call_input_tokens': bound, 'max_output': output * (1 + uses), 'max_searches': uses,
            'call_rates': _rates(D, row['provider'], model, bound, cache)}


def _inputs(D: dict, model: str, search_model: str, kind: str) -> dict:
    """The price inputs a think or quick work sends with each call (the approved inputs of a long work)."""
    est = D['estimate']
    # the card check is priced on the fixed check model when it is of the job model's own provider, else on the job model
    # itself (ANY-PROVIDER, S10.33: nothing of a business with only an OpenAI or Google key is priced on Anthropic)
    from services.ai import catalog as _catalog
    check_model = est['check_model'] if _catalog.provider_for(est['check_model']) == _catalog.provider_for(model) else model
    do, check, search = (_per_million(D, name, 0) for name in (model, check_model, search_model))
    rates = {'in': do['input'] / 1e6, 'out': do['output'] / 1e6, 'cr': do.get('cache_read', do['input']) / 1e6,
             'cw': do['input'] * float(est['cache_write_multiplier']) / 1e6, 'check_in': check['input'] / 1e6,
             'check_out': check['output'] / 1e6, 'search_in': search['input'] / 1e6,
             'search_out': search['output'] / 1e6}
    route = _route(D, kind)
    opening = 0 if kind == 'long' else route['max_added_per_call']
    # a short work's searches run on its own search model (core-dev a482868f): its bound is that model's window
    bounded = route['model'] if kind == 'long' else search_model or route['model']
    return {'model': model, 'provisional': bool(est.get('provisional', False)),
            'tokens': {**est['tokens'], 'max_added_per_call': route['max_added_per_call']}, 'band': dict(est['band']),
            'auto_start_margin': float(est['auto_start_margin']), 'rates': rates,
            'fees': {'search': float(D['prices']['tools']['anthropic:web_search']['per_call'])},
            'search_price_known': True,       # S18.334: the table has the price of every search model in it
            'search_bound': _search_bound(D, bounded, route['max_uses'], route['max_output'], opening=opening)}


def _cap(D: dict) -> float:
    return float(D['prices']['meter_defaults']['month_cap_usd']['default'])


def _digest(value) -> str:
    from services.ai.client import _encode
    return sha256(_encode(value)).hexdigest()


def _measured_input(provider: str, first: dict, body: dict, measured: dict, D: dict) -> int | None:
    """The input of a call after a measured one (estimate.Context's unit): the measured input, the measured call's
    answer sent back (its bound, at most its billed output and the framing allowance) and the bound of what was added
    with the tool choice; None: not the same conversation (another provider, other settings, earlier messages changed,
    or a body with no message list), so the call keeps its full bound."""
    old, new = first.get('messages'), body.get('messages')
    if not isinstance(new, list) or not isinstance(old, list):
        return None

    def settings(b):
        return _digest([provider, {k: v for k, v in b.items() if k not in ('messages', 'max_tokens', 'tool_choice')}])
    if settings(first) != settings(body) or [_digest(m) for m in new[:len(old)]] != [_digest(m) for m in old]:
        return None
    added, answer = new[len(old):], 0
    if added and added[0].get('role') == 'assistant':
        answer = min(_bound(added[0]), int(measured['max_output']) + int(D['estimate']['answer_framing']))
        added = added[1:]
    rest = {'messages': added, **({'tool_choice': body['tool_choice']} if 'tool_choice' in body else {})}
    return int(measured['input_tokens']) + answer + _bound(rest)


PICTURE_BLOCKS = ('image', 'input_image', 'image_url')
INLINE = ('inlineData', 'inline_data')


def _without_pictures(value):
    """A work call's body with every picture's data taken out (its block keeps only its type)."""
    if isinstance(value, list):
        return [_without_pictures(v) for v in value]
    if not isinstance(value, dict):
        return value
    if value.get('type') in PICTURE_BLOCKS:
        return {'type': value['type']}
    return {k: _without_pictures(v) for k, v in value.items() if k not in INLINE}


def _output_limit(D: dict, p: dict) -> int:
    if p.get('max_output'):
        return int(p['max_output'])
    entry = D['catalogue']['models'].get(p.get('model', '')) or {}
    if entry.get('max_output_tokens'):
        return int(entry['max_output_tokens'])
    given = D['prices']['meter_defaults']['output_tokens']
    return int(given.get(p['provider'], given['other']))


def amount(call: dict, D: dict, fee: float | None = None) -> float:
    """The documented formula of one call (the database's work_call_amount_v2, before it is stored)."""
    meter = D['prices']['meter_defaults']['search_api']
    if call.get('api_search_provider') == 'tavily':
        return max(int(call['api_searches']), 1) * float(meter['tavily']['per_credit'])
    if call.get('api_search_provider') == 'perplexity':
        return float(meter['perplexity']['per_credit'])
    fee = float(D['prices']['tools']['anthropic:web_search']['per_call']) if fee is None else fee
    tokens = call['call_input_tokens'] if call['kind'] == 'tool' else call['input_tokens']
    return (max(tokens, 0) * call['call_rates']['in'] + max(call['max_output'], 0) * call['call_rates']['out']
            + max(call.get('max_searches') or 0, 0) * fee)


def held(call: dict, D: dict) -> float:
    """The call and its closing room: what the gate holds against the approval."""
    room = call.get('closing')
    return amount(call, D) + (amount(room, D) if isinstance(room, dict) and call['kind'] != 'closing' else 0.0)


# ---- what the code hands the open

class _Open:
    """WorkDb's open and close, granted; the call each open is handed is kept."""
    ws = 'ws-1'

    def __init__(self):
        self.sent: list[dict] = []

    def rpc(self, fn, **params):
        if fn == 'kalmex_work_reserve_v2':
            self.sent.append(params['p_call'])
            return {'reservation_id': 'res', 'amount_usd': 0.5, 'h_now': 0, 'estimate_usd': 0.5,
                    'input_estimate_usd': 0.1, 'ledger': {'outcome': 'reserved', 'cap': 150, 'spent': 0}}
        return {'cost_usd': 0.01}


_LOOP: list = []


def _run(coroutine):
    """One event loop for every plan of a walk (a new loop per call is most of a walk's time on Windows)."""
    if not _LOOP or _LOOP[0].is_closed():
        import atexit
        _LOOP[:] = [asyncio.new_event_loop()]
        atexit.register(_LOOP[0].close)
    return _LOOP[0].run_until_complete(coroutine)


# ---- comparing

def _same(got, want, where='') -> list[str]:
    """Every difference between two payloads: keys, counts exactly, money and rates to 12 significant digits."""
    if isinstance(want, dict) and isinstance(got, dict):
        out = [f'{where}.{k}: {"missing" if k not in got else "extra"}' for k in sorted(set(got) ^ set(want), key=str)]
        for k in sorted(set(got) & set(want), key=str):
            out += _same(got[k], want[k], f'{where}.{k}')
        return out
    if isinstance(want, bool) or isinstance(got, bool) or not isinstance(want, (int, float)):
        return [] if got == want else [f'{where}: {got!r} != {want!r}']
    if isinstance(want, int) and isinstance(got, int):
        return [] if got == want else [f'{where}: {got} != {want}']
    return [] if got == pytest.approx(want, rel=1e-12, abs=1e-18) else [f'{where}: {got!r} != {want!r}']


def _check(name: str, got: dict | None, want: dict | None, D: dict) -> list[str]:
    if got is None or want is None:
        return [] if got is want else [f'{name}: sent {got is not None}, by hand {want is not None}']
    out = [f'{name}{d}' for d in _same(got, want)]
    a, b = held(got, D), held(want, D)
    if a != pytest.approx(b, rel=1e-12, abs=1e-15):
        out.append(f'{name}: amount {a!r} != {b!r}')
    return out


def _keys(only=None) -> list[str]:
    work, side = plans()
    keys = [f'work:{n}@{c}' for n in work for c in CONTEXTS] + [f'side:{n}@{c}' for n in side for c in CONTEXTS]
    return keys if only is None else [k for k in keys if k in only]


def _clear_caches() -> None:
    for name, module in list(sys.modules.items()):
        if name.startswith('services'):
            for value in list(vars(module).values()):
                if callable(getattr(value, 'cache_clear', None)):
                    value.cache_clear()


def _point_at(m, tmp: Path, D: dict, changed: str | None) -> None:
    """The loaders read the data files from `tmp` (a copy, one of them changed), caches cleared."""
    from services.ai import catalog
    from services.brain import estimate
    from services.usage import prices
    paths = {}
    for name, path in FILES.items():
        if name == changed:
            path = tmp / f'{name}.json'
            path.write_text(json.dumps(D[name]), encoding='utf-8')
        paths[name] = path
    m.setattr(prices, 'PATH', paths['prices'])
    m.setattr(estimate, 'PRICES', paths['prices'])
    m.setattr(catalog, 'PATH', paths['catalogue'])
    m.setattr(estimate, 'ESTIMATE', paths['estimate'])
    m.setattr(estimate, 'WORK_TABLE', paths['routing'])
    _clear_caches()


# ---- the numbers the reservation may depend on, read from the data files and the plans

def _leaves(value, path=()):
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        yield path
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _leaves(v, (*path, k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _leaves(v, (*path, i))


def _plan_models() -> set[str]:
    D = _load()
    est, row = D['estimate'], D['routing']['search']
    work, side = plans()
    return ({p['model'] for p in [*work.values(), *side.values()] if 'model' in p}
            | {est['check_model'], row['model'], row['short_model']})


def _involves(key: str) -> set[str]:
    """The catalogue models one plan's hand computation reads: its model, the lead's when it runs after it, the check
    and search models of the inputs a think or quick work sends."""
    side, rest = key.split(':', 1)
    name, context = rest.rsplit('@', 1)
    work, sides = plans()
    p = (work if side == 'work' else sides)[name]
    D = _load()
    out = {p.get('model', '')}
    if context == 'after' and side == 'side':
        out.add(lead_plan()['model'])
    if p['work_kind'] != 'long':
        out |= {D['estimate']['check_model'], D['routing']['search']['model'], D['routing']['search']['short_model'],
                lead_plan()['model']}
    if 'searches' in p or p.get('server'):
        out |= {D['routing']['search']['model'], D['routing']['search']['short_model']}
    return out


def data_numbers() -> list[tuple[str, tuple]]:
    """Every number of the four data files, but the catalogue entries of models no plan names (the plans' models,
    the check model and the search models: no reservation here reads another entry) and the money tests' own lists."""
    D, models = _load(), _plan_models()
    out = []
    for name, data in D.items():
        for path in _leaves(data):
            if name == 'catalogue' and path[0] == 'models' and path[1] not in models:
                continue
            out.append((name, path))
    return out


def _changed(value):
    """The values a number is walked to: below and above it (a whole number stays whole, and moves)."""
    if isinstance(value, int):
        return sorted({max(0, round(value * f)) if value else int(10 * f) for f in FACTORS} - {value})
    return [value * f if value else f / 100 for f in FACTORS]


def _set(data, path, value):
    node = data
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value


def _choices(D: dict, plan: dict, key: str) -> list:
    """The other values a plan's input that is not a number can take, from the data: every other model of the same
    provider, cache lifetimes, work kinds, search depths."""
    value = plan[key]
    if key == 'model':
        provider = (D['catalogue']['models'].get(value) or {}).get('provider')
        if provider is None:
            return []
        return [m for m, e in D['catalogue']['models'].items() if e.get('provider') == provider and m != value]
    if key == 'cache':
        return [c for c in ('', 'short', 'long') if c != value]
    if key == 'work_kind':
        return [k for k in D['routing']['search']['modes'] if k != value]
    if key == 'depth':
        api = D['prices']['meter_defaults']['search_api'].get(plan['provider'], {})
        return [d for d in [*api.get('credits', {}), ''] if d != value]
    if key == 'kind':
        return [k for k in ('doing', 'closing') if k != value]
    return []


WALKED = ('model', 'system', 'words', 'max_output', 'cache', 'kind', 'work_kind', 'closing_extra', 'floor', 'pictures',
          'pages', 'reference', 'searches', 'depth')


def plan_inputs() -> list[tuple[str, str, str]]:
    """Every input of every plan (its kind of call and wire shape are what the plan is, not inputs): (work or side,
    plan, input)."""
    work, side = plans()
    return ([('work', n, k) for n, p in work.items() for k in p if k in WALKED]
            + [('side', n, k) for n, p in side.items() for k in p if k in WALKED])


# ---- the branches of the reservation's code, recorded while the plans run

def _statements(filename: str) -> dict[int, int]:
    """Each line of a source file mapped to the first line of the innermost statement holding it."""
    tree = ast.parse(Path(filename).read_text(encoding='utf-8'))
    out: dict[int, int] = {}

    def visit(node):
        if isinstance(node, ast.stmt):
            for line in range(node.lineno, (node.end_lineno or node.lineno) + 1):
                out[line] = node.lineno
        for child in ast.iter_child_nodes(node):
            visit(child)
    visit(tree)
    return out


CONDITIONAL = ('POP_JUMP_IF_FALSE', 'POP_JUMP_IF_TRUE', 'POP_JUMP_IF_NONE', 'POP_JUMP_IF_NOT_NONE')


@lru_cache(maxsize=None)
def _arcs_of(code) -> dict[int, set]:
    """Every branch of a function: for each conditional jump, the statement it is in and each statement it can go to
    (a jump that stays in its own statement, a short circuit inside one condition, is not a branch). {offset: arcs}."""
    stmts = _statements(code.co_filename)
    instructions = list(dis.get_instructions(code))
    lines, last = {}, code.co_firstlineno
    for ins in instructions:
        last = ins.positions.lineno or last
        lines[ins.offset] = last
    following = {a.offset: b.offset for a, b in zip(instructions, instructions[1:])}

    def stmt(offset):
        return stmts.get(lines.get(offset, code.co_firstlineno), lines.get(offset, code.co_firstlineno))
    out = {}
    for ins in instructions:
        if ins.opname in CONDITIONAL:
            src = stmt(ins.offset)
            arcs = {(src, stmt(dst)) for dst in (ins.argval, following.get(ins.offset)) if dst is not None}
            out[ins.offset] = {a for a in arcs if a[0] != a[1]}
    return out


def _arc(code, offset, destination):
    stmts = _statements(code.co_filename)
    line = None
    for ins in dis.get_instructions(code):
        if ins.offset > destination:
            break
        line = ins.positions.lineno or line
    src = next(iter(_arcs_of(code).get(offset) or ()), (None,))[0]
    return src, stmts.get(line, line)


class _Branches:
    """sys.monitoring of the reservation's code: every function of services/ that starts while a root of the
    reservation runs (outside the pauses), and every branch it takes."""

    ROOTS = (('services.brain.spend', 'WorkSpend', 'counts'),
             ('services.brain.spend', 'WorkSpend', 'reserve'))
    # the provider's own body (its keys are inputs by `wire`), the open (the database's half), and the month ledger's
    # own figures (the meter's estimate of any call, in and outside work; pinned in every payload's usage)
    PAUSES = (('services.brain.paid_call', 'PaidCall', 'reserve'),
              ('services.usage.meter', 'Call', 'estimates'), ('services.usage.ledger', None, 'default_cap'))

    def __init__(self):
        self.depth, self.paused = 0, 0
        self.codes: set = set()
        self.taken: set = set()

    def _wrap(self, fn, pause: bool):
        def wrapped(*a, **k):
            if pause:
                self.paused += 1
            else:
                self.depth += 1
            try:
                return fn(*a, **k)
            finally:
                if pause:
                    self.paused -= 1
                else:
                    self.depth -= 1
        return wrapped

    def install(self, m):
        import importlib
        for group, pause in ((self.ROOTS, False), (self.PAUSES, True)):
            for module, holder, name in group:
                owner = importlib.import_module(module)
                owner = getattr(owner, holder) if holder else owner
                m.setattr(owner, name, self._wrap(getattr(owner, name), pause))

    def __enter__(self):
        mon = sys.monitoring
        self.tool = next(i for i in range(6) if mon.get_tool(i) is None)
        mon.use_tool_id(self.tool, 'money-gate-branches')
        root = str(SERVICES)

        def start(code, _offset):
            if not code.co_filename.startswith(root):
                return mon.DISABLE
            if self.depth and not self.paused:
                self.codes.add(code)

        def branch(code, offset, destination):
            if not code.co_filename.startswith(root):
                return mon.DISABLE
            if self.depth and not self.paused:
                self.codes.add(code)
                self.taken.add((code, offset, destination))
        mon.register_callback(self.tool, mon.events.PY_START, start)
        mon.register_callback(self.tool, mon.events.BRANCH, branch)
        mon.set_events(self.tool, mon.events.PY_START | mon.events.BRANCH)
        mon.restart_events()
        return self

    def __exit__(self, *exc):
        mon = sys.monitoring
        mon.set_events(self.tool, 0)
        mon.register_callback(self.tool, mon.events.PY_START, None)
        mon.register_callback(self.tool, mon.events.BRANCH, None)
        mon.free_tool_id(self.tool)

    def arcs(self) -> tuple[set, set]:
        """(every branch of the recorded functions, the branches taken), each as (file, function, the condition's
        text, the text of the statement it goes to), so a branch is named by its code, not by its line number."""
        def name(code, src, dst):
            lines = Path(code.co_filename).read_text(encoding='utf-8').splitlines()
            return (Path(code.co_filename).relative_to(SERVICES).as_posix(), code.co_qualname,
                    lines[src - 1].strip(), lines[dst - 1].strip())
        taken = {name(code, *arc) for arc, code in ((_arc(code, offset, destination), code)
                                                    for code, offset, destination in self.taken
                                                    if _arcs_of(code).get(offset))}
        every = {name(code, src, dst) for code in self.codes for arcs in _arcs_of(code).values() for src, dst in arcs}
        return every, taken


# Branches of the reservation's code no call that reaches the reservation can take, each with why. An entry no longer
# in the code, or one a plan reaches, fails the test (a stale exception list is a hole).
NEVER = {
    ('ai/catalog.py', 'prices', 'if free(model):', "return {'input': 0.0, 'output': 0.0, 'cache_read': 0.0}"):
        "a model of the owner's own computer is sent only through ai/local_models.py: ai.client.prepare refuses it "
        'before any work reservation',
    ('brain/spend.py', 'input_ceiling', 'if searches:', 'return window * searches, True'):
        'both callers pass searches=0 (a work call never declares a server tool; a side call bounds its searches '
        'apart, in search_bound)',
}
# modules a reservation passes through that hold no kind of call: the opaque model-text wrapper, and the zone database
# (the day a price schedule is read on; its branches follow the machine's zone data, not the call)
NOT_RESERVATION = ('ai/sealed.py', 'brain/truth/zones.py')


# ---- the tests

def test_the_plans_are_built_from_the_data():
    """Work plans for every model the model setting can choose for work; a side plan for every priced path of every
    provider prices.json and the setting name, for every model the setting can choose for searches and pictures, every
    search API depth and server tool prices.json prices, every search mode; each in both contexts."""
    from services.ai import selection
    from services.usage import meter
    D = _load()
    work, side = plans()
    models = D['catalogue']['models']
    # every model the setting can choose for work, not one per family (fix round 4, check 4 H1): its own call, its
    # pictures (its window) and its approved inputs (its own cache-read rate) in a work mode other than long
    jobs = _selectable(['jobs'])
    assert set(jobs) == {p['model'] for p in work.values() if p['model'] in models}
    for model in jobs:
        mine = [p for p in work.values() if p['model'] == model]
        assert any(p['work_kind'] == 'long' and not p['pictures'] and not p['server'] for p in mine), model
        assert any(p['pictures'] for p in mine), model
        assert any(p['work_kind'] != 'long' for p in mine), model
    named = {p['provider'] for p in side.values()}
    assert set(_price_file_providers(D)) <= named
    assert {(p['provider'], p['path']) for p in side.values()} >= {
        (provider, path) for provider in named for path in meter.PRICED[provider]}
    # every model the setting can choose for searches and pictures: on each model-call shape of its provider, a plain
    # call (its input and output rates) and a cached call with no output cap (its cache rate and its own cap)
    for model in _selectable(request_model_fixture.INSIDE_WORK):
        provider = models[model]['provider']
        shapes = {DIALECTS.get(path) for path in meter.PRICED[provider]} & set(CHAT_DIALECTS)
        mine = [p for p in side.values() if p.get('model') == model and 'searches' not in p]
        for shape in shapes:
            assert any(p['dialect'] == shape and p['max_output'] and not p['cache'] for p in mine), (model, shape)
            assert any(p['dialect'] == shape and p['cache'] == 'long' and not p['max_output'] for p in mine), (model, shape)
    assert set(_selectable(['search'])) <= {p['model'] for p in side.values() if p.get('searches')}
    assert {p['server'] for p in side.values() if p.get('server')} == set(D['prices']['tools'])
    for provider, api in D['prices']['meter_defaults']['search_api'].items():
        assert {p['depth'] for p in side.values() if p['provider'] == provider and p['dialect'] == 'search_api'} \
            == {*api['credits'], ''}
    assert {p['work_kind'] for p in side.values() if 'searches' in p} == set(D['routing']['search']['modes'])
    assert {p['work_kind'] for p in work.values()} == set(D['routing']['search']['modes'])
    assert len(_keys()) == 2 * (len(work) + len(side))


# The usage shapes a charge prices (fix round 5, check 5 H1): an answer's input is plain, written to the cache at the
# lifetime the call asks for, or read from the cache, and its output may count the thinking apart. Every model's call
# is answered in each shape, in its provider's own wire shape, and charged by the path that charges it.
SHAPES = ('plain', 'write', 'read', 'mixed')
# What a charge path reads from a dialect's wire beyond plain input, cache reads, output and thinking: the work call's
# provider client (services/ai/*_adapter.py usage()) and the side call's meter (services/usage/meter.Call.cost). The
# meter reads no OpenAI cache-write field and no Google tool-use prompt count (DECISIONS.md, fix round 5). A field a
# charge prices that no shape names fails the own-row test (_priced_fields), so this list cannot fall behind the code.
CARRIES = {('work', 'messages'): {'write'}, ('work', 'responses'): {'write'}, ('work', 'google'): {'tool_use'},
           ('side', 'messages'): {'write'}, ('side', 'responses'): {'write'}, ('side', 'google'): {'tool_use'}}


def _split(shape: str, tokens: int, output: int, cache: str, carries: set) -> dict:
    """How an answer billed at the call's bound (`tokens` in, `output` out) is split in one shape: cache writes only at
    the lifetime the call asks for and only on a path that reads them, tool-use prompt tokens only where read."""
    read = tokens * 3 // 5 if shape in ('read', 'mixed') else 0
    write = 0
    if cache and 'write' in carries:
        write = tokens if shape == 'write' else tokens // 5 if shape == 'mixed' else 0
    tool_use = tokens // 10 if shape == 'mixed' and 'tool_use' in carries else 0
    return {'plain': tokens - read - write - tool_use, 'read': read, 'write': write, 'long': cache == 'long',
            'tool_use': tool_use, 'output': output, 'thinking': output // 4 if shape in ('read', 'mixed') else 0}


def _splits(tokens: int, output: int, cache: str, carries: set) -> list[tuple[str, dict]]:
    """Every shape of SHAPES this call can be answered in (a shape the call cannot take, such as a cache write on a
    call that asks for no caching, is the plain one and is answered once)."""
    out, seen = [], set()
    for shape in SHAPES:
        split = _split(shape, tokens, output, cache, carries)
        key = tuple(sorted(split.items()))
        if key not in seen:
            seen.add(key)
            out.append((shape, split))
    return out


def _answer(dialect: str, split: dict) -> dict:
    """The provider's answer to a call, in the provider's wire shape, its usage split as `split` says. Anthropic counts
    plain input apart from cache reads and writes; OpenAI and Google count the whole prompt, the cached part inside it;
    Google counts the thinking and the tool-use prompt apart, the others count the thinking inside the output."""
    s = split
    prompt = s['plain'] + s['read'] + s['write']
    if dialect == 'messages':
        usage = {'input_tokens': s['plain'], 'output_tokens': s['output'],
                 'output_tokens_details': {'thinking_tokens': s['thinking']}}
        if s['read']:
            usage['cache_read_input_tokens'] = s['read']
        if s['write']:
            life = 'ephemeral_1h_input_tokens' if s['long'] else 'ephemeral_5m_input_tokens'
            usage.update({'cache_creation_input_tokens': s['write'], 'cache_creation': {life: s['write']}})
        return {'id': 'msg_1', 'usage': usage}
    if dialect == 'responses':
        details = {'cached_tokens': s['read']}
        if s['write']:
            details['cache_write_tokens'] = s['write']
            if s['long']:
                details['cache_write_tokens_details'] = {'ttl_12h_tokens': s['write']}
        return {'id': 'resp_1', 'usage': {'input_tokens': prompt, 'input_tokens_details': details,
                                          'output_tokens': s['output'],
                                          'output_tokens_details': {'reasoning_tokens': s['thinking']}}}
    if dialect == 'chat':
        return {'id': 'chat_1', 'usage': {'prompt_tokens': prompt, 'prompt_tokens_details': {'cached_tokens': s['read']},
                                          'completion_tokens': s['output'],
                                          'completion_tokens_details': {'reasoning_tokens': s['thinking']}}}
    usage = {'promptTokenCount': prompt, 'candidatesTokenCount': s['output'] - s['thinking'],
             'thoughtsTokenCount': s['thinking'], 'cachedContentTokenCount': s['read']}
    if s['tool_use']:
        usage['toolUsePromptTokenCount'] = s['tool_use']
    return {'responseId': 'g_1', 'usageMetadata': usage, 'candidates': [{'finishReason': 'STOP'}]}


def _usage_of(answer: dict) -> dict:
    return answer.get('usage') or answer.get('usageMetadata') or {}


def _own_row(D: dict, model: str, tokens: int, provider: str, cache: str) -> dict:
    """A model's own price row of the catalogue (looked up by its own id, in force today at this input size), per token:
    input, output and cache read (None when the row names none), and its provider's cache-write multiples (`mult`: of
    the lifetime the call asks for, 1 without caching)."""
    entry = D['catalogue']['models'][model]
    row = dict(entry['prices'])
    for change in entry.get('price_changes', ()):
        if date.today() >= date.fromisoformat(change['from']):
            row.update({k: v for k, v in change.items() if k != 'from'})
    tier = entry.get('long_context')
    if tier and tokens > tier['above_input_tokens']:
        row.update({k: v for k, v in tier.items() if k != 'above_input_tokens'})
    mults = D['catalogue']['providers'][provider].get('cache_write_multiplier') or {}
    return {'in': row['input'] / 1e6, 'out': row['output'] / 1e6,
            'read': row['cache_read'] / 1e6 if 'cache_read' in row else None,
            'mult': float(mults.get(cache, 1.0)) if cache else 1.0,
            'mults': {life: float(mults.get(life, 1.0)) for life in ('short', 'long')}}


def _bill(row: dict, split: dict) -> float:
    """What the provider bills for an answer split as `split`, at the model's own row: plain and tool-use prompt tokens
    at the input rate, cache reads at the row's cache-read rate, cache writes at the input rate times the provider's
    multiple of their lifetime, the whole output (thinking included) at the output rate."""
    write = row['in'] * row['mults']['long' if split['long'] else 'short']
    return ((split['plain'] + split['tool_use']) * row['in'] + split['read'] * (row['read'] or 0.0)
            + split['write'] * write + split['output'] * row['out'])


def _charge_wrong(label: str, charged, row: dict, split: dict, reserved: float) -> list[str]:
    if row['read'] is None:
        return [f'{label}: its own price row names no cache-read rate']
    bill = _bill(row, split)
    if charged is None or charged != pytest.approx(bill, rel=1e-12) or charged > reserved * (1 + 1e-12):
        return [f'{label}: charged {charged!r}, its own row {bill!r}, reserved {reserved!r}']
    return []


def _fields(usage, path=()) -> set[tuple]:
    """The usage fields an answer names with a number above zero, each as its path of keys."""
    out = set()
    for key, value in (usage or {}).items():
        if isinstance(value, dict):
            out |= _fields(value, path + (key,))
        elif isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            out.add(path + (key,))
    return out


class _Probe(int):
    """A usage number that is also a usage object (for _priced_fields): every key asked of it is recorded and answered
    with another probe, unless the run leaves that key out. Its value is 1000, 2000 for the one key a run changes."""

    def __new__(cls, path: tuple, run: dict):
        probe = super().__new__(cls, 2000 if path == run['bump'] else 1000)
        probe.path, probe.run = path, run
        return probe

    def get(self, key, default=None):
        path = self.path + (key,)
        self.run['reads'].add(path)
        return default if path in self.run['missing'] else _Probe(path, self.run)

    def __getitem__(self, key):
        got = self.get(key, KeyError)
        if got is KeyError:
            raise KeyError(key)
        return got

    def __contains__(self, key):
        return self.get(key) is not None

    def keys(self):
        return ()

    def items(self):
        return ()

    def __iter__(self):
        return iter(())


def _priced_fields(charge) -> set[tuple]:
    """Every usage field a charge prices, found by what the charge does, never from a list: it is answered with probes
    that record every key it asks for (again with each key it read left out, so a key read only in another's absence,
    such as OpenAI's prompt_tokens beside input_tokens, is found too); each key it read that holds a number is then
    changed alone, and the ones that move the dollars are priced."""
    def run(missing: frozenset, bump=None):
        state = {'reads': set(), 'missing': missing, 'bump': bump}
        return charge(_Probe((), state)), state['reads']
    runs, queue, tried = {}, [frozenset()], set()
    while queue:
        missing = queue.pop()
        runs[missing] = run(missing)
        for path in runs[missing][1] - missing:
            if path not in tried:
                tried.add(path)
                queue.append(missing | {path})
    priced = set()
    for missing, (dollars, reads) in runs.items():
        present = reads - missing
        for leaf in present:
            if any(len(p) > len(leaf) and p[:len(leaf)] == leaf for p in present):
                continue                                    # an object of fields, not a number
            moved, _reads = run(missing, leaf)
            if abs(float(moved or 0) - float(dollars or 0)) > 1e-12:
                priced.add(leaf)
    return priced


def charged_side_plans() -> dict:
    """The side calls whose charge is compared with a model's own row (fix round 5): the meter charges whatever model a
    side call names at that model's row, so every priced model of the catalogue whose provider the meter prices on a
    model-call shape, not only the models the setting can choose today (merging core-dev f8d14e1c made pictures a
    runtime kind, leaving no OpenAI or Google model choosable for a side call, while the meter still charges them): on
    each model-call shape of its provider, a plain call and a cached call naming no output cap (the walk's own plans
    where it has them)."""
    from services.usage import meter
    D = _load()
    _work, side = plans()
    out = {}
    for model, entry in D['catalogue']['models'].items():
        paths = meter.PRICED.get(entry.get('provider')) or ()
        if not entry.get('prices') or not paths:
            continue
        for path in paths:
            dialect = DIALECTS.get(path)
            if dialect not in CHAT_DIALECTS or (path != paths[0] and dialect == DIALECTS.get(paths[0])):
                continue
            name = f"{entry['provider']}{path}:{model}"
            plain = side.get(name) or {'provider': entry['provider'], 'path': path, 'dialect': dialect, 'model': model,
                                       'words': 40, 'max_output': 900, 'cache': '', 'work_kind': 'long'}
            out[name] = plain
            out[f'{name}:cached-no-cap'] = side.get(f'{name}:cached-no-cap') or {**plain, 'cache': 'long',
                                                                                  'max_output': 0}
    return out


def httpx_request(url: str, body: dict):
    import httpx
    return httpx.Request('POST', url, json=body)


def room_of(call: dict) -> dict:
    return call['closing']


def _value(data, path):
    for key in path:
        data = data[key]
    return data


def test_the_walk_reads_its_lists_from_the_files():
    """The numbers walked are read from the data files (every price and meter default of prices.json among them) and
    the inputs from the plans: nothing is listed by hand."""
    numbers = data_numbers()
    D = _load()
    prices = {path for name, path in numbers if name == 'prices'}
    assert prices == set(_leaves(D['prices']))
    assert {p for p in prices if p[0] == 'meter_defaults'} == {('meter_defaults', *p) for p in
                                                               _leaves(D['prices']['meter_defaults'])}
    work, side = plans()
    assert len(plan_inputs()) == sum(len([k for k in p if k in WALKED]) for p in [*work.values(), *side.values()])


def test_every_model_the_setting_can_choose_is_reserved_and_charged_at_its_own_price_row():
    """Compare the loop's hold and each provider's usage charge to the price file, including cache and tier rates."""
    from services.ai import catalog, client
    from services.mind import money
    data = _load()
    models = _selectable(['jobs'])
    assert models
    wrong = []
    for model in models:
        if catalog.free(model):
            assert money.bound(model, 10000, 200) == 0
            continue
        entry = data['catalogue']['models'][model]
        provider = entry['provider']
        dialect = TOOL_DIALECT[provider]
        reader = client.ADAPTERS[provider].usage
        sizes = {7000}
        if entry.get('long_context'):
            tier = entry['long_context']['above_input_tokens']
            sizes.update((tier, tier + 1))
        for tokens in sizes:
            output = 200
            reserved = money.bound(model, 2 * (tokens - 2000), output)
            row = _own_row(data, model, tokens, provider, 'long')
            expected = tokens * row['in'] * max(1, row['mult']) + output * row['out']
            assert reserved == pytest.approx(expected, rel=1e-12), model
            for life in ('', 'short', 'long'):
                for shape, split in _splits(tokens, output, life, CARRIES.get(('work', dialect), set())):
                    usage = _usage_of(_answer(dialect, split))
                    charged = catalog.cost(model, reader(usage))
                    wrong += _charge_wrong(f'{model}:{life}:{shape}', charged, row, split, reserved)
    assert not wrong, wrong
