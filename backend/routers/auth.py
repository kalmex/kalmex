from fastapi import APIRouter
from models import AuthVerifyRequest, AuthVerifyResponse
from services.supabase_client import get_supabase

router = APIRouter(prefix="/auth")


@router.post("/verify", response_model=AuthVerifyResponse)
async def verify_token(body: AuthVerifyRequest):
    try:
        supabase = get_supabase()
        result = supabase.auth.get_user(body.token)
        if result.user:
            return AuthVerifyResponse(valid=True, user_id=str(result.user.id))
        return AuthVerifyResponse(valid=False)
    except Exception:
        return AuthVerifyResponse(valid=False)
