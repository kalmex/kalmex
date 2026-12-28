"""The one model catalogue: which
provider serves a model, what it supports, what it costs, what Kalmex measured on it, what the owner rates, which kinds
of work it can do, whether it is light or heavy and whether it is ready for a kind.

Three files with three writers and this one reader (guard GM2: nothing else opens them):
  models.json             provider facts      the price check and the daily provider list
  catalogue/measured.json Kalmex's figures    the measurement runs only (record_measure; the speed probe today)
  catalogue/ratings.json  the owner's ratings the orchestrator, from the owner's words in the weekly model review
and two data files of rules: catalogue/kinds.json (the kinds of work, their needs and bars) and catalogue/rules.json
(the light and heavy line, the kinds' version rule, the closed list of tags).

Class, kinds and readiness are computed on every read from figures, never typed and never from an id or a label
(guard GM3 renames every id and label and expects the same answers)."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

from services.ai.errors import NotConfiguredError
from services.ai.types import Usage

PATH = Path(__file__).with_name('models.json')
CATALOGUE = Path(__file__).with_name('catalogue')
FILES = ('measured', 'ratings', 'kinds', 'rules')


@lru_cache(maxsize=1)
def data() -> Mapping[str, Any]:
    return json.loads(PATH.read_text(encoding='utf-8'))


@dataclass(frozen=True)
class ModelInfo:
    id: str
    provider: str
    known: bool                         # False: not in the catalog yet (newer than this data); no local checks
    efforts: tuple | None = None
    thinking: str = ''
    forced_tool_choice: bool = True
    thought_signatures: bool = False
    image_input: bool = True
    json_output: bool = True
    cache_min_tokens: int | None = None
    entry: Mapping[str, Any] | None = None
    # the `thinking` types the model accepts (Anthropic: adaptive, between_tools, disabled); None: not listed, no local
    # check. The client refuses any other type before sending (docs/evidence/b5/DESIGN.md 6, F5)
    thinking_types: tuple | None = None


def providers() -> tuple:
    return tuple(data()['providers'])


def provider_config(provider: str) -> Mapping[str, Any]:
    try:
        return data()['providers'][provider]
    except KeyError:
        raise NotConfiguredError(f'unknown provider {provider!r}', provider=provider) from None


def provider_for(model: str) -> str:
    entry = data()['models'].get(model)
    if entry:
        return entry['provider']
    for name, config in data()['providers'].items():
        if any(model.startswith(prefix) for prefix in config['id_prefixes']):
            return name
    raise NotConfiguredError('this model is not in the catalog; name its provider', model=model)


def model_info(model: str, provider: str = '') -> ModelInfo:
    entry = data()['models'].get(model)
    if entry is None:
        return ModelInfo(model, provider or provider_for(model), known=False)
    if provider and provider != entry['provider']:
        raise NotConfiguredError(f'catalog lists this model under {entry["provider"]}', provider=provider, model=model)
    return ModelInfo(model, entry['provider'], True, tuple(entry.get('efforts') or ()), entry.get('thinking', ''),
                     bool(entry.get('forced_tool_choice', True)), bool(entry.get('thought_signatures', False)),
                     bool(entry.get('image_input', True)), bool(entry.get('json_output', True)),
                     entry.get('cache_min_tokens'), entry,
                     tuple(entry['thinking_types']) if entry.get('thinking_types') is not None else None)


def label(model: str) -> str | None:
    """The one name people read for a model (its catalog `label`, S18 - FIGURES-F1): the Models window and a breakdown
    of costs by model read it here. None: not in the catalog (the caller's own rule names it)."""
    entry = data()['models'].get(str(model))
    return str(entry['label']) if entry and entry.get('label') else None


def free(model: str) -> bool:
    """A model of a provider marked free (the owner's own computer): it costs 0 and has no catalog entry."""
    if model in data()['models']:
        return False
    try:
        return bool(provider_config(provider_for(model)).get('free'))
    except NotConfiguredError:
        return False


def credential(provider: str) -> str:
    """The provider key from the environment, read at call time and never stored on import. Server use
    only (scripts and checks): a business's own calls take the business's key from its vault through the
    model router (services/ai/router.py), never from here."""
    return next((os.environ[k] for k in provider_config(provider)['key_env'] if os.environ.get(k)), '')


MIN_ATTEMPT_SECONDS = 180.0
DEFAULT_TOKENS_PER_SECOND = 50.0
ATTEMPT_MARGIN = 1.5


def tokens_per_second(model: str) -> float:
    """The slowest writing speed planned for this model: its catalog value (measured), else its provider's,
    else a deliberately slow default, so a long answer is never cut by the attempt's time limit."""
    entry = data()['models'].get(model) or {}
    if entry.get('output_tokens_per_second'):
        return float(entry['output_tokens_per_second'])
    try:
        config = provider_config(entry.get('provider') or provider_for(model))
    except NotConfiguredError:
        config = {}
    return float(config.get('output_tokens_per_second') or DEFAULT_TOKENS_PER_SECOND)


def attempt_seconds(model: str, max_output_tokens: int, thinking_timeout: float | None = None) -> float:
    """The time limit of one attempt when the request sets none: the thinking limit plus the
    whole output limit at the planned speed with a margin, never under 180 s. Claude Opus 5.5 writes about
    71 tokens a second, so a 16,000-token answer gets 458 s and a 128,000-token one about 47 minutes;
    silence is still given up much sooner (idle_timeout while writing, thinking_timeout before)."""
    writing = ATTEMPT_MARGIN * max(0, int(max_output_tokens or 0)) / tokens_per_second(model)
    return max(MIN_ATTEMPT_SECONDS, (thinking_timeout or 120.0) + writing)


def prices(model: str, *, input_tokens: int = 0, on: date | None = None) -> Mapping[str, float] | None:
    """Per-million prices in force on `on` for a request of this size; None for an unpriced model. Every model of
    a free provider (a model on the owner's own computer, provider 'local') costs 0."""
    if free(model):
        return {'input': 0.0, 'output': 0.0, 'cache_read': 0.0}
    entry = data()['models'].get(model)
    if not entry or not entry.get('prices'):
        return None
    return _prices_in(entry, input_tokens, on)


def _prices_in(entry: Mapping[str, Any], input_tokens: int = 0, on: date | None = None) -> dict:
    """The per-million prices of one catalogue entry in force on `on` for a request of this size."""
    on = on or date.today()
    current = dict(entry['prices'])
    for change in entry.get('price_changes', ()):
        if on >= date.fromisoformat(change['from']):
            current.update({k: v for k, v in change.items() if k != 'from'})
    tier = entry.get('long_context')
    if tier and input_tokens > tier['above_input_tokens']:
        current.update({k: v for k, v in tier.items() if k != 'above_input_tokens'})
    return current


def _usd(price: Mapping[str, float], multiplier: Mapping[str, float], usage: Usage) -> float:
    """US dollars of a usage at these prices and cache-write multipliers."""
    long_writes = usage.cache_write_long_tokens
    short_writes = usage.cache_write_tokens - long_writes
    read_rate = price.get('cache_read', price['input'])
    total = (usage.uncached_input_tokens * price['input'] + usage.cache_read_tokens * read_rate
             + short_writes * price['input'] * multiplier['short'] + long_writes * price['input'] * multiplier['long']
             + usage.output_tokens * price['output'])
    return total / 1_000_000


def cost(model: str, usage: Usage, *, on: date | None = None) -> float | None:
    """US dollars for one response, from the provider's own token numbers."""
    price = prices(model, input_tokens=usage.input_tokens, on=on)
    if price is None:
        return None
    if free(model):
        return 0.0
    return _usd(price, provider_config(data()['models'][model]['provider'])['cache_write_multiplier'], usage)


def launch_proposal() -> Mapping[str, Any]:
    return data()['launch_proposal']


def source_transcription_models() -> Mapping[str, str]:
    """What copies the print of a picture: the cheapest model of each company that reads pictures, in the order they are asked."""
    return data()['source_transcription_models']


# ------------------------------------------------------------------ the catalogue

CLASSES = ('light', 'heavy')
# what the catalogue computes and a file never holds (GM0): a typed value would be a second home of a computed fact
COMPUTED = ('class', 'light', 'heavy', 'kinds', 'ready', 'readiness')


def _catalogue_file(name: str, root: Path | None = None) -> Any:
    return json.loads(((root or CATALOGUE) / f'{name}.json').read_text(encoding='utf-8'))


@dataclass(frozen=True)
class Readiness:
    """Whether a model is ready for a kind (design 3.3): it can do the kind, it is of the kind's class in the quick
    select, and it was measured for the kind and met every bar readiness needs. `reason` says why not (None: ready):
    cannot:<why> (cannot_do), retired, class:<its class>, no_bar (the kind has no bar yet), not_measured,
    not_measured:<bar>, under_bar:<bar>. A kind of rules.json ready_by_rating with no figures yet is ready on its rated
    pick only (every other model: not_measured)."""
    ready: bool
    reason: str | None = None


def _share(part: Any, whole: Any) -> float | None:
    return round(part / whole, 4) if whole else None


# the measured value of each bar a kind can name (catalogue/kinds.json bars), from a measured.json entry
BAR_VALUES = {
    'decision_share': lambda m: _share((m.get('decision') or {}).get('right'), (m.get('decision') or {}).get('total')),
    'committed_share': lambda m: (m.get('committed') or {}).get('share'),
    'first_token_median_ms': lambda m: (m.get('first_token_ms') or {}).get('median'),
    'first_token_p90_ms': lambda m: (m.get('first_token_ms') or {}).get('p90'),
    'notes_shown_share': lambda m: m.get('notes_shown_share'),
    'lookups_share': lambda m: m.get('lookups_share'),
    'checked_share': lambda m: _share((m.get('jobs') or {}).get('checked'), (m.get('jobs') or {}).get('started')),
}
# the counts behind a share bar, for the reliability warning W6 ("got {{right}} of {{total}} right")
RIGHT_OF_TOTAL = {
    'decision_share': lambda m: ((m.get('decision') or {}).get('right'), (m.get('decision') or {}).get('total')),
    'committed_share': lambda m: ((m.get('committed') or {}).get('committed'), (m.get('committed') or {}).get('turns')),
    'checked_share': lambda m: ((m.get('jobs') or {}).get('checked'), (m.get('jobs') or {}).get('started')),
}


class Catalogue:
    """The catalogue over its five documents. Every answer is computed from figures and rules; no method reads a
    model's id or label to decide anything (guard GM3)."""

    def __init__(self, models_doc: Mapping[str, Any], measured: Mapping[str, Any], ratings: Mapping[str, Any],
                 kinds: Mapping[str, Any], rules: Mapping[str, Any]):
        self.models = models_doc['models']
        self.providers = models_doc['providers']
        self.measured_doc, self.ratings, self.kinds_doc, self.rules = measured, ratings, kinds, rules

    @classmethod
    def load(cls, root: Path | None = None) -> 'Catalogue':
        """The catalogue of a folder holding catalogue/*.json (default: this one) with this module's models.json."""
        return cls(data(), *(_catalogue_file(name, root) for name in FILES))

    # -------------------------------------------------------------- provider facts
    def entry(self, model: str) -> Mapping[str, Any] | None:
        """The model's provider facts; a computed key typed into the file (COMPUTED) is never handed out."""
        found = self.models.get(str(model))
        return None if found is None else {k: v for k, v in found.items() if k not in COMPUTED}

    def provider_of(self, model: str) -> str | None:
        entry = self.entry(model)
        if entry:
            return entry['provider']
        return next((name for name, config in self.providers.items()
                     if any(str(model).startswith(p) for p in config.get('id_prefixes', ()))), None)

    def free(self, model: str) -> bool:
        provider = None if self.entry(model) else self.provider_of(model)
        return bool(provider and self.providers[provider].get('free'))

    def capability(self, model: str, name: str) -> bool | None:
        """The model's own value, else its provider's; None: not stated (a need it cannot be shown to meet)."""
        entry = self.entry(model)
        if entry is None:
            return None
        if entry.get(name) is not None:
            return bool(entry[name])
        config = self.providers.get(entry['provider']) or {}
        return bool(config[name]) if config.get(name) is not None else None

    def prices_on(self, model: str, on: date | None = None, input_tokens: int = 0) -> Mapping[str, float] | None:
        if self.free(model):
            return {'input': 0.0, 'output': 0.0, 'cache_read': 0.0}
        entry = self.entry(model)
        return _prices_in(entry, input_tokens, on) if entry and entry.get('prices') else None

    # -------------------------------------------------------------- kinds of work
    def kind(self, kind: str) -> Mapping[str, Any]:
        try:
            return self.kinds_doc['kinds'][kind]
        except KeyError:
            raise NotConfiguredError(f'unknown kind of work {kind!r}') from None

    def kinds(self) -> tuple:
        return tuple(self.kinds_doc['kinds'])

    def setting_kinds(self) -> tuple:
        return tuple(kind for kind in self.kinds() if self.kind(kind).get('configurable', True))

    def cannot(self, model: str, kind: str) -> str | None:
        """Why the model cannot do the kind (None: it can): the kind's needs against the model's capabilities and
        context. A figure the catalogue does not have is not met (`unknown:<need>`); a person's own local model does
        no kind until Kalmex's format check on their computer exists and passed (local models design, step 2)."""
        spec = self.kind(kind)
        if self.entry(model) is None:
            return 'local_check' if self.free(model) else 'not_in_catalogue'
        for need in spec['needs'].get('capabilities', ()):
            has = self.capability(model, need)
            if has is None:
                return f'unknown:{need}'
            if not has:
                return f'lacks:{need}'
        least = spec['needs'].get('context_tokens_min')
        if least:
            context = self.entry(model).get('context_tokens')
            if context is None:
                return 'unknown:context_tokens'
            if context < least:
                return 'lacks:context_tokens'
        return None

    def kinds_of(self, model: str) -> tuple:
        return tuple(k for k in self.kinds() if self.cannot(model, k) is None)

    def kinds_shown(self, ability_rows) -> tuple:
        """The kinds this deployment shows, by the rule of 'what can you do' (design Part 4): every ability row a kind
        names exists and has none of rules.json kind_hidden_statuses. `ability_rows`: services.brain.abilities.derive's
        rows for this business."""
        status = {row['key']: row['status'] for row in ability_rows}
        hidden = set(self.rules['kind_hidden_statuses'])
        return tuple(k for k in self.setting_kinds()
                     if all(status.get(row) is not None and status[row] not in hidden
                            for row in self.kind(k)['abilities']))

    # -------------------------------------------------------------- Kalmex's figures
    def measured(self, model: str, kind: str) -> Mapping[str, Any] | None:
        figures = ((self.measured_doc.get('models') or {}).get(str(model)) or {}).get(kind)
        return figures if figures and not figures.get('fake') else None

    def speed(self, model: str, kind: str) -> Mapping[str, Any] | None:
        """What was measured of the model's speed for this kind (replies: the first word on answers and the first
        token; jobs: the writing speed); None when nothing was measured."""
        figures = self.measured(model, kind) or {}
        out = {k: figures[k] for k in ('first_word_ms', 'first_token_ms', 'output_tokens_per_second')
               if figures.get(k) is not None}
        return out or None

    def class_of(self, model: str, on: date | None = None) -> str | None:
        """light or heavy (design 3.3), from the output price in force on `on` and, when measured on the reply prompt,
        the first-word median on answers; None for a model with no price."""
        price = self.prices_on(model, on)
        if price is None:
            return None
        line = self.rules['class']
        if price['output'] > line['light_max_output_usd']:
            return 'heavy'
        first_word = ((self.measured(model, 'conversation') or {}).get('first_word_ms') or {}).get('median')
        if first_word is not None and first_word > line['light_max_first_word_ms']:
            return 'heavy'
        return 'light'

    def readiness(self, model: str, kind: str, on: date | None = None) -> Readiness:
        spec = self.kind(kind)
        why = self.cannot(model, kind)
        if why:
            return Readiness(False, f'cannot:{why}')
        if (self.entry(model) or {}).get('status') == 'retired':
            return Readiness(False, 'retired')
        want = spec.get('quick_select')
        if want:
            got = self.class_of(model, on)
            if got != want:
                return Readiness(False, f'class:{got}')
        tried = self.tried(kind, self.provider_of(model))
        if tried is False:
            # ANY-PROVIDER: the provider's models were never run with the real AI for this kind, so none is
            # Kalmex's own recommendation (a person may still pick one by hand, the window says it was not tried)
            return Readiness(False, 'not_tried')
        if self.by_rating(kind):
            # the ruling of 28 Nov 2026 (rules.json ready_by_rating): no figures for this kind yet, so its rated pick
            # is ready and every other model is not measured
            return Readiness(True) if model in self.recommended(kind) else Readiness(False, 'not_measured')
        if (tried and model in self.rated(kind)
                and not ((self.measured_doc.get('models') or {}).get(str(model)) or {}).get(kind)):
            return Readiness(True)       # the switch stands for the run that measures it (ratings.json `tried`)
        if not spec.get('bars'):
            return Readiness(False, 'no_bar')
        figures = self.measured(model, kind)
        if not figures or figures.get('partial'):
            return Readiness(False, 'not_measured')
        for bar in spec['ready_needs']:
            limit, value = spec['bars'][bar], BAR_VALUES.get(bar, lambda m: None)(figures)
            if value is None:
                return Readiness(False, f'not_measured:{bar}')
            if value < limit.get('at_least', value) or value > limit.get('at_most', value):
                return Readiness(False, f'under_bar:{bar}')
        return Readiness(True)

    def ready_for(self, model: str, kind: str, on: date | None = None) -> bool:
        return self.readiness(model, kind, on).ready

    def chat_models(self) -> tuple:
        """The models a chat may run on: the ones of a paid provider that are current or still supported for chat, have prices, can do the
        conversation's needs (tools, streaming, context: `cannot`) and, for Anthropic, a first-token figure
        (`chat_first_token`; the other providers run on the writer's own deadline). This is the one rule: the begin
        trip's list (record.FRONT_MODELS), the owner's model menu and the database list all follow it. A model that
        is not in models.json is never in it."""
        out = []
        for model, entry in self.models.items():
            supported = entry.get('status') == 'current' or (entry.get('status') == 'legacy' and entry.get('legacy_chat'))
            if (not supported or self.free(model) or not entry.get('prices')
                    or self.cannot(model, 'conversation') is not None):
                continue
            if entry['provider'] == 'anthropic' and not entry.get('chat_first_token'):
                continue
            out.append(model)
        return tuple(out)

    def rated(self, kind: str, provider: str | None = None) -> tuple:
        """The same list as `recommended` (the one rated order), for the readiness and the table of this file."""
        per = (self.ratings.get('recommended') or {}).get(kind) or {}
        return tuple(m for p in ([provider] if provider else list(self.providers)) for m in per.get(p, ()))

    def tried(self, kind: str, provider: str | None) -> bool | None:
        """The switch 'tried with the real AI' of a provider for a kind (catalogue/ratings.json `tried`): True or False;
        None when the file keeps no switch for the kind (the kind needs none)."""
        per = (self.ratings.get('tried') or {}).get(kind)
        if per is None:
            return None
        return bool((per.get(provider or '') or {}).get('tried'))

    def provider_table(self) -> list[dict]:
        """Provider x kind of work (ANY-PROVIDER acceptance 1): the models of the provider that can do the kind, Kalmex's
        recommended ones and whether the provider was tried for the kind. Computed, never typed."""
        rows = []
        for provider in self.providers:
            if self.providers[provider].get('free'):
                continue
            for kind in self.setting_kinds():
                can = [m for m, e in self.models.items() if e.get('provider') == provider and e.get('status') != 'retired'
                       and self.cannot(m, kind) is None]
                rows.append({'provider': provider, 'kind': kind, 'can_do': can,
                             'recommended': list(self.rated(kind, provider)), 'tried': self.tried(kind, provider)})
        return rows

    def by_rating(self, kind: str) -> bool:
        """Whether the kind's readiness follows the owner's rating (rules.json ready_by_rating, the ruling of 28 Nov
        2026): the kind is listed and no model has measured figures for it yet. Figures for the kind end it."""
        listed = (self.rules.get('ready_by_rating') or {}).get('kinds') or ()
        if kind not in listed:
            return False
        return not any(self.measured(model, kind) for model in (self.measured_doc.get('models') or {}))

    # -------------------------------------------------------------- typical cost (design 6.2)
    def typical_usage(self, kind: str) -> tuple[Usage | None, bool]:
        """(the token mix of one unit of this kind, provisional). Replies: the mean mix per reply of the newest
        measurements of the kind that recorded one (several on that day: their mean). Jobs: one think item of the
        planner's estimate (services/brain/estimate.json tokens): its first call writes the prefix to the cache and
        writes one round, its closing call reads the prefix, sends the round it added and writes the closing output;
        provisional while the estimate is. None: no mix known yet."""
        source = self.kind(kind).get('typical_usage')
        if source == 'measured':
            mixes = [(f['measured_on'], f['token_mix']) for per in (self.measured_doc.get('models') or {}).values()
                     for k, f in per.items() if k == kind and not f.get('fake') and f.get('token_mix')]
            if not mixes:
                return None, False
            newest = max(day for day, _ in mixes)
            same = [mix for day, mix in mixes if day == newest]
            mean = {k: sum(sorted(float(m.get(k) or 0) for m in same)) / len(same)
                    for k in ('uncached_input', 'cache_read', 'cache_write_short', 'cache_write_long', 'output')}
            n = {k: int(round(v)) for k, v in mean.items()}
            writes = n['cache_write_short'] + n['cache_write_long']
            return Usage(input_tokens=n['uncached_input'] + n['cache_read'] + writes, output_tokens=n['output'],
                         cache_read_tokens=n['cache_read'], cache_write_tokens=writes,
                         cache_write_long_tokens=n['cache_write_long']), False
        if source == 'estimate_search':
            from services.brain import estimate
            route = estimate.search_route()
            return Usage(input_tokens=route['max_added_per_call'], output_tokens=route['max_output']), True
        if source == 'estimate_think_item':
            from services.brain import estimate
            est = estimate.data()
            t = est['tokens']
            prefix, per_round, closing = int(t['prefix']), int(t['output_per_round']), int(t['closing_output'])
            return Usage(input_tokens=2 * prefix + per_round, output_tokens=per_round + closing,
                         cache_read_tokens=prefix, cache_write_tokens=prefix), bool(est.get('provisional', False))
        return None, False

    def typical_cost(self, model: str, kind: str, on: date | None = None) -> float | None:
        """US dollars of one unit of the kind on this model at the prices in force on `on` (None: no mix or no
        price); a local model costs 0."""
        usage, _ = self.typical_usage(kind)
        if usage is None:
            return None
        if self.free(model):
            return 0.0
        price = self.prices_on(model, on, usage.input_tokens)
        if price is None:
            return None
        return round(_usd(price, self.providers[self.entry(model)['provider']]['cache_write_multiplier'], usage), 6)

    # -------------------------------------------------------------- warnings
    def warnings(self, kind: str, candidate: str, reference: str | None = None, *, chat: Mapping | None = None,
                 listed: Mapping | None = None, on: date | None = None) -> list[dict]:
        """The warnings and notes of choosing `candidate` for the kind instead of `reference` (what would run without
        this choice), in the order the screen shows them; each {'code', 'level': warning or note, and its figures}.
        Computed from catalogue figures only, never from an id or a label (guard GM3): the figures are numbers and
        dates, and the screen names the models and the kind in its own words (the language pack, models.warn.<code>).
        `chat`: the chat's last reply ({'age_seconds', 'input_tokens', 'model'}: the model whose cache is warm), for
        the cost of switching; `listed`: the provider list's row of the candidate ({'status', 'retires_on'}).
        A model that cannot do the kind or is retired has no warnings: the screen says why it cannot be chosen."""
        on = on or date.today()
        rule = self.rules['warnings']
        spec = self.kind(kind)
        want = spec.get('quick_select')
        if self.entry(candidate) is None:
            return [{'code': 'local', 'level': 'note'}] if self.free(candidate) and want == 'light' else []
        if self.cannot(candidate, kind) is not None or (self.entry(candidate) or {}).get('status') == 'retired':
            return []
        ref = reference if reference and reference != candidate and self.entry(reference) else None
        out: list[dict] = []
        got = self.class_of(candidate, on)
        if want == 'light' and got == 'heavy':
            out.append({'code': 'heavy_for_replies', 'level': 'warning'})
        if want == 'heavy' and got == 'light':
            out.append({'code': 'light_for_jobs', 'level': 'warning'})
        unit = 'job' if want == 'heavy' else 'reply'
        cost, ref_cost = self.typical_cost(candidate, kind, on), self.typical_cost(ref, kind, on) if ref else None
        cheaper = None
        if cost is not None and ref_cost:
            ratio = cost / ref_cost
            if ratio >= rule['dearer_ratio_at_least']:
                out.append({'code': 'dearer_job' if unit == 'job' else 'dearer', 'level': 'warning',
                            'ratio': round(ratio, 1), 'cost': cost, 'ref_cost': ref_cost})
            elif cost > 0 and ratio <= rule['cheaper_ratio_at_most']:
                cheaper = {'code': 'cheaper', 'level': 'note', 'ratio': round(ref_cost / cost, 1)}
        mine, theirs = self.speed(candidate, kind) or {}, (self.speed(ref, kind) or {}) if ref else {}
        first, ref_first = (mine.get('first_word_ms') or {}).get('median'), (theirs.get('first_word_ms') or {}).get('median')
        if first and ref_first and first / ref_first >= rule['slower_ratio_at_least']:
            out.append({'code': 'slower', 'level': 'warning', 'ratio': round(first / ref_first, 1)})
        writes, ref_writes = mine.get('output_tokens_per_second'), theirs.get('output_tokens_per_second')
        if writes and ref_writes and writes / ref_writes <= rule['slower_job_share_at_most']:
            out.append({'code': 'slower_job', 'level': 'warning', 'ratio': round(ref_writes / writes, 1)})
        figures = self.measured(candidate, kind)
        ready = self.readiness(candidate, kind, on)
        if spec.get('measured_by') and not figures and not ready.ready:
            out.append({'code': 'not_tested', 'level': 'warning'})
        if figures and str(ready.reason or '').startswith('under_bar:'):
            right, total = RIGHT_OF_TOTAL.get(ready.reason.split(':', 1)[1], lambda m: (None, None))(figures)
            if right is not None and total:
                out.append({'code': 'reliability', 'level': 'warning', 'right': right, 'total': total})
        if (listed or {}).get('status') == 'retiring' and (listed or {}).get('retires_on'):
            out.append({'code': 'retiring', 'level': 'warning', 'date': str(listed['retires_on'])})
        switch = self.switching_cost(candidate, chat, on)
        if switch is not None and switch > rule['switch_cache_usd_over']:
            out.append({'code': 'switch_cache', 'level': 'warning', 'cost': switch})
        for change in (self.entry(candidate) or {}).get('price_changes', ()):
            day = date.fromisoformat(change['from'])
            if on < day and (day - on).days <= rule['price_change_within_days']:
                then = self.typical_cost(candidate, kind, day)
                if then is not None:
                    out.append({'code': 'price_change', 'level': 'warning', 'date': change['from'], 'cost': then,
                                'unit': unit})
        if cheaper:
            out.append(cheaper)
        if self.best_at(candidate) is None:
            out.append({'code': 'not_rated', 'level': 'note'})
        return out

    def switching_cost(self, candidate: str, chat: Mapping | None, on: date | None = None) -> float | None:
        """US dollars more on the next reply when the chat moves to `candidate` while the cache of its last reply's
        model is still warm (design 6.2): the candidate writes the whole input to its cache once, where the current
        model would have read it. The whole input is counted at the short write rate (the lower one), so the figure
        is the least the switch costs. None: no warm cache, the same model, or a figure missing."""
        chat = chat or {}
        current, tokens, age = chat.get('model'), chat.get('input_tokens'), chat.get('age_seconds')
        if not current or current == candidate or not tokens or age is None:
            return None
        if float(age) >= self.rules['warnings']['cache_warm_seconds']:
            return None
        new, old = self.prices_on(candidate, on, int(tokens)), self.prices_on(current, on, int(tokens))
        if new is None or old is None:
            return None
        provider = self.provider_of(candidate)
        write = float(((self.providers.get(provider) or {}).get('cache_write_multiplier') or {}).get('short', 1.0))
        extra = int(tokens) * (new['input'] * write - old.get('cache_read', old['input'])) / 1_000_000
        return round(extra, 6) if extra > 0 else None

    # -------------------------------------------------------------- the owner's ratings
    def best_at(self, model: str) -> tuple | None:
        """The owner's tags for the model; None: 'Not rated yet'."""
        tags = (self.ratings.get('best_at') or {}).get(str(model))
        return tuple(tags) if tags else None

    def recommended(self, kind: str, provider: str | None = None) -> tuple:
        """Kalmex's recommendation for the kind, in order: for one provider, or every provider in the catalogue's
        provider order."""
        per = (self.ratings.get('recommended') or {}).get(kind) or {}
        order = [provider] if provider else list(self.providers)
        return tuple(m for p in order for m in per.get(p, ()))

    # -------------------------------------------------------------- consistency of the five files
    def problems(self) -> list[str]:
        """Every place the files disagree with each other (empty: consistent)."""
        out = []
        kinds = set(self.kinds())

        def typed(where: str, node: Any) -> None:
            if isinstance(node, Mapping):
                for k, v in node.items():
                    if k in COMPUTED:
                        out.append(f'{where}: {k!r} is typed; class, kinds and readiness are computed, never written')
                    typed(f'{where}.{k}', v)
            elif isinstance(node, list):
                for v in node:
                    typed(where, v)
        typed('models.json models', self.models)
        typed('models.json providers', self.providers)
        typed('measured.json', self.measured_doc.get('models') or {})
        typed('ratings.json', {k: v for k, v in self.ratings.items() if k != 'about'})
        for kind, spec in self.kinds_doc['kinds'].items():
            if spec.get('quick_select') not in (None, *CLASSES):
                out.append(f'kinds.json {kind}: quick_select {spec.get("quick_select")!r} is not light, heavy or null')
            for bar in spec.get('ready_needs') or ():
                if bar not in (spec.get('bars') or {}) or bar not in BAR_VALUES:
                    out.append(f'kinds.json {kind}: readiness needs the bar {bar!r}, which it does not define')
            for bar, limit in (spec.get('bars') or {}).items():
                if set(limit) - {'at_least', 'at_most'} or not limit:
                    out.append(f'kinds.json {kind}: bar {bar!r} is neither at_least nor at_most')
        for model, per in (self.measured_doc.get('models') or {}).items():
            if self.entry(model) is None:
                out.append(f'measured.json: {model!r} is not a model of models.json')
            for kind, figures in per.items():
                if kind not in kinds:
                    out.append(f'measured.json {model}: {kind!r} is not a kind of work')
                if figures.get('fake'):
                    out.append(f'measured.json {model} {kind}: a fake run is never a measure')
                if not figures.get('measured_on') or not figures.get('evidence'):
                    out.append(f'measured.json {model} {kind}: no measured_on date or evidence')
        for kind in (self.rules.get('ready_by_rating') or {}).get('kinds') or ():
            if kind not in kinds:
                out.append(f'rules.json ready_by_rating: {kind!r} is not a kind of work')
        tags = set(self.rules['best_at_tags'])
        for model, given in (self.ratings.get('best_at') or {}).items():
            if self.entry(model) is None:
                out.append(f'ratings.json best_at: {model!r} is not a model of models.json')
            for tag in set(given or ()) - tags:
                out.append(f'ratings.json best_at {model}: {tag!r} is not one of rules.json best_at_tags')
        for kind, per in (self.ratings.get('recommended') or {}).items():
            if kind not in kinds:
                out.append(f'ratings.json recommended: {kind!r} is not a kind of work')
            for provider, models in per.items():
                for model in models:
                    if self.provider_of(model) != provider or self.entry(model) is None:
                        out.append(f'ratings.json recommended {kind}: {model!r} is not a model of {provider}')
        for kind, per in (self.ratings.get('tried') or {}).items():
            if kind not in kinds:
                out.append(f'ratings.json tried: {kind!r} is not a kind of work')
            for provider, row in per.items():
                if provider not in self.providers:
                    out.append(f'ratings.json tried {kind}: {provider!r} is not a provider')
                if row.get('tried') and not (row.get('date') and row.get('evidence')):
                    out.append(f'ratings.json tried {kind} {provider}: a switch that is on names its date and evidence')
        for plan, offered in (self.ratings.get('plans') or {}).items():
            for model in (offered or {}).get('offered', ()):
                if self.entry(model) is None:
                    out.append(f'ratings.json plans {plan}: {model!r} is not a model of models.json')
        return out


@lru_cache(maxsize=1)
def default() -> Catalogue:
    return Catalogue.load()


def entry(model: str) -> Mapping[str, Any] | None:
    return default().entry(model)


def chat_models() -> tuple:
    return default().chat_models()


def kind(name: str) -> Mapping[str, Any]:
    return default().kind(name)


def kinds_of(model: str) -> tuple:
    return default().kinds_of(model)


def cannot(model: str, kind_name: str) -> str | None:
    return default().cannot(model, kind_name)


def kinds_shown(ability_rows) -> tuple:
    return default().kinds_shown(ability_rows)


def class_of(model: str, on: date | None = None) -> str | None:
    return default().class_of(model, on)


def readiness(model: str, kind_name: str, on: date | None = None) -> Readiness:
    return default().readiness(model, kind_name, on)


def ready_for(model: str, kind_name: str, on: date | None = None) -> bool:
    return default().ready_for(model, kind_name, on)


def typical_cost(model: str, kind_name: str, on: date | None = None) -> float | None:
    return default().typical_cost(model, kind_name, on)


def speed(model: str, kind_name: str) -> Mapping[str, Any] | None:
    return default().speed(model, kind_name)


def warnings(kind_name: str, candidate: str, reference: str | None = None, *, chat: Mapping | None = None,
             listed: Mapping | None = None, on: date | None = None) -> list[dict]:
    return default().warnings(kind_name, candidate, reference, chat=chat, listed=listed, on=on)


def measured(model: str, kind_name: str) -> Mapping[str, Any] | None:
    return default().measured(model, kind_name)


def best_at(model: str) -> tuple | None:
    return default().best_at(model)


def recommended(kind_name: str, provider: str | None = None) -> tuple:
    return default().recommended(kind_name, provider)


def bars(kind_name: str) -> dict:
    """The kind's bars as plain numbers ({bar: limit}); the speed probe holds the conversation's by this read."""
    return {bar: next(iter(limit.values())) for bar, limit in (kind(kind_name).get('bars') or {}).items()}


# the facts about a run itself, never kept from an earlier run
RUN_KEYS = ('measured_on', 'effort', 'evidence', 'probe_version', 'prompt_sha256', 'phases', 'partial', 'kept_from')


def _empty(value: Any) -> bool:
    return value is None or (isinstance(value, Mapping) and all(v is None for v in value.values()))


def record_measure(model: str, kind_name: str, figures: Mapping[str, Any], *, root: Path | None = None) -> Path:
    """The one write of catalogue/measured.json, for the measurement runs only (the speed probe after a paid run):
    the figures of one model and kind replace the earlier ones. A figure this run did not measure (a run of the
    first-word phase only has no decision) keeps the earlier run's value at the same effort, and `kept_from` names
    that run's date and evidence for it; at another effort nothing is kept. A fake run, a run without a date or
    evidence, a model outside models.json or a kind that does not exist is refused."""
    if figures.get('fake'):
        raise ValueError('a fake run is never a measure')
    if not figures.get('measured_on') or not figures.get('evidence'):
        raise ValueError('a measure names its date and its evidence')
    cat = default() if root is None else Catalogue.load(root)
    if cat.entry(model) is None:
        raise NotConfiguredError('this model is not in the catalog', model=model)
    cat.kind(kind_name)
    doc = _catalogue_file('measured', root)
    per = doc.setdefault('models', {}).setdefault(str(model), {})
    old, new = per.get(kind_name) or {}, {k: v for k, v in figures.items() if k != 'kept_from'}
    if old and old.get('effort') == new.get('effort'):
        kept = {}
        for key, value in old.items():
            if key not in RUN_KEYS and not _empty(value) and _empty(new.get(key)):
                new[key] = value
                kept[key] = (old.get('kept_from') or {}).get(key) or {'measured_on': old.get('measured_on'),
                                                                       'evidence': old.get('evidence')}
        if kept:
            new['kept_from'] = kept
    per[kind_name] = new
    path = (root or CATALOGUE) / 'measured.json'
    path.write_text(json.dumps(doc, indent=2) + '\n', encoding='utf-8', newline='\n')
    if root is None:
        default.cache_clear()
    return path
