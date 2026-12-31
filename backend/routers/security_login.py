"""Password sign-in through the shared account count."""
from fastapi import APIRouter, Request

from services.security_login import LoginRequest, LoginStatusRequest, password_login

router = APIRouter()


@router.post('/auth/password')
async def login(body: LoginRequest | LoginStatusRequest, request: Request):
    return await password_login(body, request.scope)
