"""Workspace recovery using the signed-in account credential."""
from uuid import UUID

from fastapi import APIRouter, Depends

from services.auth import current_principal, Principal
from services.feature_flags import flag_on
from services.refusals import Refused
from services.supabase_client import get_supabase
from routers.workspaces import _rpc

router = APIRouter(tags=['recovery'])


def enabled(key, who):
    if not flag_on(key, who.workspace_id):
        raise Refused(404, 'feature_unavailable', '')


@router.get('/recovery/items')
async def items(who: Principal = Depends(current_principal)):
    enabled('soft_delete', who)
    # The rules of the database select the caller's private items or admin-visible business items; of a document of
    # another person's shared chat an admin gets its name and date, never its text.
    client = get_supabase()
    loops = client.table('loops').select('id,loop_key,definition,deleted_at').eq('user_id', who.workspace_id).not_.is_(
        'deleted_at', 'null').order('deleted_at', desc=True).limit(100).execute().data
    documents = client.rpc('kalmex_deleted_documents', {'p_user': who.workspace_id}).limit(100).execute().data
    for loop in loops:
        loop['name'] = (loop.pop('definition', None) or {}).get('name')
    return {'loops': loops, 'documents': documents}


@router.delete('/recovery/documents/{document_id}')
async def delete_document(document_id: UUID, who: Principal = Depends(current_principal)):
    enabled('soft_delete', who)
    await _rpc('kalmex_recover_document', {'p_user': who.workspace_id, 'p_document': str(document_id), 'p_restore': False})
    return {'deleted': True}


@router.post('/recovery/documents/{document_id}/restore')
async def restore_document(document_id: UUID, who: Principal = Depends(current_principal)):
    enabled('soft_delete', who)
    await _rpc('kalmex_recover_document', {'p_user': who.workspace_id, 'p_document': str(document_id), 'p_restore': True})
    return {'restored': True}


@router.post('/recovery/loops/{loop_id}/restore')
async def restore_loop(loop_id: UUID, who: Principal = Depends(current_principal)):
    enabled('soft_delete', who)
    await _rpc('kalmex_recover_loop', {'p_user': who.workspace_id, 'p_loop': str(loop_id), 'p_restore': True})
    return {'restored': True}
