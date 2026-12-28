"""The business's connected accounts as the one brain knows them (feature 5.1 on the agent runtime).

The brain's rule is that code never writes a reply, so a connection that needs attention reaches the turn as a fact
and the model says it in its own words:

  - `facts(workspace_id)`: every connection of the business that is not connected (it needs reconnecting, or it
    shows a problem), read with the turn's other state and put in the turn's context block (`connections`), each
    with the sentence of docs/evidence/s23/STATES.md (services/connectors/chat.py `sentence`) as its fact;
  - `problem(exc, workspace_id, service)`: a tool that met such a connection at use (services/agent/connectors.py,
    the mail tools): the same sentence as the tool's result, and the notice the chat shows with the reply
    (metrics.connection_notices: a Reconnect button for lost access only; a problem or an unreachable provider is
    said in words, because signing in again does not fix it).

A read that could not be done is never an empty result: the sentence says so.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

NOT_EMPTY = ' This is not an empty result.'


def _kind(status: str) -> str:
    return 'needs_reconnect' if status == 'needs_reconnect' else 'unavailable'


def facts(workspace_id: str | None) -> list[dict]:
    """The connections of the business that need attention now, as facts for the turn (blocking: run in a thread).
    No provider is called: the state is the one the scheduled check and the last use stored."""
    if not workspace_id:
        return []
    from services.connectors import chat, flow, registry, store
    try:
        if not flow.flag_on(workspace_id):
            return []
        rows = store.rows(workspace_id)
    except Exception as exc:  # noqa: BLE001 - unreadable: the turn goes on, and a tool still checks at use
        logger.debug('connections unreadable for a turn: %s', type(exc).__name__)
        return []
    out, lang = [], None
    for r in rows:
        # each service by its own state (base.service_state): the services that share one state share one fact
        try:
            a = registry.adapter(r.get('provider'))
        except KeyError:
            continue
        groups: dict[tuple, list] = {}
        for service in r.get('services') or []:
            if service in a.services:
                state = a.service_state(r, service)
                if state[0] in ('needs_reconnect', 'error'):
                    groups.setdefault(state, []).append(service)
        for (status, reason, detail), services in groups.items():
            lang = lang or chat.language(workspace_id)
            item = {**store.info(dict(r, status=status, status_reason=reason, status_detail=detail)).as_dict(),
                    'kind': _kind(status)}
            out.append({'connection': r.get('label') or '', 'provider': r.get('provider') or '', 'services': services,
                        'state': item['kind'],
                        'fact': chat.sentence(item, lang, services[0] if len(services) == 1 else '')})
    return out


def problem(exc: Exception, workspace_id: str, service: str) -> tuple[str, dict] | None:
    """(the sentence for the model, the chat's notice) for a connection error met at use, or None when the error
    names no connection (nothing connected for this service)."""
    from services.connectors import chat
    from services.connectors.base import ConnectionNeedsReconnect
    info = getattr(exc, 'info', None)
    if info is None:
        return None
    kind = 'needs_reconnect' if isinstance(exc, ConnectionNeedsReconnect) else 'unavailable'
    notice = {**info.as_dict(), 'kind': kind, 'service': service}
    return chat.sentence(notice, chat.language(workspace_id), service) + NOT_EMPTY, notice
