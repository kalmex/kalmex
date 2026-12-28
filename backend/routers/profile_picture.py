"""One picture per membership. Storage and network formats are deliberately distinct."""
import asyncio
import base64
import io
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from PIL import Image, ImageDraw, ImageOps

from services import source_validation
from services.auth import Principal, current_principal
from services.supabase_client import get_supabase

router = APIRouter(prefix='/profile', tags=['profile'])
MAX_BYTES = 2 * 1024 * 1024
SIZE = (128, 128)


def _pixels(body):
    try:
        with Image.open(io.BytesIO(body), formats=('JPEG', 'PNG', 'WEBP')) as image:
            if image.width * image.height > 16_777_216 or getattr(image, 'is_animated', False):
                raise ValueError
            oriented = ImageOps.exif_transpose(image)
            # Remove hidden colour in transparent pixels and outside the displayed circle
            # before storage, including for users reading the raw raster through PostgREST.
            photo = ImageOps.fit(oriented.convert('RGBA'), SIZE, Image.Resampling.LANCZOS)
            flat = Image.new('RGB', SIZE)
            flat.paste(photo, mask=photo.getchannel('A'))
            circle = Image.new('L', SIZE)
            ImageDraw.Draw(circle).ellipse((0, 0, SIZE[0] - 1, SIZE[1] - 1), fill=255)
            return Image.composite(flat, Image.new('RGB', SIZE), circle).tobytes()
    except (ValueError, OSError, SyntaxError, IndexError, TypeError, Image.DecompressionBombError):
        raise HTTPException(422, 'invalid_picture') from None


def _response(pixels=None):
    picture = None
    if pixels is not None:
        output = io.BytesIO()
        Image.frombytes('RGB', SIZE, pixels).save(output, 'JPEG', quality=90)
        picture = 'data:image/jpeg;base64,' + base64.b64encode(output.getvalue()).decode('ascii')
    return JSONResponse({'picture': picture}, headers={'Cache-Control': 'private, no-store'})


def _bucket():
    return get_supabase().table('kalmex_profile_pictures')


@router.get('/picture')
def get_picture(person_id: UUID | None = None, who: Principal = Depends(current_principal)):
    rows = (_bucket().select('pixels').eq('user_id', who.workspace_id)
            .eq('person_id', str(person_id) if person_id else who.person_id).execute().data)
    return _response(bytes.fromhex(rows[0]['pixels'][2:]) if rows else None)


def _replace(who, pixels):
    _bucket().upsert({'user_id': who.workspace_id, 'person_id': who.person_id,
                      'pixels': r'\x' + pixels.hex()}).execute()
    return _response(pixels)


@router.put('/picture')
async def put_picture(request: Request, who: Principal = Depends(current_principal)):
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, 'picture_too_large')
        data.extend(chunk)
    return await asyncio.to_thread(_replace, who, await source_validation.in_turn(_pixels, data))


@router.delete('/picture')
def delete_picture(who: Principal = Depends(current_principal)):
    _bucket().delete().eq('user_id', who.workspace_id).eq('person_id', who.person_id).execute()
    return _response()
