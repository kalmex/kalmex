"""GET /flags: the switches of this installation that are on (services/feature_flags.py)."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from services.auth import current_user
from services.feature_flags import store

router = APIRouter()


@router.get('/flags')
def my_flags(workspace_id: str = Depends(current_user)):
    """{"flags": {"<key>": "on"}}: a switch that is not listed is off. Read from the in-memory copy (fast, never an error)."""
    return JSONResponse({'flags': store.for_workspace(workspace_id)}, headers={'Cache-Control': 'no-store'})
