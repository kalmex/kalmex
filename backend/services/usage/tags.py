"""What caused a charge: every ledger row carries its business, its feature, and the
specialist or the build (job) that caused it.

    from services.usage.tags import usage_tag
    with usage_tag(feature='weekly_report', specialist='analyst'):
        await ai.complete(request)            # the meter tags this call with both

Inside a request the feature defaults to the route and the specialist to "conversation"; inside a background
job the feature defaults to the job's kind and the build to the job.
`optional` says whether the work pauses at the spending cap (services/usage/policy.py decides when no one
said): a person's own request never pauses, background work does unless its kind is in NEVER_PAUSE.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

_tags: ContextVar[dict] = ContextVar('kalmex_usage_tags', default={})


@contextmanager
def usage_tag(feature: str | None = None, specialist: str | None = None, build: str | None = None,
              optional: bool | None = None):
    merged = dict(_tags.get())
    for key, value in (('feature', feature), ('specialist', specialist), ('build', build), ('optional', optional)):
        if value is not None:
            merged[key] = value
    token = _tags.set(merged)
    try:
        yield merged
    finally:
        _tags.reset(token)


def explicit() -> dict:
    return dict(_tags.get())


def _person_tag() -> str:
    """person:<id> of the signed-in person of this request ('' when none is known)."""
    try:
        from services.tenancy import current_workspace
        ctx = current_workspace()
        person = getattr(ctx, 'person_id', None) if ctx is not None else None
    except Exception:  # noqa: BLE001
        person = None
    return f'person:{person}' if person else ''


def resolve() -> dict:
    """The tags of a call made now: explicit ones first, then what the running code is."""
    from services.usage.policy import never_pauses
    tags = explicit()
    feature, specialist, build, optional = (tags.get('feature'), tags.get('specialist'), tags.get('build'),
                                            tags.get('optional'))
    job = None
    try:
        from services.background.context import current_job
        job = current_job()
    except Exception:
        job = None
    route = ''
    try:
        from services.supabase_client import _request_access
        access = _request_access.get()
        route = getattr(access, 'route', '') or '' if access is not None else ''
    except Exception:
        route = ''
    if job is not None:
        feature = feature or str(job.get('kind') or 'job')
        build = build or f"job:{job.get('id')}"
        if optional is None:
            optional = not bool(job.get('essential')) and not never_pauses(feature)
    elif route:
        feature = feature or f'request:{route}'
        specialist = specialist or 'conversation'
        # a person's own request, outside a turn, a receipt or a job: the charge is theirs to read, nobody else's
        # (the ledger's read rule, 20261114100000); never the business's shared work
        build = build or _person_tag()
        if optional is None:
            optional = False            # a person is waiting for this answer
    else:
        feature = feature or 'platform'
        specialist = specialist or 'system'
        if optional is None:
            optional = False
    if not specialist and not build:
        specialist = 'unnamed'
    return {'feature': str(feature)[:200], 'specialist': str(specialist or '')[:120], 'build': str(build or '')[:200],
            'optional': bool(optional)}
