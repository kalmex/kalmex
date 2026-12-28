from pydantic import BaseModel
from typing import Optional


class ChatMessage(BaseModel):
    content: str
    language: str = "he"  # "he" | "en"


class AuthVerifyRequest(BaseModel):
    token: str


class AuthVerifyResponse(BaseModel):
    valid: bool
    user_id: Optional[str] = None
