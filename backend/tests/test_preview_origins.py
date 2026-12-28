"""Exact preview origins, including the real CORS middleware's decision."""
import re
from pathlib import Path
from starlette.middleware.cors import CORSMiddleware
from services.security_config import settings


def test_exact_preview_is_allowed_and_lookalikes_refused():
    own='https://kalmex-frontend-build-owner.vercel.app'
    config=settings({'ALLOWED_ORIGIN':'https://app.example.test','KALMEX_PREVIEW_ORIGINS':own})
    middleware=CORSMiddleware(None,allow_origins=config['origins'],allow_origin_regex=config['preview'])
    assert middleware.is_allowed_origin(own)
    for candidate in ['https://kalmex-frontend-evil.vercel.app', own+'.evil.test',
                       own.replace('https:','http:'),'https://someone-else.vercel.app']:
        assert not middleware.is_allowed_origin(candidate)
    assert config['preview'].startswith('^') and config['preview'].endswith('$')


def test_main_wires_exact_origins_to_cors():
    main=(Path(__file__).resolve().parents[1]/'main.py').read_text(encoding='utf-8')
    assert 'allow_origin_regex=_PREVIEW_RE' in main
    assert 'allow_origins=_ORIGINS' in main
    assert "_security['origins'], _security['preview']" in main
    assert settings({})['preview'] is None
