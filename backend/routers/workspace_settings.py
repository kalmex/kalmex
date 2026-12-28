"""Workspace settings, connections and keys, and a person's own preferences.

    GET  /workspace/settings              every member: the settings, the options, may I change them
    PUT  /workspace/settings              owners and admins: time zone, currency, language, basics, the
                                          postal address, report recipients (a preset fills the first four)
    GET  /workspace/connections           every member: which connections are set (keys: name, hint,
                                          status only, never a value)
    PUT  /workspace/connections           owners and admins: {"values": {NAME: value}} (an empty value
                                          removes it); keys go encrypted into the vault
    DELETE /workspace/connections/{name}  owners and admins
    GET  /me/preferences, PUT /me/preferences   the signed-in person's own language, sounds, layouts

Roles are checked three times: by the auth gate (services/auth.py ROLE_RULES, 403 needs_role), by
each route (require_role, 403) and by the database row rules (members cannot write workspace_settings
or workspace_secrets at all). Should the first two ever be missing, the database's refusal still
answers 403 ("refused by the database"), never a server error.
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from services import connections, preferences, vault, workspace_settings
from services.registry import reads
from services.refusals import Refused
from services.auth import Principal, current_person, current_principal, current_user, require_role

router = APIRouter(tags=['workspace-settings'])
admin_only = require_role('admin')
DB_REFUSED = 'Refused by the database: only an owner or admin of this business can change this'


def _refused_by_the_database(exc: Exception) -> bool:
    """A row rule or a role check of the database said no (PostgreSQL insufficient_privilege)."""
    return getattr(exc, 'code', None) == '42501' or 'row-level security' in str(exc)


async def _write(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except Exception as exc:  # noqa: BLE001 - only the database's refusal is turned into a 403
        if _refused_by_the_database(exc):
            raise Refused(403, 'business_admin_required', DB_REFUSED) from None
        raise


class SettingsChange(BaseModel):
    timezone: str | None = None
    currency: str | None = None
    report_currency: str | None = None
    language: str | None = None
    country: str | None = None
    week_start: str | None = None
    region_city: dict | None = None
    business: dict | None = None
    address: dict | None = None             # services/addresses.py: the business's postal address
    report_recipients: list[str] | str | None = None
    preset: str | None = None


class ConnectionChange(BaseModel):
    values: dict[str, str | None]


class PreferenceChange(BaseModel):
    language: str | None = None
    sounds: dict | None = None
    layout: dict | None = None


def _view(settings: workspace_settings.Settings, who: Principal) -> dict:
    return {'settings': settings.public(), 'options': workspace_settings.options(),
            'role': who.role, 'can_change': who.has_role('admin'),
            'vault': {'configured': vault.configured(), 'problem': vault.ring_problem()}}


@router.get('/workspace/settings')
async def read_settings(workspace: str = Depends(current_user), who: Principal = Depends(current_principal)):
    settings = await asyncio.to_thread(workspace_settings.load, workspace)
    return _view(settings, who)


@router.put('/workspace/settings', dependencies=[Depends(admin_only)])
async def change_settings(change: SettingsChange, workspace: str = Depends(current_user),
                          who: Principal = Depends(current_principal)):
    values = change.model_dump(exclude_unset=True)
    try:
        settings = await _write(workspace_settings.update, workspace, values, who.person_id)
    except workspace_settings.BusinessFieldError as e:
        raise Refused(422, 'settings_invalid', e.detail) from None
    except workspace_settings.SettingsConflict as e:
        raise Refused(409, 'settings_conflict', 'Settings conflict') from None
    except workspace_settings.SettingsError as e:
        raise Refused(422, 'settings_invalid', 'Settings invalid') from None
    return _view(settings, who)


@router.get('/workspace/settings/cities', dependencies=[Depends(admin_only)])
async def region_cities(q: str = Query(min_length=2, max_length=120), country: str = Query(min_length=2, max_length=2)):
    from services.agent.weather import search_cities
    from services.locale_defaults import location_country
    code = location_country(country)
    if not code:
        raise Refused(422, 'settings_country', 'Choose a country from the list')
    return {'cities': await search_cities(q.strip(), code)}


@router.get('/workspace/connections')
async def read_connections(workspace: str = Depends(current_user), who: Principal = Depends(current_principal)):
    from services.supabase_client import get_supabase

    return await asyncio.to_thread(reads.connections_keys, get_supabase(), workspace, 'screen', who=who)


@router.put('/workspace/connections', dependencies=[Depends(admin_only)])
async def change_connections(change: ConnectionChange, workspace: str = Depends(current_user),
                             who: Principal = Depends(current_principal)):
    secret = [n for n in change.values if n in connections.CATALOG and connections.CATALOG[n].secret]
    if secret and not vault.configured():
        raise Refused(503, 'settings_keys_unavailable', 'Settings keys unavailable')
    try:
        done = await _write(connections.set_values, change.values, workspace, who.person_id)
    except (connections.UnknownConnection, vault.VaultError) as e:
        raise Refused(422, 'settings_invalid', 'Settings invalid') from None
    from services.supabase_client import get_supabase

    # a new key is a new word: what the old key's last call said about its provider is cleared (S10.33 E3)
    from services.ai import health, router as ai_router
    for provider, name in ai_router.KEY_NAMES.items():
        if change.values.get(name):
            await asyncio.to_thread(health.note, workspace, provider, 'clear')
    view = await asyncio.to_thread(reads.connections_keys, get_supabase(), workspace, 'screen', who=who)
    return {**done, **view}


@router.delete('/workspace/connections/{name}', dependencies=[Depends(admin_only)])
async def remove_connection(name: str, workspace: str = Depends(current_user),
                            who: Principal = Depends(current_principal)):
    if name not in connections.CATALOG:
        raise Refused(404, 'settings_connection_gone', 'Not a connection setting')
    try:
        await _write(connections.set_values, {name: ''}, workspace, who.person_id)
    except (connections.UnknownConnection, vault.VaultError) as e:
        raise Refused(422, 'settings_invalid', 'Settings invalid') from None
    from services.ai import health, router as ai_router
    for provider, key_name in ai_router.KEY_NAMES.items():
        if key_name == name:            # a removed key leaves no word about it behind
            await asyncio.to_thread(health.note, workspace, provider, 'clear')
    return {'removed': name}


@router.get('/me/preferences')
async def read_preferences(person: str = Depends(current_person)):
    return await asyncio.to_thread(preferences.read, person)


@router.put('/me/preferences')
async def change_preferences(change: PreferenceChange, person: str = Depends(current_person)):
    try:
        return await asyncio.to_thread(preferences.update, person, change.model_dump(exclude_unset=True))
    except preferences.PreferenceError as e:
        raise Refused(422, 'settings_invalid', 'Settings invalid') from None


# ------------------------------------------------------------------ operator routes (X-Admin-Token)

class ImportRequest(BaseModel):
    workspace_id: str
    preset: str | None = None


class RotateRequest(BaseModel):
    workspace_id: str | None = None


@router.post('/admin/connections/import')
async def import_connections(req: ImportRequest):
    """Once, by the operator: copy the single-business era's connections from the server environment
    into one workspace (keys encrypted into its vault) and fill its settings from a preset. Returns
    the names imported, never a value; then remove those values from the server environment."""
    from services.auth import UUID_SHAPE
    if not UUID_SHAPE.match(req.workspace_id or ''):
        raise Refused(422, 'business_unavailable', 'workspace_id must be a workspace id')
    if not vault.configured():
        raise Refused(503, 'settings_keys_unavailable', 'Settings keys unavailable')
    try:
        return await asyncio.to_thread(connections.import_from_environment, req.workspace_id.lower(), req.preset)
    except (connections.UnknownConnection, vault.VaultError, workspace_settings.SettingsError) as e:
        raise Refused(422, 'settings_invalid', 'Settings invalid') from None


@router.post('/admin/vault/rotate')
async def rotate_vault(req: RotateRequest):
    """Re-encrypt every key (of one workspace, or all) with the active master key."""
    if not vault.configured():
        raise Refused(503, 'settings_keys_unavailable', 'Settings keys unavailable')
    return await asyncio.to_thread(vault.rotate, req.workspace_id)


@router.post('/admin/vault/check')
async def check_vault():
    """Mark the keys no master key of this server opens as needing re-entry (and back)."""
    return await asyncio.to_thread(vault.check_all)
