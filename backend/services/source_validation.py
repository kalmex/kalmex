"""Validate and identify a picture's bytes before it is read."""

import asyncio
import hashlib
import io
from concurrent.futures import ThreadPoolExecutor

from PIL import Image, ImageOps

MAX_BYTES = 12 * 1024 * 1024
# the chat's own limits: what the composer may send, and the size a stored picture is kept at
CHAT_TYPES = {'PNG', 'JPEG', 'WEBP', 'GIF'}
CHAT_LONGEST_SIDE = 1568
CHAT_MAX_PIXELS = 40_000_000
CHAT_MAX_BYTES = MAX_BYTES
# A picture of 100 KB can open to 300 MB. Two are open at a time, the next ones wait; on threads of their own, so the
# database calls of everybody else do not wait with them.
OPENERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix='picture')


async def in_turn(read, data):
    """What `read` makes of an uploaded picture's bytes, when its turn comes."""
    return await asyncio.wrap_future(OPENERS.submit(read, data))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def validate(data):
    if not data or len(data) > MAX_BYTES:
        raise ValueError('Use a file no larger than 12 MB')
    with Image.open(io.BytesIO(data)) as im:
        if im.format not in {'PNG', 'JPEG', 'WEBP'} or im.width * im.height > 20_000_000:
            raise ValueError('Use a PNG, JPEG or WebP image up to 20 megapixels')
        im.verify()
        return Image.MIME[im.format]


def chat_picture(data):
    """(bytes, mime) of a picture a person sent to the chat, as it is stored: the real format read from the bytes (the
    name and the type the browser gave decide nothing), a GIF as its first frame, turned upright by its own
    orientation mark, no longer than CHAT_LONGEST_SIDE on its longest side, and written again without any metadata (the
    place of a phone photo, the camera). Raises ValueError with a plain reason for anything that is no picture of
    the types, too large, or damaged."""
    if not data:
        raise ValueError('empty')
    if len(data) > CHAT_MAX_BYTES:
        raise ValueError('too_large')
    try:
        with Image.open(io.BytesIO(data)) as probe:
            kind = probe.format
            if kind not in CHAT_TYPES:
                raise ValueError('type')
            if probe.width * probe.height > CHAT_MAX_PIXELS:
                raise ValueError('too_large')
            probe.verify()
        with Image.open(io.BytesIO(data)) as im:
            im.seek(0)
            ImageOps.exif_transpose(im, in_place=True)
            if max(im.size) > CHAT_LONGEST_SIDE:
                im.thumbnail((CHAT_LONGEST_SIDE, CHAT_LONGEST_SIDE), Image.LANCZOS)
            out = io.BytesIO()
            if kind == 'JPEG':
                im.convert('RGB').save(out, 'JPEG', quality=88, optimize=True)
                return out.getvalue(), 'image/jpeg'
            if kind == 'WEBP':
                im.save(out, 'WEBP', quality=88)
                return out.getvalue(), 'image/webp'
            im.save(out, 'PNG', optimize=True)
            return out.getvalue(), 'image/png'
    except ValueError:
        raise
    except Exception:  # noqa: BLE001 - damaged, or not a picture at all: the same plain answer
        raise ValueError('type') from None
