"""What the chat says about a connection that is not connected.

`sentence(item, service, undone)` is written by code, never by a model. Lost access asks for a reconnect; a problem (a rate limit, the
provider's API switched off, an administrator's policy) or a partial read is said in words only, because signing in again does
not fix it. The app at the provider is the one this installation was set up with: what is wrong there is said to whoever can change it.
"""
from __future__ import annotations

from services.urlguard import self_hosted

PROVIDER_LABEL = {'google': 'Google'}
WHY = {'revoked_or_expired': 'Google says the access was removed or has expired',
       'scope_missing': 'a permission Kalmex needs was not given', 'unauthorized': 'Google keeps refusing it',
       'no_token': 'Kalmex holds no lasting token for it', 'gone': 'it was removed'}
SERVICE_NAME = {'mail': 'your mail', 'drafts': 'your reply drafts', 'calendar': 'your calendar'}
ITEMS = {'mail': 'messages', 'drafts': 'drafts', 'calendar': 'events'}
AGAIN, LATER = 'Kalmex will try again.', 'Try again in a few minutes.'       # a read comes back by itself, what somebody said yes to does not
# a problem that is not lost access (base.PROBLEMS): what stopped the read, and what happens next; never
# "reconnect", because signing in again does not fix any of these
PROBLEM = {
    'rate_limited': ('{provider} is limiting how often Kalmex may use "{label}" just now', AGAIN),
    'api_disabled': ('the service for "{label}" is switched off in your {provider} project',
                     'In Google Cloud search for Gmail API and Google Calendar API and press Enable on each; reconnecting does not help.'),
    'blocked_by_admin': ('the administrator of the account of "{label}" does not allow Kalmex',
                         'Ask that administrator to allow Kalmex; reconnecting does not help.'),
    'app_refused': ('{provider} refused the app that "{label}" was connected with', 'Its client secret may have been renewed, or the client deleted. If the client ID and the client secret were pasted in Connections, press Add Google account there, '
                    'paste the new ones and choose the same account; if they are in .env, correct them there.'),
    'storage_unavailable': ('Kalmex could not store the new access for "{label}" just now', AGAIN),
    'provider_refused': ("{provider} refused Kalmex's request for \"{label}\" just now", AGAIN),
}


def sentence(item: dict, service: str = '', undone: str = '') -> str:
    """`undone`: what an action did not do because of it, as 'nothing was sent'. Without it, it was a read."""
    provider = PROVIDER_LABEL.get(item.get('provider') or '', str(item.get('provider') or '').title())
    label = item.get('label') or provider
    so = f"so {undone or 'I could not read ' + SERVICE_NAME.get(service, 'it')}"
    kind = item.get('kind', item.get('state'))
    if kind == 'needs_reconnect':
        why = WHY.get(item.get('reason') or '', '')
        # on a person's own install the usual cause is Google's 7-day limit for an app still in "Testing"
        if item.get('reason') == 'revoked_or_expired' and self_hosted():
            why += ('; on your own install Google also ends every sign-in after 7 days while your Google Cloud app '
                    'is in Testing, and the README says how to make it last')
        return (f'Your {provider} connection "{label}" needs reconnecting' + (f' ({why})' if why else '')
                + f', {so}. Reconnect it in Connections.')
    if kind == 'partial':
        read, asked = int(item.get('read') or 0), int(item.get('asked') or 0)
        return (f'I could read only {read} of {asked} {ITEMS.get(service, "items")} in "{label}" just now; '
                f'{max(0, asked - read)} could not be read ({provider} did not answer for them), so this list is not complete.')
    problem = PROBLEM.get(item.get('reason') or '')
    if problem:
        said, then = (x.format(provider=provider, label=label) for x in problem)
    else:
        said, then = f'I could not reach {provider} for "{label}" just now', AGAIN
    if undone:
        return f'{said[0].upper() + said[1:]}, {so}. {LATER if then == AGAIN else then}'
    return f'{said[0].upper() + said[1:]}, {so}; that does not mean it is empty. {then}'
