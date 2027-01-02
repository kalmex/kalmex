"""Workspace routes of the business profile."""

from fastapi import APIRouter, Depends, HTTPException
from postgrest.exceptions import APIError

from services import business_profile as profile
from services.auth import Principal, current_principal, require_role
from services.registry import reads
from services.supabase_client import get_supabase


router = APIRouter(prefix='/business/profile', tags=['business-profile'])
admin_only = require_role('admin')


def _view(who: Principal) -> dict:
    return {
        # the one read of the profile (business.profile)
        'profile': reads.business_profile(get_supabase(), who.workspace_id),
        'can_change': who.has_role('admin'),
        'schema': profile.SCHEMA,
    }


def _rpc(function: str, arguments: dict, workspace_id: str, version=None):
    try:
        request = get_supabase().rpc(function, arguments)
        if version is not None:
            request.request.headers['x-profile-version'] = version
        return request.execute().data
    except APIError as exc:
        if exc.code == 'PT409':
            raise HTTPException(409, 'profile_changed') from None
        if exc.code in ('22023', '23514'):
            raise HTTPException(422, 'Invalid profile value') from None
        if exc.code == '42501':
            raise HTTPException(403, 'Profile change refused by the database') from None
        raise


@router.get('')
def get_profile(who: Principal = Depends(current_principal)):
    return _view(who)


@router.put('', dependencies=[Depends(admin_only)])
def put_profile(patch: dict, who: Principal = Depends(current_principal)):
    current = _view(who)['profile']
    version = current['updated_at']
    if patch.pop('_version', version) != version:
        raise HTTPException(409, 'profile_changed')
    origins = patch.pop('_rows', {})
    if not isinstance(origins, dict):
        raise HTTPException(422, 'request_invalid')
    try:
        clean, issues = profile.prepare(patch, current, origins)
    except ValueError:
        raise HTTPException(422, 'request_invalid') from None
    if clean:
        _rpc('kalmex_profile_save', {'p_workspace': who.workspace_id, 'p_patch': clean},
             who.workspace_id, version or 'empty')
    elif issues:
        raise HTTPException(422, {'code': 'request_invalid', 'issues': issues})
    return {**_view(who), 'issues': issues}
