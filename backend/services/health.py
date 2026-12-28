"""What the public status routes may say.

A logged-out outsider who calls /health or /brain/health learns two things: the server
is up, and which version runs. Nothing else: no error lines or counts, no file paths, no keys or key
fingerprints, no workspace or business names, no provider answers. Details (error counts, the last
error lines, mail-round counts, provider readiness) are shown only with the admin token
(X-Admin-Token), and even then every text goes through the log redactor.

    from services.health import public_status, admin_details_allowed
    return public_status()                       # {"status": "ok", "version": "<commit or unknown>"}

The status routes never call a paid provider for an outsider (the old speech check synthesised four
sentences on every anonymous call).
"""
from __future__ import annotations

import os
import re
from pathlib import Path

PUBLIC_KEYS = ('status', 'version')
_VERSION_SHAPE = re.compile(r'^[0-9A-Za-z._-]{1,40}$')
PACKAGE = Path(__file__).resolve().parents[2] / 'VERSION'


def _packaged() -> str:
    """What a release package says it is: its tag (v1.0.0), else its commit. A checkout of the source says nothing."""
    try:
        text = PACKAGE.read_text(encoding='utf-8')
    except OSError:
        return ''
    return '' if '$' in text else (text.split() or [''])[0]


def version() -> str:
    """The deployed commit (stamped by the deploy), else the release tag (set, or in the package), else "unknown"."""
    raw = (os.getenv('RAILWAY_GIT_COMMIT_SHA') or os.getenv('GIT_SHA') or os.getenv('KALMEX_VERSION') or '').strip()
    raw = raw[:12] or _packaged()
    return raw if raw and _VERSION_SHAPE.match(raw) else 'unknown'


def public_status(status: str = 'ok') -> dict:
    """The whole public answer of every status route."""
    return {'status': 'ok' if status == 'ok' else 'degraded', 'version': version()}


def admin_details_allowed(x_admin_token: str | None) -> bool:
    from services.auth import admin_token_ok
    return admin_token_ok({'x-admin-token': x_admin_token or ''})
