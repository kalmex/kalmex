"""The one reader of the model setting: which
model runs one request of one kind of work, for one person in one chat.

    resolve(kind, *, client, workspace, chat=None) -> Choice      every request, where the decision is made
    decide(kind, inputs) -> Choice                                pure: the order of 5.2 over what the database gave
    refusal(kind, model, level, inputs) -> str | None             the same checks for a write (the routes, 5.5)
    current(kind, chat=...) -> Choice                             one search: the item's inside
                                                                  work, else resolved now (M3)
    handover(choice, failed) -> Choice                            the model a request hands over to when its
                                                                  model paused (M5, design Part 8)

The order (design 5.2), for one request of kind K by person P in chat C:
  1. this chat's quick pick (level chat), only C's author's own, if allowed for P (5.3)
  2. P's own default (level person), if allowed
  3. the business default (level business): always allowed, the managers set it
  4. Kalmex's recommendation: the first of the catalogue's `recommended[K]` (catalogue/ratings.json, provider order)
     that can run here and is ready for K (catalog.readiness); a company that last refused its key or had no credit comes
     after the others. When none of them can run here, the first other model of the kind's own class that can
At every level the candidate must also be able to do K (catalog.cannot) and run now (router.Availability.can_run: a key
held, listed, not retired, priced); for the conversation also be a model its begin trip accepts (the database's list,
until the contract slice M6 removes it). A candidate that fails is skipped and the skip is kept (`dropped`: its layer,
model and reason), so the reply can name it.

When the provider pauses (S10 - MODEL-SELECTOR-M5, design Part 8; services/ai/pauses.py): a model that paused is
skipped for a minute in this process (`paused`, reason `paused`) for the kinds that hand over (rules.json
`pauses.handover_kinds`), unless skipping it leaves no model at all (then it is tried anyway: a skip that only fails
the request helps nobody). A request whose model pauses while it runs hands over (`handover`): the same order again
over the same one read, without the models that paused, to a model of the same class as the one that paused (a reply
never hands over to a heavy model), within the person's allowance, Kalmex's recommendation of another provider first.

How members are limited (5.3), checked when the request runs, never only when the pick was saved: owners and admins
are not limited; a member's pick must pass the business's allowance for K:
`only_default` (also the rule while the business set none, the owner's ruling of 25 Nov 2026) nothing but what the
business default gives, `default_or_cheaper` a model whose typical cost for K is not higher than the reference's (an
unknown cost is never cheaper), `any` every model that can run, `list` the ticked models. The role is the database's
answer for the signed-in person (kalmex_private.my_role), never a field of a request.

Effort is the kind's (catalogue/kinds.json `effort`), fitted to what the model offers; never a person's choice.

The inputs come from ONE database round trip with the person's own token (kalmex_model_choice_inputs): the three
levels' values this person may read, the allowance, the role, the names of the provider keys held (never a value), the
provider list's status of the candidate models and, for the conversation, the begin trip's list. A caller that holds
the chat's record passes its `model_choice_inputs` as `read` (the memory record of the tests keeps the same rules).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, Callable, Mapping, Sequence

from services.ai import catalog

LEVELS = ('chat', 'person', 'business')
LAYERS = LEVELS + ('kalmex', 'allowance')
MODES = ('only_default', 'default_or_cheaper', 'any', 'list')
NO_ALLOWANCE = 'only_default'          # the owner's ruling of 25 Nov 2026: before he sets anything
MANAGERS = ('owner', 'admin')
# the routing record's `chosen`: who chose the model that ran
CHOSEN = {'chat': 'chosen_by_person', 'person': 'chosen_by_person', 'business': 'chosen_by_business', 'kalmex': None}
FUNCTION = 'kalmex_model_choice_inputs'


@dataclass(frozen=True)
class Choice:
    """The model one request of `kind` runs on (None: no model can run here), its provider and effort, the layer that
    gave it, and every candidate skipped on the way with why: ((layer, model, reason), ...)."""
    kind: str
    model: str | None
    provider: str | None = None
    effort: str | None = None
    layer: str | None = None
    dropped: tuple = ()
    # the one read this choice was decided over (Inputs), kept so a handover decides again without a second read
    inputs: Any = field(default=None, compare=False, repr=False)
    # a person's own model on their computer (services/ai/local_models.Ready) when the choice is that; None otherwise
    local: Any = field(default=None, compare=False, repr=False)

    @property
    def chosen(self) -> str | None:
        """The routing record's `chosen` for this layer (None: Kalmex's recommendation)."""
        return CHOSEN.get(self.layer or '')

    def dropped_list(self) -> list[dict]:
        return [{'layer': layer, 'model': model, 'reason': reason} for layer, model, reason in self.dropped]


@dataclass
class Inputs:
    """What the one database read gave, as plain values."""
    role: str | None = None
    chat_author: bool = False
    values: dict = field(default_factory=dict)          # level -> model or None
    allowance: Mapping | None = None
    key_names: frozenset = frozenset()
    listed: frozenset = frozenset()                     # providers whose list was read at least once
    lists: dict = field(default_factory=dict)           # provider -> {model: status}
    answer_models: tuple | None = None                  # the conversation's begin trip's list (until M6)
    refused: frozenset = frozenset()                    # providers whose last word was that the key or the account is no good

    @classmethod
    def of(cls, got: Mapping | None) -> 'Inputs':
        got = dict(got or {})
        lists: dict = {}
        for row in got.get('lists') or ():
            provider, model, status = row
            lists.setdefault(str(provider), {})[str(model)] = str(status)
        answer = got.get('answer_models')
        return cls(role=got.get('role'), chat_author=bool(got.get('chat_author')),
                   values={level: got.get(level) for level in LEVELS}, allowance=got.get('allowance'),
                   key_names=frozenset(str(k) for k in got.get('keys') or ()),
                   listed=frozenset(str(p) for p in got.get('listed') or ()), lists=lists,
                   answer_models=tuple(answer) if answer is not None else None,
                   refused=frozenset(str(p) for p in got.get('refused') or ()))

    @property
    def limited(self) -> bool:
        """A member: their own picks are limited by the business's allowance (owners and admins are not)."""
        return self.role not in MANAGERS


def candidates(kind: str, cat: catalog.Catalogue | None = None) -> list[str]:
    """The catalogue's models that can do the kind: the only models whose list status the read asks for."""
    cat = cat or catalog.default()
    return [m for m in cat.models if cat.cannot(m, kind) is None]


def with_last_words(got: Mapping | None, workspace: str) -> dict:
    """The read, and which companies last refused the key or had no credit. The database leaves such a key out for a while only
    (no credit: 15 minutes) and then offers it again, so that a filled account is found: right for a model somebody chose, whose
    message goes on with another one if it is still empty. Kalmex's own pick has no reason to begin there, so it is told."""
    got = dict(got or {})
    if len(got.get('keys') or ()) > 1:
        from services.ai import health
        got['refused'] = sorted(p for p, said in health.read(str(workspace)).items() if said in health.KINDS.values())
    return got


def read_inputs(client, workspace: str, kind: str, chat: str | None = None, models: Sequence[str] = ()) -> dict:
    """The one round trip, with the caller's own client (its token decides what it may read)."""
    got = client.rpc(FUNCTION, {'p_user': str(workspace), 'p_kind': kind, 'p_chat': str(chat) if chat else None,
                                'p_models': list(models)}).execute().data
    return with_last_words(got, workspace)


def _availability(inputs: Inputs):
    """The router's view of what can run (router.Availability.can_run, its one rule), from the read's facts."""
    from services.ai import router
    keys = {p: name in inputs.key_names for p, name in router.KEY_NAMES.items()}
    lists = {p: (dict(inputs.lists.get(p) or {}) if p in inputs.listed else None) for p in router.PROVIDER_ORDER}
    lists = {p: ({m: {'status': s} for m, s in rows.items()} if rows is not None else None) for p, rows in lists.items()}
    return router.Availability('', keys, lists)


def why_not(model: str, kind: str, inputs: Inputs, *, cat: catalog.Catalogue | None = None,
            avail=None, paused: frozenset = frozenset()) -> str | None:
    """Why `model` cannot run `kind` here now (None: it can): cannot_do (the catalogue says it cannot do the kind, or
    does not know it), the router's reason (no_key, retired, not_listed, unpriced, unknown), not_answering (the
    conversation's begin trip does not accept it, until M6), paused (it paused a moment ago: the skip mark, M5)."""
    cat = cat or catalog.default()
    if cat.entry(model) is None or cat.cannot(model, kind) is not None:
        return 'cannot_do'
    if cat.entry(model).get('status') == 'retired':
        return 'retired'
    ok, reason, _ = (avail or _availability(inputs)).can_run(model)
    if not ok:
        return reason or 'unknown'
    if kind == 'conversation' and inputs.answer_models is not None and model not in inputs.answer_models:
        return 'not_answering'
    if model in paused:
        return 'paused'
    return None


def effort(model: str, kind: str, cat: catalog.Catalogue | None = None) -> str | None:
    """The kind's effort (kinds.json), where the model offers it; None: send none."""
    cat = cat or catalog.default()
    entry = cat.entry(model) or {}
    want = (entry.get('kind_effort') or {}).get(kind) or cat.kind(kind).get('effort')     # the model's own, where measured
    return want if want in (entry.get('efforts') or ()) else None


def recommendation(kind: str, inputs: Inputs, *, cat: catalog.Catalogue | None = None, on: date | None = None,
                   avail=None, paused: frozenset = frozenset(), handover_from: str | None = None,
                   allow: Callable[[str], bool] | None = None) -> tuple[str | None, list]:
    """Kalmex's recommendation (design Part 4): the first recommended model, in the catalogue's provider order, that
    can run here and is ready for the kind; and the recommended models skipped, with why. In a handover (design
    Part 8) another provider's recommendation comes before the paused model's own provider's, and only a model of
    the paused model's class can take over. `allow`: whether this person may run a candidate (the
    allowance); a candidate it refuses is skipped as not_allowed. When none of them can run (this key does not list the one
    model of its company, say), another model of the kind's class does: a key that works answers. A recommended model that
    only paused is waited for instead."""
    cat = cat or catalog.default()
    avail = avail or _availability(inputs)
    skipped = []
    order = list(cat.recommended(kind))
    if handover_from:
        gone = cat.provider_of(handover_from)
        order.sort(key=lambda m: cat.provider_of(m) == gone)        # stable: the catalogue's order otherwise
    want = cat.kind(kind).get('quick_select')

    def runs(model: str) -> str | None:
        why = why_not(model, kind, inputs, cat=cat, avail=avail, paused=paused)
        if why is None and not same_class(model, handover_from, cat=cat, on=on):
            why = 'other_class'
        return why or (None if allow is None or allow(model) else 'not_allowed')

    for no_good in (False, True):                       # a company whose last word was no comes after every model of the others
        for model in (m for m in order if (cat.provider_of(m) in inputs.refused) == no_good):
            why = runs(model)
            if why is None and not cat.ready_for(model, kind, on):
                why = 'not_ready'
            if why is None:
                return model, skipped
            skipped.append(('kalmex', model, why))
        if want and not any(why == 'paused' for _, _, why in skipped):
            for model in candidates(kind, cat):
                if (model not in order and (cat.provider_of(model) in inputs.refused) == no_good and cat.class_of(model, on) == want
                        and cat.tried(kind, cat.provider_of(model)) is not False and runs(model) is None):
                    return model, skipped
    return None, skipped


def given(kind: str, inputs: Inputs, *, cat: catalog.Catalogue | None = None, on: date | None = None,
          avail=None) -> str | None:
    # The business default as set, even when down. With no default, use the recommendation before pause skips.
    return inputs.values.get('business') or recommendation(kind, inputs, cat=cat, on=on, avail=avail)[0]


def allowed(model: str, kind: str, inputs: Inputs, reference: str | None, *, cat: catalog.Catalogue | None = None,
            on: date | None = None, instead_of: tuple[str, str, str] | None = None) -> bool:
    """May this person run `model` for the kind (5.3)? `reference`: what the business gives (its
    default, else Kalmex's recommendation)."""
    if not inputs.limited or (reference is not None and model == reference):
        return True
    cat = cat or catalog.default()
    rule = dict(inputs.allowance or {})
    mode = rule.get('mode') if rule.get('mode') in MODES else NO_ALLOWANCE
    if mode == 'any':
        return True
    if mode == 'list' and model in (rule.get('models') or ()):
        return True
    if mode == 'default_or_cheaper' and reference is not None:
        mine, theirs = cat.typical_cost(model, kind, on), cat.typical_cost(reference, kind, on)
        if mine is not None and theirs is not None and mine <= theirs:
            return True
    # Only the recommendation path supplies evidence of a business default dropped for no_key.
    return (mode == 'only_default' and reference is not None
            and instead_of == ('business', inputs.values.get('business'), 'no_key')
            and reference == inputs.values.get('business'))


def same_class(model: str, handover_from: str | None, *, cat: catalog.Catalogue | None = None,
               on: date | None = None) -> bool:
    """Outside a handover every class may run; in one, only the class of the model that paused (design Part 8: a reply
    never hands over to a heavy model). A class is computed from figures (design 3.3), never from a name."""
    if not handover_from:
        return True
    cat = cat or catalog.default()
    return cat.class_of(model, on) == cat.class_of(handover_from, on)


OWN = 'local:'                     # a pick that means the person's own model on their computer (local_models.kalmex_id)


def decide(kind: str, inputs: Inputs | Mapping, *, cat: catalog.Catalogue | None = None,
           on: date | None = None, paused: frozenset = frozenset(), handover_from: str | None = None) -> Choice:
    """The order of 5.2 over the read's inputs (pure: no database, nothing read). `paused`: models skipped as paused
    (M5); `handover_from`: the model that paused in this request (only its class may take over, M5)."""
    cat = cat or catalog.default()
    inputs = inputs if isinstance(inputs, Inputs) else Inputs.of(inputs)
    paused = frozenset(paused or ())
    avail = _availability(inputs)
    dropped: list = []
    reference = given(kind, inputs, cat=cat, on=on, avail=avail)
    for level in LEVELS:
        model = inputs.values.get(level)
        if not model:
            continue
        if level == 'chat' and not inputs.chat_author:
            continue
        if model.startswith(OWN):                       # the person's own model: its hook (resolve, `local`) was asked before this order
            continue
        why = why_not(model, kind, inputs, cat=cat, avail=avail, paused=paused)
        if why is None and not allowed(model, kind, inputs, reference, cat=cat, on=on):
            why = 'not_allowed'
        if why is None and not same_class(model, handover_from, cat=cat, on=on):
            why = 'other_class'
        if why is None:
            return _choice(kind, model, level, dropped, cat, inputs)
        dropped.append((level, model, why))
    instead_of = next((row for row in dropped if row[0] == 'business' and row[2] == 'no_key'), None)

    def allow(model: str) -> bool:
        return allowed(model, kind, inputs, reference, cat=cat, on=on,
                       instead_of=instead_of if handover_from is None else None)

    kalmex, kalmex_skipped = recommendation(kind, inputs, cat=cat, on=on, avail=avail, paused=paused,
                                            handover_from=handover_from, allow=allow)
    allowance_mode = (inputs.allowance or {}).get('mode')
    if kalmex is None and inputs.limited and allowance_mode in ('list', 'default_or_cheaper'):
        alternate = _cheapest_allowed(kind, inputs, reference, cat=cat, on=on, avail=avail, paused=paused,
                                      handover_from=handover_from)
        if alternate is not None:
            return _choice(kind, alternate, 'allowance', dropped + kalmex_skipped, cat, inputs)
    if kalmex is None:
        return Choice(kind, None, None, None, None, tuple(dropped + kalmex_skipped), inputs)
    # Kalmex's own pick skipped as paused is kept too: the reply names the model that was not answering
    said = [x for x in kalmex_skipped if x[2] == 'paused']
    # An explicit allowance can permit the recommendation after a different business-default failure.
    # Commit it through that allowance so it does not claim the database's no-key exception.
    layer = 'kalmex'
    if (inputs.limited and reference == inputs.values.get('business') and reference is not None
            and instead_of is None and kalmex != reference):
        layer = 'allowance'
    return _choice(kind, kalmex, layer, dropped + said, cat, inputs)


def _cheapest_allowed(kind: str, inputs: Inputs, reference: str | None, *, cat: catalog.Catalogue,
                      on: date | None, avail, paused: frozenset, handover_from: str | None) -> str | None:
    eligible = []
    for model in candidates(kind, cat):
        if (why_not(model, kind, inputs, cat=cat, avail=avail, paused=paused) is None
                and same_class(model, handover_from, cat=cat, on=on)
                and allowed(model, kind, inputs, reference, cat=cat, on=on)):
            cost = cat.typical_cost(model, kind, on)
            eligible.append((cost if cost is not None else float('inf'), model))
    return min(eligible)[1] if eligible else None


def _choice(kind: str, model: str, layer: str, dropped: list, cat: catalog.Catalogue, inputs=None) -> Choice:
    return Choice(kind, model, cat.provider_of(model), effort(model, kind, cat), layer, tuple(dropped), inputs)


FOLLOWS = {'search': 'conversation', 'jobs': 'conversation'}
"""The kinds without a model of their own until somebody picks one: the model of the conversation does that work too (owner,
25 Dec 2026: "as default make the chosen model to search the web"). A model that can not do it (one on this computer, Google's
while its search is switched off) leaves it to Kalmex's recommendation for the kind."""


def following(choice: Choice, lead: Choice, *, cat: catalog.Catalogue | None = None) -> Choice:
    """`choice` of a kind of FOLLOWS nobody chose a model for, on the conversation's model `lead` where that one can do the work."""
    cat = cat or catalog.default()
    if choice.layer not in (None, 'kalmex', 'allowance') or choice.inputs is None or not lead.model or lead.local:
        return choice
    if why_not(lead.model, choice.kind, choice.inputs, cat=cat, avail=_availability(choice.inputs)) is not None:
        return choice
    if choice.inputs.limited:                               # a member: their own pick only where this kind allows it too
        rule = (choice.inputs.allowance or {}).get('mode')
        given_to_them = lead.layer not in ('chat', 'person') and rule not in ('list', 'default_or_cheaper')
        if not given_to_them and not allowed(lead.model, choice.kind, choice.inputs, given(choice.kind, choice.inputs, cat=cat), cat=cat):
            return choice
    return replace(choice, model=lead.model, provider=lead.provider, effort=effort(lead.model, choice.kind, cat), layer='conversation')


def resolve(kind: str, *, client=None, workspace: str | None = None, chat: str | None = None,
            read: Callable[..., Mapping] | None = None, cat: catalog.Catalogue | None = None,
            on: date | None = None, paused: frozenset | None = None,
            local: Callable[[Inputs], Any] | None = None) -> Choice:
    """The model this request of `kind` runs on: one read (`read(kind, chat, models)`, else the database function with
    `client`), then the order of 5.2 around the models that paused a moment ago (the skip mark, for the kinds that
    hand over; a test may name them in `paused`).

    `local` (S118 LOCAL-MODEL-CHECK, the kinds conversation and, with Everything on, jobs, asked by the writer on a self-hosted install only): the
    person's own model on their computer, over the same read. It answers a Choice (their model, layer person: it
    passed the check on this computer and they switched it on), (model, reason) when their switch is on but the check no
    longer stands (the normal choice is made and the reply names the skipped model, `dropped`), or None (nothing
    changes: the order of 5.2 as before). It is never asked for the search kind: a web search never runs on it."""
    from services.ai import pauses
    cat = cat or catalog.default()
    cat.kind(kind)                                      # an unknown kind is refused before anything is read
    models = candidates(kind, cat)
    got = read(kind, chat, models) if read is not None else read_inputs(client, str(workspace), kind, chat, models)
    inputs = Inputs.of(got)
    skipped: tuple = ()
    if local is not None and kind in ('conversation', 'jobs'):
        mine = local(inputs)
        if isinstance(mine, Choice):
            return mine
        if isinstance(mine, tuple) and len(mine) == 2:
            skipped = (('person', mine[0], mine[1]),)
    if paused is None:
        paused = pauses.skipped() if kind in pauses.handover_kinds() else frozenset()
    choice = decide(kind, inputs, cat=cat, on=on, paused=frozenset(paused))
    if skipped:
        choice = replace(choice, dropped=skipped + tuple(choice.dropped))
    if choice.model is None and paused:
        # skipping the paused models leaves nothing that can answer: they are tried after all (a skip that only fails
        # the request helps nobody; the call itself then meets the pause, or finds it over)
        choice = decide(kind, inputs, cat=cat, on=on)
        if skipped:
            choice = replace(choice, dropped=skipped + tuple(choice.dropped))
    if kind in FOLLOWS and choice.layer in (None, 'kalmex', 'allowance'):
        choice = following(choice, resolve(FOLLOWS[kind], client=client, workspace=workspace, chat=chat, read=read, cat=cat, on=on,
                                           paused=paused if paused else None), cat=cat)
    return choice


def handover(choice: Choice, failed=(), *, cat: catalog.Catalogue | None = None, on: date | None = None) -> Choice:
    """The model a request hands over to when its model (`choice.model`) paused while it ran (design Part 8): the same
    order again over the request's own read (no second read), without `failed` (every model that paused in this
    request) and the models the skip mark holds; only a model of the paused model's class; at the chat and person
    levels only what the person may use (the allowance, as for any request). No model: a Choice without one, and the
    request fails with its plain line.

    An answer names every model of a company in `failed` when that company's account refused it (a pause names only the
    models that were asked). Its key then counts as not held, as in the read of the next message: this message gets the
    model the next one would get, and the choices skipped for it say `no_credit`."""
    from services.ai import pauses, router
    if choice.inputs is None or not choice.model:
        return Choice(choice.kind, None, dropped=choice.dropped)
    cat = cat or catalog.default()
    failed = frozenset(failed or ())
    avoid = failed | frozenset({choice.model}) | pauses.skipped()
    if choice.kind not in pauses.handover_kinds() or not _account_refused(choice.provider, failed, cat):
        return decide(choice.kind, choice.inputs, cat=cat, on=on, paused=avoid, handover_from=choice.model)
    refused = {p for p in router.KEY_NAMES if _account_refused(p, failed, cat)}
    left = replace(choice.inputs, key_names=choice.inputs.key_names - {router.KEY_NAMES[p] for p in refused})
    other = decide(choice.kind, left, cat=cat, on=on, paused=avoid)
    if other.model is None:                             # a model that paused a moment ago is worth a try when nothing else is left
        other = decide(choice.kind, left, cat=cat, on=on, paused=failed)
    return with_refusals(other, dict.fromkeys(refused, 'no_credit'), cat=cat)


def with_refusals(choice: Choice, said: Mapping[str, str], *, cat: catalog.Catalogue | None = None) -> Choice:
    """The choice with what each company said about its key (`said`: provider -> rejected or no_credit) as the reason of
    a skipped model: a refused key is left out of the read, so its models look like models without a key."""
    cat = cat or catalog.default()
    return replace(choice, dropped=tuple((layer, model, said.get(cat.provider_of(model), why) if why == 'no_key' else why)
                                         for layer, model, why in choice.dropped))


def _account_refused(provider: str | None, failed: frozenset, cat: catalog.Catalogue) -> bool:
    """Whether `failed` names every model of this company."""
    models = {m for m in cat.models if cat.provider_of(m) == provider}
    return bool(models) and models <= failed


def refusal(kind: str, model: str, level: str, inputs: Inputs | Mapping, *, cat: catalog.Catalogue | None = None,
            on: date | None = None) -> str | None:
    """Why a write of `model` at `level` for the kind is refused (None: it may be saved), by the same checks the
    reader runs: it can do the kind and run now, and for a member's own pick it is allowed. A refusal is one of
    cannot_do, no_key, retired, not_allowed, cannot_run (any other reason it cannot run now)."""
    cat = cat or catalog.default()
    inputs = inputs if isinstance(inputs, Inputs) else Inputs.of(inputs)
    avail = _availability(inputs)
    why = why_not(model, kind, inputs, cat=cat, avail=avail)
    if why in ('cannot_do', 'no_key', 'retired'):
        return why
    if why is not None:
        return 'cannot_run'
    if level != 'business':
        reference = given(kind, inputs, cat=cat, on=on, avail=avail)
        if not allowed(model, kind, inputs, reference, cat=cat, on=on):
            return 'not_allowed'
    return None


def choosable(kind: str, level: str, inputs: Inputs | Mapping, *, cat: catalog.Catalogue | None = None,
              on: date | None = None) -> list[str]:
    """The models a write at this level may name now (a refusal's list of what can be chosen)."""
    cat = cat or catalog.default()
    inputs = inputs if isinstance(inputs, Inputs) else Inputs.of(inputs)
    return [m for m in candidates(kind, cat) if refusal(kind, m, level, inputs, cat=cat, on=on) is None]


def current(kind: str, *, chat: str | None = None, client=None, workspace: str | None = None) -> Choice:
    if client is None:
        from services.supabase_client import get_supabase
        client = get_supabase()
    if workspace is None:
        from services.tenancy import current_workspace_id
        workspace = current_workspace_id()
    return resolve(kind, client=client, workspace=str(workspace), chat=chat)


# the request log's chosen_by (ai_request_log, kalmex_ai_request_record) for each layer of a choice
LOGGED = {'chat': 'request', 'person': 'request', 'business': 'job_type', 'kalmex': 'default', 'allowance': 'default',
          'conversation': 'default'}


def describe(choice: Choice, cat: catalog.Catalogue | None = None) -> dict:
    """A choice as the registry's read shows it (settings.models): the model, its label and provider, who chose it,
    and what was skipped."""
    cat = cat or catalog.default()
    return {'kind': choice.kind, 'model': choice.model,
            'label': (cat.entry(choice.model) or {}).get('label') if choice.model else None,
            'provider': choice.provider, 'layer': choice.layer, 'dropped': choice.dropped_list()}
