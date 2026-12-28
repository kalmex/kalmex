"""The one shape of every refusal a route sends: a code, never words (lines and rules slice 1, fix round 2).

A person reads a refusal only as the line the screen draws for its code (frontend/src/shell/backend/refusal.js and
refusalKeys.json). So an error body carries `code` (and `detail`, the same code, for API clients that read detail)
and structured fields such as ids, never a sentence. The words a route gives (`Refused(status, code, note)`, or an
older `HTTPException(status, words)`) are a note for the log only. A route that gives no code gets the code of its
status. backend/tests/test_refusal_bodies.py drives every route of the app into its refusals and fails any body that
carries words.
"""
import logging
import re

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

# the code of a refusal that names none, by its status (each has a line in refusalKeys.json)
BY_STATUS = {400: 'request_invalid', 401: 'session_ended', 403: 'role_required', 404: 'not_found',
             405: 'request_invalid', 409: 'request_conflict', 410: 'not_found', 413: 'request_too_large',
             415: 'request_invalid', 422: 'request_invalid', 429: 'rate_limited'}
CODE = re.compile(r'^[a-z][a-z0-9_]{1,63}$')


def code_for(status: int) -> str:
    """The code of a refusal with this status that names no code of its own."""
    return BY_STATUS.get(status, 'service_unavailable' if status >= 500 else 'request_invalid')


class Refused(HTTPException):
    def __init__(self, status: int, code: str | None, detail='', *, headers: dict[str, str] | None = None):
        # no code: the note itself when it is a code, else the code of the status
        super().__init__(status_code=status, detail=detail or code or '', headers=headers)
        self.code = code


def plain(value):
    """Structured fields stay (ids, codes, numbers); a sentence never leaves the server."""
    if isinstance(value, str):
        return value if not re.search(r'\s', value) else None
    if isinstance(value, dict):
        out = {k: plain(v) for k, v in value.items()}
        return {k: v for k, v in out.items() if v is not None}
    if isinstance(value, (list, tuple)):
        return [v for v in (plain(x) for x in value) if v is not None]
    return value


def refusal_body(status: int, code, detail) -> dict:
    extra = {}
    if isinstance(detail, dict):
        named = detail.get('code') or detail.get('detail')
        code = code or (named if isinstance(named, str) and CODE.match(named) else None)
        extra = plain({k: v for k, v in detail.items() if k not in ('code', 'detail')})
    elif isinstance(detail, str) and CODE.match(detail):
        code = code or detail
    code = code if isinstance(code, str) and CODE.match(code) else code_for(status)
    return {**extra, 'code': code, 'detail': code}


async def refusal_response(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    if exc.detail:
        logger.info('refused %s %s: %s %s', request.method, request.url.path, exc.status_code, str(exc.detail)[:300])
    return JSONResponse(status_code=exc.status_code, headers=getattr(exc, 'headers', None),
                        content=refusal_body(exc.status_code, getattr(exc, 'code', None), exc.detail))


async def refusal_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Validation errors can include the rejected input, including a key or invite token, and their messages are
    # English: the body names only the failing field and the error type.
    fields = [{'loc': [str(p) for p in error['loc'][:2]], 'type': error['type']} for error in exc.errors()]
    return JSONResponse(status_code=422, content={'detail': fields, 'code': 'request_invalid'})
