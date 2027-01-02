"""Every model the setting can choose is held and charged at its own row of the price file: input, output, cache reads and
writes, the long-prompt tier. The bill is computed here by hand from the catalogue; nothing of the program's own arithmetic is
used for it. No model call, no database."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

SERVICES = Path(__file__).resolve().parents[1] / 'services'
FILES = {'prices': SERVICES / 'usage' / 'prices.json', 'catalogue': SERVICES / 'ai' / 'models.json'}
TOOL_DIALECT = {'anthropic': 'messages', 'openai': 'responses', 'google': 'google'}


def _load() -> dict:
    return {name: json.loads(path.read_text(encoding='utf-8')) for name, path in FILES.items()}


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


def test_the_meter_knows_every_provider_the_price_file_and_the_setting_name():
    from services.usage import meter
    data = _load()
    named = [*_price_file_providers(data), *(data['catalogue']['models'][m]['provider'] for m in _selectable(['jobs', 'search']))]
    assert named and [p for p in named if not meter.PRICED.get(p)] == []


# The usage shapes a charge prices : an answer's input is plain, written to the cache at the
# lifetime the call asks for, or read from the cache, and its output may count the thinking apart. Every model's call
# is answered in each shape, in its provider's own wire shape, and charged by the path that charges it.
SHAPES = ('plain', 'write', 'read', 'mixed')
# What an answer's usage says beyond plain input, cache reads, output and thinking, in each wire shape
CARRIES = {'messages': {'write'}, 'responses': {'write'}, 'google': {'tool_use'}}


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
                for shape, split in _splits(tokens, output, life, CARRIES[dialect]):
                    usage = _usage_of(_answer(dialect, split))
                    charged = catalog.cost(model, reader(usage))
                    wrong += _charge_wrong(f'{model}:{life}:{shape}', charged, row, split, reserved)
    assert not wrong, wrong
