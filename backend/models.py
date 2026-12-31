from pydantic import BaseModel
from typing import Optional


class AuthVerifyRequest(BaseModel):
    token: str


class AuthVerifyResponse(BaseModel):
    valid: bool
    user_id: Optional[str] = None
