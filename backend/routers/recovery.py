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
    # The database selects the caller's own documents or, for an admin, the business's; of a document of another
    # person's shared chat an admin gets its name and date, never its text.
    documents = get_supabase().rpc('kalmex_deleted_documents', {'p_user': who.workspace_id}).limit(100).execute().data
    return {'documents': documents}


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
