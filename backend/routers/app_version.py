"""GET /app/version-check: is this version of the web page still supported? (services/app_version.py)

    GET /app/version-check?platform=web&version=1.0.0  (or the X-Kalmex-App header)
    -> 200 {"status": "ok" | "update_available" | "update_required" | "unknown", "minimum_version",
            "latest_version", "title", "message", ...}

Public: the page asks before anyone signs in. Never blocked by the version gate itself, and it reads
nothing but the version settings.
"""
from typing import Optional

from fastapi import APIRouter, Header, Query
from fastapi.responses import JSONResponse

from services.app_version import check, parse_app_header

router = APIRouter()


@router.get('/app/version-check')
def version_check(platform: Optional[str] = Query(default=None, max_length=20),
                  version: Optional[str] = Query(default=None, max_length=120),
                  x_kalmex_app: Optional[str] = Header(default=None)):
    if not platform and x_kalmex_app:
        platform, version = parse_app_header(x_kalmex_app) or (platform, version)
    return JSONResponse(check(platform, version), headers={'Cache-Control': 'no-store'})
