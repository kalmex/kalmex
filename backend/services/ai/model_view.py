"""What the two model screens show: the quick
select in the chat composer and the full menu in Settings (AI models) both read this one view (GET /models) and write
only through the routes of routers/models.py. Neither keeps its own list of models.

    build(cat, inputs, *, shown, honoured, chat, chat_state, retiring, on) -> dict     pure: no database, nothing read

`inputs`: per kind shown, the one read of the model setting (selection.Inputs, the same read every request makes), so
the screens show exactly what the reader decides: the value of each level, the model a request of this person in this
chat runs on and what was skipped, and for each model whether this person may save it at each level (the write routes'
own check, selection.refusal). Warnings come from catalog.warnings against what would run without the choice (design
6.1): for a chat's pick, the model this person's request runs on without it; for a person's default, the business
default (else Kalmex's recommendation); for the business default, Kalmex's recommendation.

`moved`: the notices of the mover that this person may read and has not closed
(a setting it cleared because its provider retired the model: their own chat picks and default, the business default
for the managers), each with the model that runs instead now; and, for a kind that runs on Kalmex's own pick, a
recommended model skipped because it was retired (Kalmex's pick moved by the resolve order itself), said while the
catalogue still names it.

The catalogue is public to the workspace. Only held providers get selection rows. A kind whose setting no runtime reader honours
yet (its `models.<kind>` registry key is not live) is shown with the model Kalmex picks and no control: a choice that
nothing reads is never offered (the class of S10)."""
from __future__ import annotations

import logging
from datetime import date
from typing import Any, Mapping

from services.ai import catalog, selection

logger = logging.getLogger(__name__)

LEVELS = ('chat', 'person', 'business')


def _held(inputs: selection.Inputs) -> list[str]:
    from services.ai import router
    return [p for p in router.PROVIDER_ORDER if router.KEY_NAMES.get(p) in inputs.key_names]


def _without(inputs: selection.Inputs, levels) -> selection.Inputs:
    """The same read with the values of these levels taken out: what would run without them."""
    values = {k: (None if k in levels else v) for k, v in inputs.values.items()}
    return selection.Inputs(role=inputs.role, chat_author=inputs.chat_author, values=values,
                            allowance=inputs.allowance, key_names=inputs.key_names, listed=inputs.listed,
                            lists=inputs.lists, answer_models=inputs.answer_models, refused=inputs.refused)


def _levels(inputs: selection.Inputs, chat: str | None) -> list[str]:
    """The levels this person may write: this chat's pick (its author only), their own default, the business default
    (owners and admins)."""
    out = ['chat'] if chat and inputs.chat_author else []
    out.append('person')
    if not inputs.limited:
        out.append('business')
    return out


def _row(cat: catalog.Catalogue, model: str, kinds, on: date) -> dict:
    entry = cat.entry(model) or {}
    price = cat.prices_on(model, on) or {}
    return {
        'id': model, 'label': entry.get('label'), 'provider': entry.get('provider'), 'class': cat.class_of(model, on),
        'status': entry.get('status'), 'image_input': bool(entry.get('image_input', True)), 'context_tokens': entry.get('context_tokens'),
        'prices': {'input': price.get('input'), 'output': price.get('output')} if price else None,
        'good_for': (entry.get('good_for') or {}).get('text'),
        'best_at': list(cat.best_at(model) or ()) or None,
        'cost': {k: cat.typical_cost(model, k, on) for k in kinds},
        'speed': {k: cat.speed(model, k) for k in kinds},
        'measured_on': {k: (cat.measured(model, k) or {}).get('measured_on') for k in kinds},
        'provisional': {k: cat.typical_usage(k)[1] for k in kinds},
    }


def chat_default(kind: str, inputs: selection.Inputs, *, cat=None, on=None) -> str | None:
    """The model inherited by a chat without a pick, both when showing and when changing the default."""
    return selection.decide(kind, _without(inputs, ('chat',)), cat=cat, on=on).model


def _kind(cat: catalog.Catalogue, kind: str, inputs: selection.Inputs, models: list[str], *, honoured: bool,
          chat: str | None, chat_state: Mapping | None, retiring: Mapping, on: date, refused_keys: Mapping,
          lead: selection.Choice | None = None) -> dict:
    spec = cat.kind(kind)

    def runs(given):                                        # as a request decides it, the conversation's model included (selection.FOLLOWS)
        choice = selection.decide(kind, given, cat=cat, on=on)
        return selection.following(choice, lead, cat=cat) if lead is not None else choice
    resolved = selection.with_refusals(runs(inputs), refused_keys, cat=cat)
    kalmex, skipped = selection.recommendation(kind, inputs, cat=cat, on=on)
    follows = None
    if lead is not None:
        free = runs(_without(inputs, LEVELS))
        follows = {'kind': selection.FOLLOWS[kind], 'model': lead.model, 'can': free.layer == 'conversation'}
        kalmex = free.model
    retired_picks = [m for _, m, why in skipped if why == 'retired']
    if not honoured:
        # nothing reads this kind's setting yet: the model that runs it is Kalmex's rated pick (ratings.json, the same
        # picks the running code holds until its reader moves onto the setting), named, never chosen here
        held = set(_held(inputs))
        kalmex = next((m for m in cat.recommended(kind) if cat.provider_of(m) in held), None)
    levels = _levels(inputs, chat) if honoured else []
    # what would run without the choice at each level (design 6.1)
    reference = {
        'chat': runs(_without(inputs, ('chat',))).model,
        'person': runs(_without(inputs, ('chat', 'person'))).model,
        'business': kalmex,
    }
    rows, untried = {}, set()
    for model in models:
        why = selection.why_not(model, kind, inputs, cat=cat)
        readiness = cat.readiness(model, kind, on)
        refused = {level: selection.refusal(kind, model, level, inputs, cat=cat, on=on) for level in levels}
        warn = {level: cat.warnings(kind, model, reference[level], on=on, listed=retiring.get(model),
                                    chat=chat_state if level == 'chat' else None) for level in levels}
        rows[model] = {'why': why, 'ready': readiness.ready, 'refused': refused, 'warnings': warn}
        if str(readiness.reason or '').startswith('not_measured') and cat.entry(model).get('status') == 'current':
            untried.add(model)      # of the right class and only not measured yet: offered with its warning, never hidden
    want = spec.get('quick_select')
    quick = [m for m in models if want and 'chat' in levels and rows[m]['why'] is None
             and (rows[m]['ready'] or m in untried)
             and rows[m]['refused'].get('chat') is None] if honoured else []
    return {
        'kind': kind, 'honoured': honoured, 'quick': want, 'levels': levels,
        'values': {level: inputs.values.get(level) for level in LEVELS},
        'recommended': kalmex, 'reference': reference, **({'follows': follows} if follows else {}),
        'resolved': {'model': resolved.model, 'layer': resolved.layer, 'dropped': resolved.dropped_list()},
        'rows': rows, 'quick_models': quick,
        # Kalmex's own pick skipped because its provider retired it (M5): said while this kind runs on Kalmex's pick
        'retired_picks': retired_picks if honoured and resolved.layer == 'kalmex' else [],
    }


def moved(cat: catalog.Catalogue, kinds: list[dict], notices, *, chat: str | None = None) -> list[dict]:
    """The mover's notices this person sees (design 3.5), each with what runs its kind now: the model of the next
    level of the resolve order once the level was cleared (the `reference` of that level: without a chat pick, the
    person's default and so on, design 6.1); then Kalmex's own pick moved off a retired model. Only kinds shown."""
    by_kind = {k['kind']: k for k in kinds}
    out = []
    for n in notices or ():
        k = by_kind.get(n.get('kind'))
        level = n.get('level')
        if k is None or level not in LEVELS:
            continue
        chat_id = str(n['chat_id']) if n.get('chat_id') else None
        out.append({'id': str(n.get('id')), 'level': level, 'kind': k['kind'], 'model': n.get('model'),
                    'label': (cat.entry(n.get('model')) or {}).get('label'), 'provider': n.get('provider'),
                    'chat': chat_id, 'here': bool(chat and chat_id == chat),
                    'now': (k.get('reference') or {}).get(level), 'moved_at': n.get('moved_at')})
    for k in kinds:
        for model in k.get('retired_picks') or ():
            out.append({'id': None, 'level': 'kalmex', 'kind': k['kind'], 'model': model,
                        'label': (cat.entry(model) or {}).get('label'), 'provider': cat.provider_of(model),
                        'chat': None, 'here': False, 'now': (k.get('resolved') or {}).get('model'), 'moved_at': None})
    return out


NOT_MEASURED = {'status': 'not_measured_yet'}


def measured_models(client, workspace: str) -> dict | None:
    """What this business's own finished calls measured per model (rpc kalmex_model_measurements, with the person's own
    token): status measured with calls, median_seconds and median_usd of a whole call (a chat reply or a work step, not
    the time to the first word), or not_measured_yet. None when the read failed: the screens then say nothing about it."""
    try:
        got = client.rpc('kalmex_model_measurements', {'p_user': workspace}).execute().data
    except Exception as exc:  # noqa: BLE001 - the menu is shown without the measured figures, never with invented ones
        logger.warning('the measured model figures were not read: %s', type(exc).__name__)
        return None
    return dict(got) if isinstance(got, dict) else None


def moved_notices(client, workspace: str) -> list[dict]:
    """The mover's notices this person has not closed, read with the person's own token: the row rules give them
    their own and, to the managers, the business default's (kalmex_model_moves)."""
    return (client.table('kalmex_model_moves').select('id,level,kind,model,provider,chat_id,moved_at')
            .eq('user_id', workspace).is_('seen_at', 'null').order('moved_at', desc=True).limit(20)
            .execute().data or [])


def build(cat: catalog.Catalogue, inputs: Mapping[str, selection.Inputs], *, shown, honoured, chat: str | None = None,
          chat_state: Mapping | None = None, retiring: Mapping | None = None, on: date | None = None,
          notices=None, measured: Mapping | None = None, refused: Mapping | None = None) -> dict:
    """The view of GET /models. `inputs`: kind -> its one read; `shown`: the kinds this deployment shows (in order);
    `honoured`: the kinds a runtime reader honours; `chat_state`: the chat's last reply ({'age_seconds',
    'input_tokens', 'model'}) for the switching cost; `retiring`: model -> {'status': 'retiring', 'retires_on'};
    `measured`: model -> its whole-call figures of this business (measured_models), None when they could not be read; `refused`:
    provider -> rejected or no_credit, what the company last said about the key: the reason a chosen model is skipped."""
    on = on or date.today()
    retiring = dict(retiring or {})
    first = next(iter(inputs.values()), None) or selection.Inputs()
    held = _held(first)
    models = [m for m in cat.models if cat.provider_of(m) in held]
    kinds = [k for k in shown if k in inputs]
    from services.ai import router
    leads = {k: selection.decide(k, inputs[k], cat=cat, on=on) for k in set(selection.FOLLOWS.values()) if k in inputs}
    shown_kinds = [_kind(cat, k, inputs[k], models, honoured=k in honoured, chat=chat, chat_state=chat_state,
                         retiring=retiring, on=on, refused_keys=refused or {}, lead=leads.get(selection.FOLLOWS.get(k))) for k in kinds]
    return {
        'role': first.role, 'manages': not first.limited, 'chat': chat, 'chat_author': bool(chat and first.chat_author),
        # held: the key is there. One whose company just refused it is left out of the read for a while, but it is still there (its word
        # goes when the key changes): the window says "No credit" then, not "Add key"
        'providers': [{'provider': p, 'name': router.PROVIDER_NAMES.get(p, p), 'held': p in held or p in (refused or {})}
                      for p in router.PROVIDER_ORDER],
        'kinds': shown_kinds,
        'moved': moved(cat, shown_kinds, notices, chat=chat),
        'models': [{**_row(cat, m, kinds, on), **({'measured': measured.get(m) or NOT_MEASURED} if measured is not None else {})}
                   for m in cat.models if cat.provider_of(m) in router.PROVIDER_ORDER],
        'chat_state': {'age_seconds': chat_state.get('age_seconds'), 'model': chat_state.get('model')}
        if chat_state else None,
        'on': on.isoformat(),
    }


def chat_state(client, workspace: str, chat: str, *, now=None) -> dict | None:
    """The chat's last answered reply as the switching cost needs it (design 6.2): how long ago it was answered, the
    model of its last call (its cache is the warm one) and that call's measured input tokens: one reply's context.
    A reply may take several calls (lookup rounds, a retry), each written on its own ledger row, and each later one
    already holds the earlier input, so the rows are never added up (S10 - MODEL-SELECTOR-M4-FIX, M-2). None: no
    answered reply, or its tokens were not recorded."""
    from datetime import datetime, timezone
    rows = (client.table('kalmex_requests').select('id,answered_at').eq('user_id', workspace)
            .eq('conversation_id', chat).not_.is_('answered_at', 'null').order('answered_at', desc=True)
            .limit(1).execute().data or [])
    if not rows:
        return None
    ledger = (client.table('kalmex_usage_ledger').select('model,units,reserved_at').eq('user_id', workspace)
              .eq('build', f"turn:{rows[0]['id']}").eq('feature', 'conversation').execute().data or [])
    calls = [r for r in ledger if int((r.get('units') or {}).get('input_tokens') or 0) > 0 and r.get('model')]
    if not calls:
        return None
    last = max(calls, key=lambda r: str(r.get('reserved_at') or ''))
    at = datetime.fromisoformat(str(rows[0]['answered_at']).replace('Z', '+00:00'))
    age = ((now or datetime.now(timezone.utc)) - at).total_seconds()
    return {'age_seconds': max(0.0, age), 'input_tokens': int(last['units']['input_tokens']), 'model': last['model']}


def retiring_models(client, workspace: str) -> dict[str, dict]:
    """The models the provider lists of this business mark retiring, with the announced date (W7)."""
    rows = (client.table('ai_provider_models').select('model,retires_on').eq('user_id', workspace)
            .eq('status', 'retiring').execute().data or [])
    return {r['model']: {'status': 'retiring', 'retires_on': r.get('retires_on')} for r in rows}


def to_inputs(got: Any) -> selection.Inputs:
    return got if isinstance(got, selection.Inputs) else selection.Inputs.of(got)
