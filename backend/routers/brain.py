"""The chat's model choice (feature 2.2: the model button) and the public status of the chat service."""

from services.refusals import Refused
import asyncio
from fastapi import APIRouter, Depends, Header

from services.auth import current_user

router = APIRouter(prefix="/brain", tags=["brain"])


from pydantic import BaseModel, ConfigDict, Field


class MainBrainSelection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    model: str = Field(min_length=1, max_length=120)
    effort: str = Field(min_length=1, max_length=12)


@router.get('/models')
async def main_models(refresh: bool = False, user_id: str = Depends(current_user)):
    from services.main_brain_settings import catalog, get
    models, saved = await asyncio.gather(catalog(refresh), get(user_id))
    return {**models, 'selection': saved}


@router.get('/model-selection')
async def main_model_selection(user_id: str = Depends(current_user)):
    from services.main_brain_settings import get
    return {'selection': await get(user_id)}


@router.put('/model-selection')
async def set_main_model(value: MainBrainSelection, user_id: str = Depends(current_user)):
    from services.main_brain_settings import save
    try:
        return {'selection': await save(user_id, value.model_dump())}
    except ValueError as exc:
        raise Refused(400, 'request_invalid', str(exc)) from exc
    except Exception as exc:
        raise Refused(503, 'service_unavailable', 'The model choice could not be saved. Your previous choice remains active.') from exc


@router.get("/health")
async def health(x_admin_token: str | None = Header(default=None)):
    """Public: status and version only. The details the admin token showed described the
    imported product's text-model comparison, which is gone (S111c), so every caller gets the public answer."""
    from services.health import public_status
    return public_status()
