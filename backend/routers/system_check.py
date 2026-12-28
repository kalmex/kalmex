"""Authenticated, bounded, free diagnostics."""
from fastapi import APIRouter, Depends, Response
from services.auth import Principal, current_principal, current_user
from services import system_check

router = APIRouter(prefix='/system-check')


@router.post('/run')
async def check_now(response: Response, user_id: str = Depends(current_user),
                    who: Principal = Depends(current_principal)):
    response.headers['Cache-Control'] = 'no-store'
    return await system_check.run(user_id, role=who.role, person_id=who.person_id)
