"""Which web addresses may call the server from a browser: exactly the named ones, as the real CORS middleware decides."""
from pathlib import Path

from starlette.middleware.cors import CORSMiddleware

from services.security_config import settings


def test_named_origins_are_allowed_and_lookalikes_refused():
    own = 'https://site.example.test'
    config = settings({'ALLOWED_ORIGIN': 'https://app.example.test', 'SITE_ORIGINS': own, 'KALMEX_OPERATOR_ID': 'owner'})
    middleware = CORSMiddleware(None, allow_origins=config['origins'])
    assert middleware.is_allowed_origin(own) and middleware.is_allowed_origin('https://app.example.test')
    for candidate in ('https://evil-site.example.test', own + '.evil.test', own.replace('https:', 'http:'), 'https://example.test'):
        assert not middleware.is_allowed_origin(candidate)


def test_main_gives_the_middleware_these_origins():
    main = (Path(__file__).resolve().parents[1] / 'main.py').read_text(encoding='utf-8')
    assert "allow_origins=_security['origins']" in main and 'allow_origin_regex' not in main
