"""Workspace metrics, using the caller's database credential."""
from services.refusals import Refused
from fastapi import APIRouter, Depends
from services.auth import current_user
from services.metrics_catalog import catalog, read

router = APIRouter(prefix='/metrics', tags=['metrics'])


@router.get('')
def list_metrics(workspace: str = Depends(current_user)):
    return {'metrics': catalog()}


@router.get('/{metric_id}')
def metric_value(metric_id: str, workspace: str = Depends(current_user)):
    try:
        return read(metric_id, workspace)
    except KeyError:
        raise Refused(404, 'unknown_metric', '') from None
