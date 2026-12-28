"""GET /app/version-check: is this app version still supported? (feature 1.10, services/app_version.py)

    GET /app/version-check?platform=ios&version=1.0.0&lang=he  (or the X-Kalmex-App and Accept-Language headers)
    -> 200 {"status": "ok" | "update_available" | "update_required" | "unknown", "minimum_version",
            "latest_version", "update_url", "title", "message", ...}

Public: an app asks before anyone signs in. Never blocked by the version gate itself, and it reads
nothing but the deploy's version settings.
"""
from typing import Optional

from fastapi import APIRouter, Header, Query
from fastapi.responses import JSONResponse

from services.app_version import check, parse_app_header

router = APIRouter()


@router.get('/app/version-check')
def version_check(platform: Optional[str] = Query(default=None, max_length=20),
                  version: Optional[str] = Query(default=None, max_length=120),
                  lang: Optional[str] = Query(default=None, max_length=40),
                  x_kalmex_app: Optional[str] = Header(default=None),
                  accept_language: Optional[str] = Header(default=None)):
    if not platform and x_kalmex_app:
        parsed = parse_app_header(x_kalmex_app)
        if parsed:
            platform, version = parsed
    result = check(platform, version, lang or accept_language or 'en')
    return JSONResponse(result, headers={'Cache-Control': 'no-store', 'Vary': 'Accept-Language',
                                         'Content-Language': result.get('lang', 'en')})
