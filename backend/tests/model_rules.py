"""The rules the files of the model catalogue (services/ai/catalogue, services/ai/models.json) are held to. The product reads the files and
never checks them; the tests and the maintainers' guard do."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from services.ai.catalog import BAR_VALUES, COMPUTED

CLASSES = ('light', 'heavy')


def problems(cat) -> list[str]:
    """Every place the files disagree with each other (empty: consistent)."""
    out = []
    kinds = set(cat.kinds())

    def typed(where: str, node: Any) -> None:
        if isinstance(node, Mapping):
            for k, v in node.items():
                if k in COMPUTED:
                    out.append(f'{where}: {k!r} is typed; class, kinds and readiness are computed, never written')
                typed(f'{where}.{k}', v)
        elif isinstance(node, list):
            for v in node:
                typed(where, v)
    typed('models.json models', cat.models)
    typed('models.json providers', cat.providers)
    typed('measured.json', cat.measured_doc.get('models') or {})
    typed('ratings.json', {k: v for k, v in cat.ratings.items() if k != 'about'})
    for kind, spec in cat.kinds_doc['kinds'].items():
        if spec.get('quick_select') not in (None, *CLASSES):
            out.append(f'kinds.json {kind}: quick_select {spec.get("quick_select")!r} is not light, heavy or null')
        for bar in spec.get('ready_needs') or ():
            if bar not in (spec.get('bars') or {}) or bar not in BAR_VALUES:
                out.append(f'kinds.json {kind}: readiness needs the bar {bar!r}, which it does not define')
        for bar, limit in (spec.get('bars') or {}).items():
            if set(limit) - {'at_least', 'at_most'} or not limit:
                out.append(f'kinds.json {kind}: bar {bar!r} is neither at_least nor at_most')
    for model, per in (cat.measured_doc.get('models') or {}).items():
        if cat.entry(model) is None:
            out.append(f'measured.json: {model!r} is not a model of models.json')
        for kind, figures in per.items():
            if kind not in kinds:
                out.append(f'measured.json {model}: {kind!r} is not a kind of work')
            if figures.get('fake'):
                out.append(f'measured.json {model} {kind}: a fake run is never a measure')
            if not figures.get('measured_on') or not figures.get('evidence'):
                out.append(f'measured.json {model} {kind}: no measured_on date or evidence')
    for kind in (cat.rules.get('ready_by_rating') or {}).get('kinds') or ():
        if kind not in kinds:
            out.append(f'rules.json ready_by_rating: {kind!r} is not a kind of work')
    for kind, per in (cat.ratings.get('recommended') or {}).items():
        if kind not in kinds:
            out.append(f'ratings.json recommended: {kind!r} is not a kind of work')
        for provider, models in per.items():
            for model in models:
                if cat.provider_of(model) != provider or cat.entry(model) is None:
                    out.append(f'ratings.json recommended {kind}: {model!r} is not a model of {provider}')
    for kind, per in (cat.ratings.get('tried') or {}).items():
        if kind not in kinds:
            out.append(f'ratings.json tried: {kind!r} is not a kind of work')
        for provider, row in per.items():
            if provider not in cat.providers:
                out.append(f'ratings.json tried {kind}: {provider!r} is not a provider')
            if row.get('tried') and not (row.get('date') and row.get('evidence')):
                out.append(f'ratings.json tried {kind} {provider}: a switch that is on names its date and evidence')
    return out


# two models that are no longer current and still answer a chat where somebody chose them
OLDER = ('claude-fable-5-1', 'claude-opus-4-5')


def chat_models(cat) -> tuple:
    """The models a chat may run on: the ones of a paid provider that are current (or one of OLDER), have prices and can do the
    conversation's needs (tools, streaming, context: `cannot`). The begin trip's list (kalmex_private.front_settings) follows it.
    A model that is not in models.json is never in it."""
    out = []
    for model, entry in cat.models.items():
        if (not (entry.get('status') == 'current' or model in OLDER) or cat.free(model) or not entry.get('prices')
                or cat.cannot(model, 'conversation') is not None):
            continue
        out.append(model)
    return tuple(out)
