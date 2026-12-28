"""Build the model column for previous-release rows in database compatibility tests."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Mapping

from services.ai import catalog
from services.ai.selection import Choice, _choice, effort, refusal

WORK_KINDS = ('jobs', 'search')
INSIDE_WORK = ('search',)


def _stored(choice: Choice) -> dict:
    return {'model': choice.model, 'effort': choice.effort, 'layer': choice.layer, 'chosen': choice.chosen,
            'dropped': choice.dropped_list()}


def for_work(choose: Callable[[str], Choice], *, work_kind: str = 'long') -> dict:
    """routing.work of a new work item: `choose(kind)` is the one reader (resolve) for this person in this chat."""
    job = choose('jobs')
    out = {'option': f'{job.model}@{job.effort}' if job.model and job.effort else job.model, **_stored(job)}
    if job.local is not None and not job.local.setup.cloud_fallback:
        # the work runs on the person's own model and they did not allow a cloud model: no web search and no cloud call at all
        # (E6 point 6); the work says what it could not do
        search = Choice('search', None, dropped=(('local', '', 'cloud_not_allowed'),))
        out['search'] = _stored(search)
        return out
    search = choose('search')
    if work_kind in ('quick', 'think') and search.layer in (None, 'kalmex') and search.inputs is not None:
        from services.brain import estimate

        fixed = estimate.search_route(work_kind)['model']
        if fixed != search.model and refusal('search', fixed, 'person', search.inputs) is None:
            # Short work can use its bounded search model if the member may use it in an ordinary search.
            search = _choice('search', fixed, 'allowance', list(search.dropped), catalog.default(), search.inputs)
    out['search'] = _stored(search)
    return out


@dataclass(frozen=True)
class WorkModels:
    """The models a work item runs on: its own column kalmex_work_items.models
    ({jobs, search}: each {model, effort, layer}), written only by the leased delegate
    (kalmex_request_outcome_v4) after the database checked each model for the request's author. An item without it
    (created any other way) runs nothing."""
    models: Mapping

    @classmethod
    def of(cls, item: Mapping | None) -> 'WorkModels':
        got = (item or {}).get('models')
        return cls(dict(got) if isinstance(got, Mapping) else {})

    @property
    def stored(self) -> bool:
        return bool(self.models)

    def choice(self, kind: str) -> Choice:
        """The item's choice of one kind; no stored value is a choice without a model (nothing runs)."""
        row = (self.models.get(kind) or {}) if kind in WORK_KINDS else {}
        model = row.get('model') if isinstance(row, Mapping) else None
        if not isinstance(model, str) or not model:
            return Choice(kind, None)
        if kind == 'jobs' and model.startswith('local:') and row.get('layer') == 'local':
            # the author's own model (E6 point 6): not in the catalogue by design; whether it may run is read again, as the
            # call starts (local_models.job_ready), and the search kind never takes one
            return Choice(kind, model, 'local', None, 'local')
        cat = catalog.default()
        if cat.entry(model) is None or cat.cannot(model, kind) is not None:
            # never a model the catalogue does not know for the kind, whatever the stored value says
            return Choice(kind, None, dropped=(('stored', model, 'cannot_do'),))
        # the effort is the kind's, fitted to the model (never a stored or a caller's value)
        return Choice(kind, model, cat.provider_of(model), effort(model, kind, cat), row.get('layer'))

    @classmethod
    def from_routing(cls, routing_work: Mapping | None) -> 'WorkModels':
        """The column's shape of what for_work resolved (the database writes the same from routing.work)."""
        w = dict(routing_work or {})
        return cls({'jobs': {'model': w.get('model'), 'effort': w.get('effort'), 'layer': w.get('layer')},
                    **{k: {'model': (w.get(k) or {}).get('model'), 'layer': (w.get(k) or {}).get('layer')}
                       for k in INSIDE_WORK}})
