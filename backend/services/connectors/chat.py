"""What the chat says about a connection that is not connected.

Two places, both deterministic (they never depend on what a model writes):

  answer(message, workspace)      before a turn: the message asks about a service (mail, calendar, files)
                                  whose every connection in this business needs reconnecting or shows a
                                  problem: the turn answers that, with a Reconnect button, and reads nothing
  with_notices(reply, problems)   at a turn's commit: a read during the turn met a connection that needs
                                  reconnecting (check at use): the answer starts with that sentence

The sentence follows the business's language (English or Hebrew). The web app shows a Reconnect button for
every notice of kind needs_reconnect (lost access) only: a problem (a rate limit, the provider's API switched
off, an administrator's policy) or a partial read is said in words, with no Reconnect button, because signing
in again does not fix it (metrics.connection_notices of the turn).
"""
from __future__ import annotations

import logging
import re
from typing import Optional

from services.urlguard import self_hosted

logger = logging.getLogger(__name__)

SERVICE_WORDS = {
    'mail': re.compile(r'\b(e-?mails?|mail|mails|inbox|gmail|mailbox)\b|מייל|אימייל|דואר|תיבת', re.I),
    'calendar': re.compile(r'\b(calendar|meetings?|agenda|appointments?)\b|יומן|פגישה|פגישות', re.I),
}
PROVIDER_LABEL = {'google': 'Google'}
WHY = {
    'en': {'revoked_or_expired': 'Google says the access was removed or has expired',
           'scope_missing': 'a permission Kalmex needs was not given', 'unauthorized': 'Google keeps refusing it',
           'no_token': 'Kalmex holds no lasting token for it', 'gone': 'it was removed'},
    'he': {'revoked_or_expired': 'Google מודיעה שהגישה הוסרה או פגה',
           'scope_missing': 'לא ניתנה הרשאה ש-Kalmex צריך', 'unauthorized': 'Google ממשיכה לסרב לה',
           'no_token': 'אין ל-Kalmex אסימון קבוע עבורה', 'gone': 'היא הוסרה'},
}
SERVICE_NAME = {'en': {'mail': 'your mail', 'drafts': 'your reply drafts', 'calendar': 'your calendar'},
                'he': {'mail': 'את הדואר', 'calendar': 'את היומן'}}
ITEMS = {'en': {'mail': 'messages', 'drafts': 'drafts', 'calendar': 'events'},
         'he': {'mail': 'הודעות', 'calendar': 'אירועים'}}
# a problem that is not lost access (base.PROBLEMS): what stopped the read, and what happens next; never
# "reconnect", because signing in again does not fix any of these
PROBLEM = {
    'en': {'rate_limited': ('{provider} is limiting how often Kalmex may read "{label}" just now',
                            'Kalmex will try again.'),
           'api_disabled': ("{provider}'s service for \"{label}\" is switched off for Kalmex's app",
                            "Kalmex's team has to switch it on; reconnecting does not help."),
           'blocked_by_admin': ('the administrator of the account of "{label}" does not allow Kalmex',
                                'Ask that administrator to allow Kalmex; reconnecting does not help.'),
           'app_refused': ("{provider} refused Kalmex's app for \"{label}\"", "Kalmex's team has been told."),
           'storage_unavailable': ('Kalmex could not store the new access for "{label}" just now',
                                   'Kalmex will try again.'),
           'provider_refused': ("{provider} refused Kalmex's request for \"{label}\" just now",
                                'Kalmex will try again.')},
    'he': {'rate_limited': ('{provider} מגבילה כרגע את הקצב שבו Kalmex קורא את "{label}"', 'Kalmex ינסה שוב.'),
           'api_disabled': ('השירות של {provider} עבור "{label}" כבוי באפליקציה של Kalmex',
                            'הצוות של Kalmex צריך להפעיל אותו; חיבור מחדש לא יעזור.'),
           'blocked_by_admin': ('מנהל החשבון של "{label}" לא מתיר ל-Kalmex גישה',
                                'צריך לבקש מהמנהל לאשר את Kalmex; חיבור מחדש לא יעזור.'),
           'app_refused': ('{provider} סירבה לאפליקציה של Kalmex עבור "{label}"', 'הצוות של Kalmex קיבל הודעה.'),
           'storage_unavailable': ('Kalmex לא הצליח לשמור כרגע את הגישה החדשה עבור "{label}"', 'Kalmex ינסה שוב.'),
           'provider_refused': ('{provider} סירבה כרגע לבקשה של Kalmex עבור "{label}"', 'Kalmex ינסה שוב.')},
}


def language(workspace_id: Optional[str] = None) -> str:
    try:
        from services.workspace_settings import current, load
        s = load(workspace_id) if workspace_id else current()
        return 'he' if (getattr(s, 'language', '') or '').startswith('he') else 'en'
    except Exception:  # noqa: BLE001 - the sentence is still said, in English
        return 'en'


def sentence(item: dict, lang: str = 'en', service: str = '') -> str:
    provider = PROVIDER_LABEL.get(item.get('provider') or '', str(item.get('provider') or '').title())
    label = item.get('label') or provider
    what_en = SERVICE_NAME['en'].get(service, 'it')
    what_he = SERVICE_NAME['he'].get(service, 'אותה')
    kind = item.get('kind', item.get('state'))
    if kind in ('needs_reconnect',):
        why = WHY.get(lang, WHY['en']).get(item.get('reason') or '', '')
        # on a person's own install the usual cause is Google's 7-day limit for an app still in "Testing"
        if lang == 'en' and item.get('reason') == 'revoked_or_expired' and self_hosted():
            why += ('; on your own install Google also ends every sign-in after 7 days while your Google Cloud app '
                    'is in Testing, and the README says how to make it last')
        if lang == 'he':
            return (f'החיבור ל-{provider} "{label}" צריך חיבור מחדש' + (f' ({why})' if why else '')
                    + f', ולכן לא יכולתי לקרוא {what_he}. אפשר לחבר מחדש במסך החיבורים.')
        return (f'Your {provider} connection "{label}" needs reconnecting' + (f' ({why})' if why else '')
                + f', so I could not read {what_en}. Reconnect it in Connections.')
    if kind == 'partial':
        read, asked = int(item.get('read') or 0), int(item.get('asked') or 0)
        failed = max(0, asked - read)
        items_en, items_he = ITEMS['en'].get(service, 'items'), ITEMS['he'].get(service, 'פריטים')
        if lang == 'he':
            return (f'הצלחתי לקרוא כרגע רק {read} מתוך {asked} {items_he} ב-"{label}"; {failed} לא נקראו '
                    f'({provider} לא ענתה עליהם), ולכן הרשימה הזו לא מלאה.')
        return (f'I could read only {read} of {asked} {items_en} in "{label}" just now; {failed} could not be read '
                f'({provider} did not answer for them), so this list is not complete.')
    problem = PROBLEM.get(lang, PROBLEM['en']).get(item.get('reason') or '')
    if problem:
        what, then = (x.format(provider=provider, label=label) for x in problem)
        if lang == 'he':
            return f'{what}, ולכן לא קראתי {what_he}; זה לא אומר שאין בו כלום. {then}'
        return f'{what[0].upper() + what[1:]}, so I could not read {what_en}; that does not mean it is empty. {then}'
    if lang == 'he':
        return (f'לא הצלחתי להגיע ל-{provider} עבור "{label}" כרגע, ולכן לא קראתי {what_he}; '
                'זה לא אומר שאין בו כלום. Kalmex ינסה שוב.')
    return (f'I could not reach {provider} for "{label}" just now, so I could not read {what_en}; '
            'that does not mean it is empty. Kalmex will try again.')


QUICK_CHECK_SECONDS = 60


def _checked(workspace_id: str, row: dict) -> dict:
    """Check at use, before the turn: a connection shown as connected but not checked in the last minute is
    checked now (a token check and one read of each of its services), so a grant taken back at the provider
    is said in this very answer, not after a background lookup came back empty. A connection whose account was
    refused is not checked (only signing in again fixes it)."""
    from services.connectors.base import account_state
    if account_state(row)[0] != 'connected':
        return row
    from datetime import datetime, timezone
    from services.connectors import health, store
    try:
        last = datetime.fromisoformat(str(row.get('checked_at') or '').replace('Z', '+00:00'))
        if (datetime.now(timezone.utc) - last).total_seconds() < QUICK_CHECK_SECONDS:
            return row
    except ValueError:
        pass
    try:
        health.check(workspace_id, row, prove=False)      # a probe; the scheduled check refreshes
        return store.row(workspace_id, row['id']) or row
    except Exception as exc:  # noqa: BLE001 - the turn goes on; the use itself checks again
        logger.debug('quick connection check failed: %s', type(exc).__name__)
        return row


def asked_services(message: str) -> list[str]:
    return [key for key, rx in SERVICE_WORDS.items() if rx.search(message or '')]


def answer(message: str, workspace_id: Optional[str]) -> Optional[tuple[str, list[dict]]]:
    """(reply, notices) when the message asks about a service whose connections all need attention, else None."""
    if not workspace_id:
        return None
    services = asked_services(message)
    if not services:
        return None
    from services.connectors import flow, store
    if not flow.flag_on(workspace_id):
        return None
    try:
        rows = store.rows(workspace_id)
    except Exception as exc:  # noqa: BLE001 - unreadable: the turn goes on, and check at use still applies
        logger.debug('connections unreadable before a turn: %s', type(exc).__name__)
        return None
    lang = language(workspace_id)
    lines, notices = [], []
    for service in services:
        held = [r for r in rows if service in (r.get('services') or [])]
        if not held:
            continue                  # nothing of the framework: the turn reads as usual
        held = [_checked(workspace_id, r) for r in held]
        from services.connectors import registry
        states = [registry.adapter(r['provider']).service_state(r, service) for r in held]
        if any(st[0] == 'connected' for st in states):
            continue                  # a working one: the turn reads as usual (and checks again at use)
        r, (status, why, detail) = held[0], states[0]
        kind = 'needs_reconnect' if status == 'needs_reconnect' else 'unavailable'
        item = {**store.info(dict(r, status=status, status_reason=why, status_detail=detail)).as_dict(), 'kind': kind,
                'service': service}
        lines.append(sentence(item, lang, service))
        notices.append(item)
    if not lines:
        return None
    return ' '.join(lines), notices


def with_notices(reply: str, problems: list[dict], workspace_id: Optional[str] = None) -> str:
    """The reply with a sentence for every connection problem met during the turn, first."""
    if not problems:
        return reply
    lang = language(workspace_id)
    lines = [sentence(p, lang, p.get('service') or '') for p in problems]
    lines = [line for line in lines if line not in (reply or '')]
    return ' '.join(lines + ([reply] if reply else [])).strip()
