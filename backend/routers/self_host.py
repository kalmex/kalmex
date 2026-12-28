"""User-initiated free credential checks. No generation calls."""
from services.refusals import Refused
import asyncio
import os
from typing import Literal
import httpx
from fastapi import APIRouter, Depends
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, SecretStr
from services.auth import current_user, require_role
from services.ai.model_lists import _request

class PrivateInputRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()
        async def private_input(request):
            try:
                return await handler(request)
            except RequestValidationError:
                # FastAPI's default validation response includes the rejected input.
                return JSONResponse({'detail': 'request_invalid', 'code': 'request_invalid'}, status_code=422)
        return private_input


router = APIRouter(tags=['self-host'], route_class=PrivateInputRoute)


class CheckKey(BaseModel):
    model_config = ConfigDict(extra='forbid')
    provider: Literal['anthropic', 'openai', 'google']
    key: SecretStr


async def check_key(provider, key, *, transport=None):
    url, headers, params = _request(provider, key, None)
    try:
        async with httpx.AsyncClient(transport=transport, timeout=7, follow_redirects=False) as client:
            response = await asyncio.wait_for(client.get(url, headers=headers, params=params), timeout=8)
        status = 'ok' if response.status_code == 200 else ('rejected' if response.status_code in (401, 403) else 'unavailable')
    except (httpx.HTTPError, TimeoutError):
        status = 'unavailable'
    return {'provider': provider, 'status': status}


@router.post('/self-host/check-key', dependencies=[Depends(require_role('owner'))])
async def check(body: CheckKey, workspace: str = Depends(current_user)):
    if os.getenv('KALMEX_SELF_HOST') != '1':
        raise Refused(404, 'not_found', 'Not available')
    if not 1 <= len(body.key.get_secret_value()) <= 8000:
        raise Refused(422, 'request_invalid', 'Invalid key length')
    return await check_key(body.provider, body.key.get_secret_value())
