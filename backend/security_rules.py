"""Deployment rules shared by the backend and release preflight."""
import os
import re
from urllib.parse import urlsplit


def local_development(env):
    return (env.get('KALMEX_ENVIRONMENT', env.get('ENVIRONMENT', 'development')) in
            ('development', 'local', 'test') and not env.get('KALMEX_RELEASE') and
            not env.get('RAILWAY_ENVIRONMENT_NAME'))


def mail_sink(env):
    """KALMEX_MAIL_CAPTURE_DIR writes every e-mail to a file instead of sending it: a test sink. A release, a
    self-hosted installation or a server with a real mail way must never run with it (the mail would silently vanish)."""
    if not env.get('KALMEX_MAIL_CAPTURE_DIR'):
        return
    if not local_development(env):
        why = 'this is a release or hosted build'
    elif env.get('KALMEX_SELF_HOST') == '1':
        why = 'this is a self-hosted installation'
    elif (env.get('KALMEX_SMTP_HOST') or '').strip() or (env.get('KALMEX_MAIL_API_URL') or '').strip():
        why = 'a mail server or mail service is set, so mail is meant to be really sent'
    else:
        return
    raise RuntimeError('KALMEX_MAIL_CAPTURE_DIR must not be set: it is a test sink that keeps e-mails in files and sends '
                       'none, and ' + why + '. Unset it (mail then really goes out).')


def origin(value):
    if any(ch.isspace() for ch in value):
        raise ValueError('Expected an exact web origin')
    parsed = urlsplit(value)
    port = parsed.port
    if (parsed.scheme not in ('https', 'http') or not parsed.hostname or parsed.username or
            parsed.password or parsed.path or '?' in value or '#' in value or '*' in value or
            '\\' in value or port == 0):
        raise ValueError('Expected an exact web origin')
    if parsed.scheme != 'https' and parsed.hostname not in ('localhost', '127.0.0.1', '::1'):
        raise ValueError('Remote origins require HTTPS')
    return value


def operator_id(env):
    actor = env.get('KALMEX_OPERATOR_ID', '').strip()
    if not actor or len(actor) > 120:
        raise RuntimeError('KALMEX_OPERATOR_ID must identify the admin-token operator')
    return actor


def settings(env=None):
    env = os.environ if env is None else env
    local = local_development(env)
    mail_sink(env)
    if env.get('PREVIEW_ORIGIN_REGEX'):
        raise ValueError('PREVIEW_ORIGIN_REGEX is obsolete. Set exact URLs in KALMEX_PREVIEW_ORIGINS.')
    allowed = env.get('ALLOWED_ORIGIN', '').strip()
    if not allowed and not local:
        raise ValueError('ALLOWED_ORIGIN is required outside local development')
    if not local:
        operator_id(env)
    origins = [origin(allowed)] if allowed else ['http://localhost:5173', 'http://127.0.0.1:5173']
    origins += [origin(v.strip()) for v in env.get('SITE_ORIGINS', '').split(',') if v.strip()]
    # Exact deployment URLs are supplied by the owner. A project-name prefix proves no ownership.
    previews = [origin(v.strip()) for v in env.get('KALMEX_PREVIEW_ORIGINS', '').split(',') if v.strip()]
    if any(not urlsplit(v).hostname.endswith('.vercel.app') for v in previews):
        raise ValueError('Preview origins must be exact Vercel deployment hosts')
    pattern = '^(?:' + '|'.join(re.escape(v) for v in previews) + ')$' if previews else None
    return {'origins': sorted(set(origins)), 'preview': pattern,
            'docs': '/docs' if local else None, 'openapi': '/openapi.json' if local else None}
