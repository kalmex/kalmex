"""What the last real call, or the free key check, said about a business's key, per provider (S10.33 part E3).

One home: the table ai_provider_health (migrations 20261215220000 and 20261215250000), one row per business and provider: the
last word (`ok` with its time, `rejected`, `no_credit`, `not_allowed`, `unreachable`), deleted only when the key changes (`clear`). `note` writes it from an error kind of services/ai/errors.py or
from the free check's status; `read` gives {provider: state} for services/ai/state.py. Recording never breaks the call it
follows: a database that cannot be reached leaves the old row, and the next call writes again."""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
FUNCTION = 'kalmex_ai_health_set'
KINDS = {'authentication': 'rejected', 'rejected': 'rejected', 'quota_exceeded': 'no_credit', 'no_credit': 'no_credit'}


def state_of(kind: str | None) -> str | None:
    """The stored word for an error kind or a check status, or None when the kind says nothing about the key (a timeout, a
    rate limit, a refusal of one request)."""
    return KINDS.get(kind or '')


WORDS = ('ok', 'rejected', 'no_credit', 'not_allowed', 'unreachable', 'clear')
FRESH_SECONDS = 900          # a call that worked refreshes the time of an 'ok' row at most this often


def note(workspace_id: str | None, provider: str, word: str) -> None:
    """word: one of WORDS ('ok' a call worked, 'clear' the key changed). Never raises."""
    if not workspace_id or provider not in ('anthropic', 'openai', 'google') or word not in WORDS:
        return
    try:
        from services.supabase_client import get_supabase
        get_supabase().rpc(FUNCTION, {'p_user': str(workspace_id), 'p_provider': provider, 'p_state': word}).execute()
    except Exception as exc:  # noqa: BLE001 - a record of health never fails a call
        logger.warning('provider health not recorded: %s', type(exc).__name__)


def note_error(workspace_id: str | None, provider: str, kind: str | None) -> None:
    word = state_of(kind)
    if word:
        note(workspace_id, provider, word)


def read_rows(workspace_id: str) -> dict[str, dict]:
    """{provider: {'state': word, 'at': iso time}} for every provider the business has a word about."""
    try:
        from services.supabase_client import get_supabase
        rows = get_supabase().table('ai_provider_health').select('provider,state,at').eq('user_id', str(workspace_id)).execute().data or []
    except Exception as exc:  # noqa: BLE001 - unreadable: no word is known, never "no key"
        logger.warning('provider health not read: %s', type(exc).__name__)
        return {}
    return {r['provider']: {'state': r['state'], 'at': r.get('at')} for r in rows}


def read(workspace_id: str) -> dict[str, str]:
    return {p: r['state'] for p, r in read_rows(workspace_id).items()}


def clear_if_bad(workspace_id: str | None, provider: str) -> None:
    """A call of this provider worked: write the good word with its time. One cheap read first, so an answer that works costs
    no write while the row already says `ok` from the last quarter of an hour. Never raises."""
    if not workspace_id:
        return
    from datetime import datetime, timezone
    row = read_rows(workspace_id).get(provider)
    if row and row['state'] == 'ok' and row.get('at'):
        try:
            at = datetime.fromisoformat(str(row['at']).replace('Z', '+00:00'))
            if (datetime.now(timezone.utc) - at).total_seconds() < FRESH_SECONDS:
                return
        except ValueError:
            pass
    note(workspace_id, provider, 'ok')
