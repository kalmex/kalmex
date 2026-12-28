"""Give a test workspace connections of its own, the way an owner stores them.

Since feature 1.3 a workspace's accounts, addresses and tokens live in its own settings and key vault
(backend/services/connections.py), not in the server environment. Tests that need "business A has
its Instagram, its bot, its phone account ..." store them here, encrypted with the stack's vault key,
through the backend's own code (a trusted job scope), and remove them afterwards.

    from db.tests.connections_seed import give_connections, take_connections
    values = give_connections(wa, marker)          # every catalog entry, each value carrying the marker
    ...
    take_connections(wa)
"""
from __future__ import annotations

import secrets


def values_for(marker: str) -> dict:
    """A value for every connection setting: tokens carry the marker (so a leak shows in any response),
    account ids and addresses are shaped like the real thing."""
    from services.connections import CATALOG, RETIRED
    out = {}
    for name, f in CATALOG.items():
        if name in RETIRED:              # S111: settings no business can set (Telegram)
            continue
        if f.secret:
            out[name] = f'{marker}-{name}-{secrets.token_hex(8)}'
        elif name in ('GMAIL_FROM', 'EMAIL_REPLY_TO', 'LEADS_REPLY_TO', 'WEBSITE_FORM_FROM', 'ORDERS_FROM',
                      'ORDERS_TO', 'SIGNATURE_EMAIL', 'OWNER_EMAILS', 'INBOUND_ADDRESSES'):
            out[name] = f'{marker.lower()}-{name.lower()}@example.test'
        elif name == 'SITE_ORIGINS':
            out[name] = f'https://{marker.lower()}.example.test'
        elif name == 'TWILIO_ACCOUNT_SID':
            out[name] = 'AC' + secrets.token_hex(16)
        else:
            out[name] = f'{marker}-{name}'
    return out


def give_connections(workspace: str, marker: str, values: dict | None = None) -> dict:
    from services import connections
    from services.supabase_client import service_scope
    values = values or values_for(marker)
    with service_scope('job:test-connections'):
        connections.set_values(values, workspace)
    connections_forget()
    return values


def take_connections(workspace: str):
    from services.supabase_client import service_scope, service_client
    with service_scope('job:test-connections'):
        db = service_client()
        db.table('workspace_secrets').delete().eq('user_id', workspace).execute()
        db.table('workspace_settings').update({'connections': {}}).eq('user_id', workspace).execute()
    connections_forget()


def connections_forget():
    from services import vault, workspace_settings
    vault.forget()
    workspace_settings.forget()
